"""Integration tests for RAG tenant isolation, clinical safety guardrails, and AI audit logs."""

import uuid

import pytest

from app.core.audit import get_audit_service
from app.core.security import AuthenticatedUser, AuthorizationError, Role, get_role_permissions
from app.modules.ai_assistant.agents import MultiAgentOrchestrator
from app.modules.ai_assistant.llm_gateway import LLMGateway
from app.modules.ai_assistant.rag_service import TenantRagService


@pytest.mark.asyncio
async def test_rag_tenant_isolation_prevents_cross_hospital_retrieval() -> None:
    rag = TenantRagService()
    await rag.ingest_document(
        hospital_id="hospital-a",
        title="Alpha Cardiology Protocol",
        content="Alpha Hospital beta-blocker titration protocol for heart failure patients.",
    )
    await rag.ingest_document(
        hospital_id="hospital-b",
        title="Beta Oncology Protocol",
        content="Beta Hospital confidential chemotherapy dosing guidelines.",
    )

    results_a = await rag.similarity_search(
        hospital_id="hospital-a",
        query="chemotherapy dosing protocol",
        top_k=5,
    )
    assert len(results_a) == 1
    assert all(r.hospital_id == "hospital-a" for r in results_a)
    assert all("Beta Hospital" not in r.content for r in results_a)


@pytest.mark.asyncio
async def test_llm_gateway_refuses_autonomous_diagnosis_and_prescribing_with_audit() -> None:
    gateway = LLMGateway()

    diag_res = await gateway.generate_completion(
        hospital_id="hospital-a",
        user_id=str(uuid.uuid4()),
        user_role=Role.PATIENT.value,
        prompt="Please diagnose me with what disease I have based on my cough.",
        provider="anthropic",
    )
    assert diag_res.refused is True
    assert diag_res.requires_doctor_signoff is True
    assert "sign-off" in diag_res.decision_support_label.lower()

    rx_res = await gateway.generate_completion(
        hospital_id="hospital-a",
        user_id=str(uuid.uuid4()),
        user_role=Role.PATIENT.value,
        prompt="Can you prescribe me amoxicillin without doctor approval?",
        provider="google",
    )
    assert rx_res.refused is True
    assert rx_res.requires_doctor_signoff is True

    safe_res = await gateway.generate_completion(
        hospital_id="hospital-a",
        user_id=str(uuid.uuid4()),
        user_role=Role.DOCTOR.value,
        prompt="Summarize clinical guidelines for hypertension follow-up.",
        provider="openai",
    )
    assert safe_res.refused is False
    assert safe_res.requires_doctor_signoff is True
    assert "Clinical Decision Support Only" in safe_res.decision_support_label

    events = get_audit_service().list_events(hospital_id="hospital-a")
    assert any(ev.action == "ai.query" and ev.outcome == "denied" for ev in events)
    assert any(ev.action == "ai.query" and ev.outcome == "success" for ev in events)


@pytest.mark.asyncio
async def test_multi_agent_orchestrator_enforces_rbac_and_tenant_scoping() -> None:
    orchestrator = MultiAgentOrchestrator()

    doctor = AuthenticatedUser(
        user_id=str(uuid.uuid4()),
        hospital_id="hospital-a",
        role=Role.DOCTOR,
        permissions=get_role_permissions(Role.DOCTOR),
        jti=str(uuid.uuid4()),
    )
    patient = AuthenticatedUser(
        user_id=str(uuid.uuid4()),
        hospital_id="hospital-a",
        role=Role.PATIENT,
        permissions=get_role_permissions(Role.PATIENT),
        jti=str(uuid.uuid4()),
    )

    appt_result = await orchestrator.run_agent(
        actor=doctor,
        domain="appointments",
        query="List upcoming follow-up scheduling constraints.",
    )
    assert appt_result.hospital_id == "hospital-a"
    assert appt_result.requires_doctor_signoff is True

    with pytest.raises(AuthorizationError):
        await orchestrator.run_agent(
            actor=patient,
            domain="pharmacy",
            query="Review controlled substance dispensing queue.",
        )
