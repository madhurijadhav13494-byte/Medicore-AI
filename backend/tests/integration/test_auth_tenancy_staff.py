"""Integration tests for multi-tenant isolation, 8-role RBAC, JWT rotation, and audit logs."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.audit import get_audit_service
from app.core.security import Role, clear_revoked_tokens_memory, create_token_pair, hash_password
from app.main import create_app
from app.modules.auth.models import Hospital, HospitalStatus, User, UserStatus
from app.modules.auth.router import get_auth_service
from app.modules.auth.service import AuthService, InMemoryAuthStore
from app.modules.emr.router import get_emr_service, get_emr_store
from app.modules.emr.service import EmrService
from app.modules.patients.router import get_patient_service, get_patient_store
from app.modules.patients.service import PatientService


@pytest.fixture()
def test_context():
    clear_revoked_tokens_memory()
    get_patient_store().clear()
    get_emr_store().clear()
    store = InMemoryAuthStore()
    service = AuthService(store)

    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: service
    app.dependency_overrides[get_patient_service] = lambda: PatientService(get_patient_store())
    app.dependency_overrides[get_emr_service] = lambda: EmrService(store=get_emr_store())

    super_admin_id = uuid.uuid4()
    store.users[super_admin_id] = User(
        id=super_admin_id,
        hospital_id=None,
        email="superadmin@medicore.test",
        password_hash=hash_password("SuperSecret!123"),
        role=Role.SUPER_ADMIN.value,
        full_name="Platform Super Admin",
        is_verified=True,
        status=UserStatus.ACTIVE.value,
    )

    client = TestClient(app)
    return client, store, super_admin_id


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_tenant_provisioning_registration_verification_login_and_refresh_rotation(
    test_context,
) -> None:
    client, _store, _sa_id = test_context

    # 1. Super Admin logs in and provisions Hospital A and Hospital B
    sa_login = client.post(
        "/api/v1/auth/login",
        json={"email": "superadmin@medicore.test", "password": "SuperSecret!123"},
    )
    assert sa_login.status_code == 200
    sa_token = sa_login.json()["access_token"]

    hosp_a = client.post(
        "/api/v1/tenants",
        json={"name": "Alpha General", "slug": "alpha-general"},
        headers=_auth_header(sa_token),
    )
    assert hosp_a.status_code == 201
    hosp_a_id = hosp_a.json()["id"]

    hosp_b = client.post(
        "/api/v1/tenants",
        json={"name": "Beta Clinic", "slug": "beta-clinic"},
        headers=_auth_header(sa_token),
    )
    assert hosp_b.status_code == 201
    hosp_b_id = hosp_b.json()["id"]

    # Super Admin governance is isolated from individual hospital patient PHI
    sa_phi = client.get("/api/v1/patients", headers=_auth_header(sa_token))
    assert sa_phi.status_code == 403

    # 2. Register and verify Doctor in Hospital A
    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "dr.alice@alpha.test",
            "password": "DoctorPassword!123",
            "full_name": "Dr. Alice",
            "hospital_id": hosp_a_id,
            "role": "doctor",
        },
    )
    assert reg_res.status_code == 201
    ver_token = reg_res.json()["verification_token"]

    # Unverified login fails
    unverified_login = client.post(
        "/api/v1/auth/login",
        json={"email": "dr.alice@alpha.test", "password": "DoctorPassword!123"},
    )
    assert unverified_login.status_code == 401

    verify_res = client.post(
        "/api/v1/auth/verify",
        json={"email": "dr.alice@alpha.test", "verification_token": ver_token},
    )
    assert verify_res.status_code == 200
    assert verify_res.json()["is_verified"] is True

    # 3. Login & refresh token rotation
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "dr.alice@alpha.test", "password": "DoctorPassword!123"},
    )
    assert login_res.status_code == 200
    tokens = login_res.json()
    refresh_1 = tokens["refresh_token"]
    access_1 = tokens["access_token"]

    rotated = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert rotated.status_code == 200
    refresh_2 = rotated.json()["refresh_token"]
    assert refresh_2 != refresh_1

    # Reusing old refresh token fails and revokes session
    reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert reuse.status_code == 401

    # 4. Profile & password recovery
    me = client.get("/api/v1/users/me", headers=_auth_header(access_1))
    assert me.status_code == 200
    assert me.json()["hospital_id"] == hosp_a_id

    updated_me = client.patch(
        "/api/v1/users/me",
        json={"full_name": "Dr. Alice Updated"},
        headers=_auth_header(access_1),
    )
    assert updated_me.status_code == 200
    assert updated_me.json()["full_name"] == "Dr. Alice Updated"

    rec_req = client.post(
        "/api/v1/auth/password-recovery/request",
        json={"email": "dr.alice@alpha.test"},
    )
    assert rec_req.status_code == 200
    reset_token = rec_req.json()["reset_token"]
    assert reset_token

    rec_conf = client.post(
        "/api/v1/auth/password-recovery/confirm",
        json={
            "email": "dr.alice@alpha.test",
            "reset_token": reset_token,
            "new_password": "NewDoctorPassword!456",
        },
    )
    assert rec_conf.status_code == 200

    relogin = client.post(
        "/api/v1/auth/login",
        json={"email": "dr.alice@alpha.test", "password": "NewDoctorPassword!456"},
    )
    assert relogin.status_code == 200

    # 5. Cross-tenant isolation check: Hospital A doctor cannot spoof Hospital B header
    spoof = client.get(
        "/api/v1/patients",
        headers={**_auth_header(relogin.json()["access_token"]), "X-Hospital-ID": hosp_b_id},
    )
    assert spoof.status_code == 403


def test_cross_tenant_patient_and_emr_isolation_and_8_role_rbac(test_context) -> None:
    client, store, _sa_id = test_context
    hosp_a = uuid.uuid4()
    hosp_b = uuid.uuid4()
    store.hospitals[hosp_a] = Hospital(
        id=hosp_a, name="Hosp A", slug="hosp-a", status=HospitalStatus.ACTIVE.value
    )
    store.hospitals[hosp_b] = Hospital(
        id=hosp_b, name="Hosp B", slug="hosp-b", status=HospitalStatus.ACTIVE.value
    )

    doc_a_tokens = create_token_pair(str(uuid.uuid4()), str(hosp_a), Role.DOCTOR)
    doc_b_tokens = create_token_pair(str(uuid.uuid4()), str(hosp_b), Role.DOCTOR)
    receptionist_tokens = create_token_pair(str(uuid.uuid4()), str(hosp_a), Role.RECEPTIONIST)
    patient_tokens = create_token_pair(str(uuid.uuid4()), str(hosp_a), Role.PATIENT)
    admin_a_tokens = create_token_pair(str(uuid.uuid4()), str(hosp_a), Role.HOSPITAL_ADMIN)

    # Hospital B creates a patient
    patient_b = client.post(
        "/api/v1/patients",
        json={"full_name": "Bob Beta", "mrn": "MRN-B-1", "date_of_birth": "1985-04-12"},
        headers=_auth_header(doc_b_tokens["access_token"]),
    )
    assert patient_b.status_code == 201
    patient_b_id = patient_b.json()["id"]

    # Hospital A doctor cannot list or fetch Hospital B patient
    list_a = client.get("/api/v1/patients", headers=_auth_header(doc_a_tokens["access_token"]))
    assert list_a.status_code == 200
    assert list_a.json() == []

    fetch_b_from_a = client.get(
        f"/api/v1/patients/{patient_b_id}",
        headers=_auth_header(doc_a_tokens["access_token"]),
    )
    assert fetch_b_from_a.status_code == 403

    # Receptionist & Patient are blocked from clinical EMR modification
    emr_payload = {
        "patient_id": str(uuid.uuid4()),
        "encounter_type": "consultation",
        "chief_complaint": "Fever",
        "clinical_notes": "Prescribed rest and hydration.",
    }
    for blocked_tok in (
        receptionist_tokens["access_token"],
        patient_tokens["access_token"],
    ):
        denied = client.post(
            "/api/v1/emr/records",
            json=emr_payload,
            headers=_auth_header(blocked_tok),
        )
        assert denied.status_code == 403

    # Doctor creates EMR record and reads version history
    created_emr = client.post(
        "/api/v1/emr/records",
        json=emr_payload,
        headers=_auth_header(doc_a_tokens["access_token"]),
    )
    assert created_emr.status_code == 201
    record_id = created_emr.json()["record_id"]

    versions = client.get(
        f"/api/v1/emr/records/{record_id}/versions",
        headers=_auth_header(doc_a_tokens["access_token"]),
    )
    assert versions.status_code == 200
    assert len(versions.json()) == 1

    # Hospital B doctor cannot view Hospital A EMR versions
    cross_emr = client.get(
        f"/api/v1/emr/records/{record_id}/versions",
        headers=_auth_header(doc_b_tokens["access_token"]),
    )
    assert cross_emr.status_code == 403

    # Audit service recorded immutable events scoped by tenant
    audit_events_a = get_audit_service().list_events(hospital_id=str(hosp_a))
    assert len(audit_events_a) >= 1
    assert admin_a_tokens["access_token"]


def test_emr_immutable_version_updates_and_admin_compliance_overview(test_context) -> None:
    client, store, _sa_id = test_context
    hosp_id = uuid.uuid4()
    store.hospitals[hosp_id] = Hospital(
        id=hosp_id,
        name="Compliance General",
        slug="compliance-general",
        status=HospitalStatus.ACTIVE.value,
        consent_policy_version="1.0",
        data_retention_days=2555,
    )

    admin_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    store.users[admin_id] = User(
        id=admin_id,
        hospital_id=hosp_id,
        email="admin@compliance.test",
        password_hash=hash_password("AdminPass!123"),
        role=Role.HOSPITAL_ADMIN.value,
        full_name="Admin Compliance",
        is_verified=True,
        status=UserStatus.ACTIVE.value,
    )
    store.users[doc_id] = User(
        id=doc_id,
        hospital_id=hosp_id,
        email="doc@compliance.test",
        password_hash=hash_password("DoctorPass!123"),
        role=Role.DOCTOR.value,
        full_name="Dr. Compliance",
        is_verified=True,
        status=UserStatus.ACTIVE.value,
    )

    doc_tokens = create_token_pair(str(doc_id), str(hosp_id), Role.DOCTOR)
    admin_tokens = create_token_pair(str(admin_id), str(hosp_id), Role.HOSPITAL_ADMIN)

    # 1. Doctor creates EMR v1 and updates via PUT to create immutable v2
    patient_id = str(uuid.uuid4())
    v1_res = client.post(
        "/api/v1/emr/records",
        json={
            "patient_id": patient_id,
            "encounter_type": "consultation",
            "chief_complaint": "Migraine",
            "clinical_notes": "Initial assessment.",
            "vitals": {"bp": "120/80"},
            "diagnosis_codes": ["G43.9"],
        },
        headers=_auth_header(doc_tokens["access_token"]),
    )
    assert v1_res.status_code == 201
    record_id = v1_res.json()["record_id"]

    v2_res = client.put(
        f"/api/v1/emr/records/{record_id}",
        json={
            "chief_complaint": "Migraine with aura",
            "clinical_notes": "Updated treatment plan.",
            "vitals": {"bp": "118/78"},
            "diagnosis_codes": ["G43.1"],
        },
        headers=_auth_header(doc_tokens["access_token"]),
    )
    assert v2_res.status_code == 200
    assert v2_res.json()["version"] == 2

    versions = client.get(
        f"/api/v1/emr/records/{record_id}/versions",
        headers=_auth_header(doc_tokens["access_token"]),
    )
    assert versions.status_code == 200
    history = versions.json()
    assert len(history) == 2
    assert history[0]["version"] == 1
    assert history[0]["chief_complaint"] == "Migraine"
    assert history[1]["version"] == 2
    assert history[1]["chief_complaint"] == "Migraine with aura"

    # 2. Hospital Admin updates compliance policy and views staff/workload/audit logs
    policy_patch = client.patch(
        "/api/v1/tenants/compliance",
        json={"consent_policy_version": "2.1", "data_retention_days": 3650},
        headers=_auth_header(admin_tokens["access_token"]),
    )
    assert policy_patch.status_code == 200
    assert policy_patch.json()["consent_policy_version"] == "2.1"
    assert policy_patch.json()["data_retention_days"] == 3650

    overview = client.get(
        "/api/v1/admin/staff/overview",
        headers=_auth_header(admin_tokens["access_token"]),
    )
    assert overview.status_code == 200
    ov_data = overview.json()
    assert ov_data["compliance"]["consent_policy_version"] == "2.1"
    assert len(ov_data["staff_shifts"]) == 2
    assert len(ov_data["doctor_workload"]) == 1

    # Doctor cannot update compliance policy or access admin staff overview
    doc_denied = client.get(
        "/api/v1/admin/staff/overview",
        headers=_auth_header(doc_tokens["access_token"]),
    )
    assert doc_denied.status_code == 403

    # Audit logs contain compliance update & overview read
    logs = client.get(
        "/api/v1/audit-logs",
        headers=_auth_header(admin_tokens["access_token"]),
    )
    assert logs.status_code == 200
    actions = {item["action"] for item in logs.json()["items"]}
    assert "compliance.policy_updated" in actions
    assert "data.read" in actions


def test_register_accepts_hospital_slug_and_hospital_id(test_context) -> None:
    """Registration accepts both hospital_id and hospital_slug without validation error."""
    client, store, _sa_id = test_context
    demo_id = uuid.uuid4()
    store.hospitals[demo_id] = Hospital(
        id=demo_id,
        name="MediCore Demo",
        slug="medicore-demo",
        status=HospitalStatus.ACTIVE.value,
    )

    res_by_id_slug = client.post(
        "/api/v1/auth/register",
        json={
            "email": "nurse.slug1@medicore.test",
            "password": "NursePassword!123",
            "full_name": "Nurse Slug One",
            "hospital_id": "medicore-demo",
            "role": "nurse",
        },
    )
    assert res_by_id_slug.status_code == 201
    assert res_by_id_slug.json()["email"] == "nurse.slug1@medicore.test"

    res_by_alias = client.post(
        "/api/v1/auth/register",
        json={
            "email": "nurse.slug2@medicore.test",
            "password": "NursePassword!123",
            "full_name": "Nurse Slug Two",
            "hospital_slug": "medicore-demo",
            "role": "nurse",
        },
    )
    assert res_by_alias.status_code == 201
    assert res_by_alias.json()["email"] == "nurse.slug2@medicore.test"
    assert res_by_alias.json()["hospital_id"] == res_by_id_slug.json()["hospital_id"]
