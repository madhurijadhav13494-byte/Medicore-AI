"""Multi-agent LangChain orchestration with RBAC, tenant scoping, and clinical guardrails."""

from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from app.core.audit import AuditAction, get_audit_service
from app.core.security import AuthenticatedUser, AuthorizationError, Permission
from app.modules.ai_assistant.llm_gateway import (
    CLINICAL_DECISION_SUPPORT_DISCLAIMER,
    LLMGateway,
)
from app.modules.ai_assistant.rag_service import TenantRagService

AgentDomain = Literal[
    "administration",
    "appointments",
    "pharmacy",
    "laboratory",
    "analytics",
]

AGENT_REQUIRED_PERMISSIONS: dict[AgentDomain, frozenset[Permission]] = {
    "administration": frozenset({Permission.USERS_MANAGE, Permission.AUDIT_READ}),
    "appointments": frozenset({Permission.APPOINTMENTS_READ}),
    "pharmacy": frozenset({Permission.PRESCRIPTIONS_READ, Permission.PRESCRIPTIONS_DISPENSE}),
    "laboratory": frozenset({Permission.LAB_RESULTS_READ}),
    "analytics": frozenset({Permission.AUDIT_READ, Permission.PATIENTS_READ}),
}

AGENT_PROMPT_TEMPLATE = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are the MediCore AI {domain} specialist agent for hospital {hospital_id}. "
            "Follow strict tenant isolation and clinical decision-support boundaries.",
        ),
        ("human", "{query}"),
    ]
)


class AgentExecutionResult(BaseModel):
    """Structured output from a domain-specific AI agent."""

    domain: AgentDomain
    hospital_id: str
    user_id: str
    response: str
    refused: bool = False
    requires_doctor_signoff: bool = True
    decision_support_label: str = CLINICAL_DECISION_SUPPORT_DISCLAIMER
    citations: list[str] = Field(default_factory=list)


class MultiAgentOrchestrator:
    """Routes requests to specialized domain agents with RBAC and tenant scoping."""

    def __init__(
        self,
        *,
        gateway: LLMGateway | None = None,
        rag_service: TenantRagService | None = None,
    ) -> None:
        self._gateway = gateway or LLMGateway()
        self._rag = rag_service or TenantRagService(self._gateway)

    def _authorize_domain(self, actor: AuthenticatedUser, domain: AgentDomain) -> None:
        if Permission.AI_ASSISTANT_USE not in actor.permissions and not (
            actor.permissions & AGENT_REQUIRED_PERMISSIONS[domain]
        ):
            raise AuthorizationError(
                f"Role '{actor.role.value}' is not authorized for AI assistant"
            )
        allowed_perms = AGENT_REQUIRED_PERMISSIONS[domain]
        if not (actor.permissions & allowed_perms):
            raise AuthorizationError(
                f"Role '{actor.role.value}' lacks permission for '{domain}' agent"
            )

    async def run_agent(
        self,
        *,
        actor: AuthenticatedUser,
        domain: AgentDomain,
        query: str,
    ) -> AgentExecutionResult:
        self._authorize_domain(actor, domain)

        formatted_messages = AGENT_PROMPT_TEMPLATE.format_messages(
            domain=domain,
            hospital_id=actor.hospital_id,
            query=query,
        )
        formatted_prompt = "\n".join(str(m.content) for m in formatted_messages)
        matches = await self._rag.similarity_search(
            hospital_id=actor.hospital_id,
            query=query,
            top_k=3,
        )
        citations = [f"{m.title} ({m.document_id})" for m in matches]
        snippets = [m.content for m in matches]

        llm_result = await self._gateway.generate_completion(
            hospital_id=actor.hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            prompt=formatted_prompt,
            context_snippets=snippets,
        )
        get_audit_service().record(
            hospital_id=actor.hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.AI_QUERY,
            resource_type=f"agent.{domain}",
            outcome="denied" if llm_result.refused else "success",
            details={
                "domain": domain,
                "citations_count": len(citations),
                "requires_doctor_signoff": True,
            },
        )
        return AgentExecutionResult(
            domain=domain,
            hospital_id=actor.hospital_id,
            user_id=actor.user_id,
            response=llm_result.content,
            refused=llm_result.refused,
            requires_doctor_signoff=llm_result.requires_doctor_signoff,
            decision_support_label=llm_result.decision_support_label,
            citations=citations,
        )
