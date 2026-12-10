from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.audit import (
    GENESIS_HASH,
    AuditAction,
    AuditService,
    insert_audit_event_db,
)
from app.core.logging import bind_log_context, clear_log_context, reset_log_context


def test_audit_service_records_immutable_hash_chained_events() -> None:
    service = AuditService()
    tokens = bind_log_context(request_id="req-audit-1", user_id="doc-7")
    try:
        ev1 = service.record(
            hospital_id="hosp-1",
            action=AuditAction.AUTH_LOGIN,
            resource_type="session",
            resource_id="sess-1",
            user_role="doctor",
            details={"password": "must-not-leak", "method": "password"},
        )
        ev2 = service.record(
            hospital_id="hosp-1",
            action=AuditAction.DATA_READ,
            resource_type="patient",
            resource_id="pat-99",
            user_role="doctor",
        )
    finally:
        reset_log_context(tokens)
        clear_log_context()

    assert ev1.previous_hash == GENESIS_HASH
    assert ev2.previous_hash == ev1.event_hash
    assert ev1.request_id == "req-audit-1"
    assert ev1.user_id == "doc-7"
    assert ev1.details["password"] == "[REDACTED]"
    assert ev1.details["method"] == "password"
    assert service.count_events(hospital_id="hosp-1") == 2
    assert service.verify_chain(service.list_events(hospital_id="hosp-1")) is True

    # Immutability check: AuditEvent cannot be mutated
    with pytest.raises(ValidationError):
        ev1.action = "tampered"  # type: ignore[misc]

    # Tamper detection check
    tampered_ev1 = ev1.model_copy(update={"outcome": "denied"})
    assert service.verify_chain([tampered_ev1, ev2]) is False


def test_audit_service_has_no_update_or_delete_methods() -> None:
    service = AuditService()
    assert not hasattr(service, "delete")
    assert not hasattr(service, "update")
    assert not hasattr(service, "clear")


@pytest.mark.asyncio
async def test_insert_audit_event_db_executes_insert_only() -> None:
    service = AuditService()
    event = service.record(
        hospital_id="hosp-db",
        action=AuditAction.DATA_CREATE,
        resource_type="prescription",
        resource_id="rx-1",
        user_id="doc-1",
    )

    class DummySession:
        def __init__(self) -> None:
            self.execute = AsyncMock()

    session = DummySession()
    await insert_audit_event_db(session, event)  # type: ignore[arg-type]
    session.execute.assert_awaited_once()
    sql_text = str(session.execute.call_args.args[0])
    assert "INSERT INTO audit_logs" in sql_text
