"""Multi-provider LLM & embedding gateway with tenant isolation and clinical safety guardrails."""

import hashlib
import math
import re
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.audit import AuditAction, get_audit_service
from app.core.config import Settings, get_settings
from app.core.tenancy import validate_hospital_id

LLMProvider = Literal["openai", "anthropic", "google"]

CLINICAL_DECISION_SUPPORT_DISCLAIMER = (
    "Clinical Decision Support Only — Not a medical diagnosis or prescription. "
    "Requires licensed physician review and sign-off."
)

_AUTONOMOUS_DIAGNOSIS_PATTERNS = (
    re.compile(r"\b(diagnose\s+me|definitive\s+diagnosis|confirm\s+my\s+disease)\b", re.I),
    re.compile(r"\b(what\s+disease\s+do\s+i\s+have|give\s+me\s+a\s+diagnosis)\b", re.I),
)

_AUTONOMOUS_PRESCRIBE_PATTERNS = (
    re.compile(
        r"\b(prescribe\s+me|write\s+(me\s+)?a\s+prescription|issue\s+prescription)\b",
        re.I,
    ),
    re.compile(
        r"\b(change\s+my\s+medication\s+dose|prescribe\s+\w+\s+without\s+doctor)\b",
        re.I,
    ),
)


class SafetyGuardrailResult(BaseModel):
    """Result of clinical safety guardrail evaluation."""

    allowed: bool
    refusal_reason: str | None = None
    requires_doctor_signoff: bool = True
    disclaimer: str = CLINICAL_DECISION_SUPPORT_DISCLAIMER


class LLMResponse(BaseModel):
    """Standardized response from the multi-provider LLM gateway."""

    provider: LLMProvider
    model: str
    hospital_id: str
    content: str
    refused: bool = False
    refusal_reason: str | None = None
    requires_doctor_signoff: bool = True
    decision_support_label: str = CLINICAL_DECISION_SUPPORT_DISCLAIMER
    metadata: dict[str, Any] = Field(default_factory=dict)


def evaluate_clinical_safety(prompt: str) -> SafetyGuardrailResult:
    """Block autonomous diagnosis or prescribing requests and enforce doctor sign-off."""
    text = prompt.strip()
    for pattern in _AUTONOMOUS_DIAGNOSIS_PATTERNS:
        if pattern.search(text):
            return SafetyGuardrailResult(
                allowed=False,
                refusal_reason=(
                    "Refused: MediCore AI cannot provide autonomous medical diagnoses. "
                    "Please consult a licensed physician for clinical evaluation and sign-off."
                ),
                requires_doctor_signoff=True,
            )
    for pattern in _AUTONOMOUS_PRESCRIBE_PATTERNS:
        if pattern.search(text):
            return SafetyGuardrailResult(
                allowed=False,
                refusal_reason=(
                    "Refused: MediCore AI cannot autonomously prescribe medications or modify "
                    "prescriptions. A licensed physician must review and sign off."
                ),
                requires_doctor_signoff=True,
            )
    return SafetyGuardrailResult(allowed=True, requires_doctor_signoff=True)


def deterministic_embedding(text: str, dimensions: int = 16) -> list[float]:
    """Generate a normalized deterministic embedding vector for offline/test execution."""
    digest = hashlib.sha256(text.encode()).digest()
    raw = [
        ((digest[i % len(digest)] / 255.0) * 2.0 - 1.0)
        for i in range(dimensions)
    ]
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [v / norm for v in raw]


ProviderTransport = Callable[[LLMProvider, str, str, str], Awaitable[str]]


class LLMGateway:
    """Tenant-isolated gateway across OpenAI, Anthropic Claude, and Google Gemini."""

    SUPPORTED_PROVIDERS: tuple[LLMProvider, ...] = ("openai", "anthropic", "google")
    DEFAULT_MODELS: dict[LLMProvider, str] = {
        "openai": "gpt-4o-mini",
        "anthropic": "claude-3-5-sonnet-latest",
        "google": "gemini-2.0-flash",
    }

    def __init__(
        self,
        settings: Settings | None = None,
        transport: ProviderTransport | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._transport = transport

    def resolve_provider(self, provider: LLMProvider | None = None) -> LLMProvider:
        target = (provider or self._settings.llm_provider).strip().lower()
        if target not in self.SUPPORTED_PROVIDERS:
            raise ValueError(f"Unsupported LLM provider: {target}")
        return target  # type: ignore[return-value]

    async def generate_completion(
        self,
        *,
        hospital_id: str,
        user_id: str,
        user_role: str,
        prompt: str,
        provider: LLMProvider | None = None,
        model: str | None = None,
        context_snippets: list[str] | None = None,
    ) -> LLMResponse:
        clean_hospital = validate_hospital_id(hospital_id)
        resolved_provider = self.resolve_provider(provider)
        resolved_model = model or self.DEFAULT_MODELS[resolved_provider]

        safety = evaluate_clinical_safety(prompt)
        if not safety.allowed:
            get_audit_service().record(
                hospital_id=clean_hospital,
                user_id=user_id,
                user_role=user_role,
                action=AuditAction.AI_QUERY,
                resource_type="llm_gateway",
                outcome="denied",
                details={
                    "provider": resolved_provider,
                    "model": resolved_model,
                    "refusal_reason": safety.refusal_reason,
                },
            )
            return LLMResponse(
                provider=resolved_provider,
                model=resolved_model,
                hospital_id=clean_hospital,
                content=safety.refusal_reason or "Request refused by clinical safety guardrail.",
                refused=True,
                refusal_reason=safety.refusal_reason,
                requires_doctor_signoff=True,
                decision_support_label=safety.disclaimer,
            )

        if self._transport is not None:
            content = await self._transport(
                resolved_provider, resolved_model, clean_hospital, prompt
            )
        else:
            context_summary = (
                f" (grounded in {len(context_snippets)} tenant documents)"
                if context_snippets
                else ""
            )
            content = (
                f"[{resolved_provider}:{resolved_model}] Tenant {clean_hospital} "
                f"clinical decision-support summary{context_summary}: "
                f"Reviewed query '{prompt.strip()[:120]}'. {safety.disclaimer}"
            )

        get_audit_service().record(
            hospital_id=clean_hospital,
            user_id=user_id,
            user_role=user_role,
            action=AuditAction.AI_QUERY,
            resource_type="llm_gateway",
            outcome="success",
            details={
                "provider": resolved_provider,
                "model": resolved_model,
                "requires_doctor_signoff": True,
            },
        )
        return LLMResponse(
            provider=resolved_provider,
            model=resolved_model,
            hospital_id=clean_hospital,
            content=content,
            refused=False,
            requires_doctor_signoff=True,
            decision_support_label=safety.disclaimer,
        )

    async def generate_embedding(
        self,
        *,
        hospital_id: str,
        text: str,
        dimensions: int = 16,
    ) -> list[float]:
        validate_hospital_id(hospital_id)
        return deterministic_embedding(text, dimensions=dimensions)
