import hashlib
import json
import logging
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_log_context, sanitize_log_data

AuditOutcome = Literal["success", "failure", "denied"]
GENESIS_HASH = "0" * 64


class AuditAction(StrEnum):
    """Standardized audit event action names for FR-004 compliance."""

    AUTH_LOGIN = "auth.login"
    AUTH_LOGOUT = "auth.logout"
    AUTH_TOKEN_REFRESH = "auth.token_refresh"
    AUTH_FAILED = "auth.failed"
    DATA_READ = "data.read"
    DATA_CREATE = "data.create"
    DATA_UPDATE = "data.update"
    DATA_DELETE = "data.delete"
    RBAC_DENIED = "rbac.denied"
    TENANT_VIOLATION = "tenant.violation"
    AI_QUERY = "ai.query"


class AuditEvent(BaseModel):
    """Immutable, tamper-evident audit log record."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    hospital_id: str
    user_id: str | None = None
    user_role: str | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    outcome: AuditOutcome = "success"
    ip_address: str | None = None
    request_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    previous_hash: str = GENESIS_HASH
    event_hash: str = ""


def compute_event_hash(event: AuditEvent) -> str:
    """Compute a deterministic SHA-256 hash chaining this event to previous_hash."""
    canonical = {
        "event_id": event.event_id,
        "timestamp": event.timestamp.astimezone(UTC).isoformat(),
        "hospital_id": event.hospital_id,
        "user_id": event.user_id,
        "user_role": event.user_role,
        "action": event.action,
        "resource_type": event.resource_type,
        "resource_id": event.resource_id,
        "outcome": event.outcome,
        "ip_address": event.ip_address,
        "request_id": event.request_id,
        "details": event.details,
        "previous_hash": event.previous_hash,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


class AuditSink(Protocol):
    """Append-only sink protocol for audit events."""

    def append(self, event: AuditEvent) -> None:
        """Persist a single immutable AuditEvent."""


class InMemoryAuditSink:
    """Append-only in-memory audit sink (exposes no update or delete methods)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[AuditEvent] = []

    def append(self, event: AuditEvent) -> None:
        with self._lock:
            self._events.append(event)

    def list_events(self, *, hospital_id: str | None = None) -> tuple[AuditEvent, ...]:
        """Return an immutable snapshot of recorded audit events."""
        with self._lock:
            if hospital_id is None:
                return tuple(self._events)
            return tuple(ev for ev in self._events if ev.hospital_id == hospital_id)

    def count(self, *, hospital_id: str | None = None) -> int:
        with self._lock:
            if hospital_id is None:
                return len(self._events)
            return sum(1 for ev in self._events if ev.hospital_id == hospital_id)


class JsonLoggerAuditSink:
    """Emit immutable audit records to the dedicated structured audit logger."""

    def __init__(self, logger_name: str = "medicore.audit") -> None:
        self._logger = logging.getLogger(logger_name)

    def append(self, event: AuditEvent) -> None:
        self._logger.info(
            "Audit event recorded",
            extra={
                "audit_event": event.model_dump(mode="json"),
            },
        )


async def insert_audit_event_db(session: AsyncSession, event: AuditEvent) -> None:
    """Append an audit event to PostgreSQL using an INSERT-only statement."""
    await session.execute(
        text(
            """
            INSERT INTO audit_logs (
                event_id, timestamp, hospital_id, user_id, user_role,
                action, resource_type, resource_id, outcome, ip_address,
                request_id, details, previous_hash, event_hash
            ) VALUES (
                :event_id, :timestamp, :hospital_id, :user_id, :user_role,
                :action, :resource_type, :resource_id, :outcome, :ip_address,
                :request_id, :details, :previous_hash, :event_hash
            )
            """
        ),
        {
            "event_id": event.event_id,
            "timestamp": event.timestamp,
            "hospital_id": event.hospital_id,
            "user_id": event.user_id,
            "user_role": event.user_role,
            "action": event.action,
            "resource_type": event.resource_type,
            "resource_id": event.resource_id,
            "outcome": event.outcome,
            "ip_address": event.ip_address,
            "request_id": event.request_id,
            "details": json.dumps(event.details, default=str),
            "previous_hash": event.previous_hash,
            "event_hash": event.event_hash,
        },
    )


class AuditService:
    """Append-only immutable audit logging service with SHA-256 hash chaining."""

    def __init__(self, sinks: Sequence[AuditSink] | None = None) -> None:
        self._lock = threading.Lock()
        self._last_hash = GENESIS_HASH
        self._memory_sink = InMemoryAuditSink()
        self._sinks: list[AuditSink] = (
            list(sinks) if sinks is not None else [self._memory_sink, JsonLoggerAuditSink()]
        )

    def record(
        self,
        *,
        hospital_id: str,
        action: AuditAction | str,
        resource_type: str,
        user_id: str | None = None,
        user_role: str | None = None,
        resource_id: str | None = None,
        outcome: AuditOutcome = "success",
        ip_address: str | None = None,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> AuditEvent:
        """Create, hash-chain, and append an immutable AuditEvent to all sinks."""
        clean_hospital = hospital_id.strip()
        if not clean_hospital:
            raise ValueError("hospital_id must not be empty")
        clean_resource = resource_type.strip()
        if not clean_resource:
            raise ValueError("resource_type must not be empty")

        action_str = action.value if isinstance(action, AuditAction) else action.strip()
        if not action_str:
            raise ValueError("action must not be empty")

        log_ctx = get_log_context()
        resolved_request_id = request_id or log_ctx.get("request_id")
        resolved_user_id = user_id if user_id is not None else log_ctx.get("user_id")
        sanitized_details = sanitize_log_data(details or {})

        with self._lock:
            draft = AuditEvent(
                hospital_id=clean_hospital,
                user_id=resolved_user_id,
                user_role=user_role,
                action=action_str,
                resource_type=clean_resource,
                resource_id=resource_id,
                outcome=outcome,
                ip_address=ip_address,
                request_id=resolved_request_id,
                details=sanitized_details,
                previous_hash=self._last_hash,
                event_hash="",
            )
            digest = compute_event_hash(draft)
            finalized = draft.model_copy(update={"event_hash": digest})
            for sink in self._sinks:
                sink.append(finalized)
            self._last_hash = digest
            return finalized

    def list_events(self, *, hospital_id: str | None = None) -> tuple[AuditEvent, ...]:
        """Return immutable recorded events from the in-memory sink."""
        return self._memory_sink.list_events(hospital_id=hospital_id)

    def count_events(self, *, hospital_id: str | None = None) -> int:
        """Return the number of recorded audit events."""
        return self._memory_sink.count(hospital_id=hospital_id)

    @staticmethod
    def verify_chain(events: Sequence[AuditEvent]) -> bool:
        """Verify that a sequence of AuditEvents forms an untampered hash chain."""
        expected_prev = GENESIS_HASH
        for event in events:
            if event.previous_hash != expected_prev:
                return False
            if compute_event_hash(event) != event.event_hash:
                return False
            expected_prev = event.event_hash
        return True


_audit_service = AuditService()


def get_audit_service() -> AuditService:
    """Return the process-wide append-only AuditService instance."""
    return _audit_service
