"""Integration tests for Story 3.1-3.3: patient intake, timeline, conflict-free scheduling, EMR."""

import base64
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.audit import AuditAction, get_audit_service
from app.core.security import Role, clear_revoked_tokens_memory, create_token_pair
from app.main import create_app
from app.modules.appointments.router import get_appointment_service
from app.modules.appointments.service import AppointmentService, InMemoryAppointmentStore
from app.modules.emr.router import get_emr_service
from app.modules.emr.service import EmrService, EmrStore
from app.modules.patients.router import get_patient_service
from app.modules.patients.service import InMemoryPatientStore, PatientService
from app.modules.staff.router import get_staff_service
from app.modules.staff.service import InMemoryStaffStore, StaffService


@pytest.fixture()
def clinical_test_context():
    clear_revoked_tokens_memory()
    staff_store = InMemoryStaffStore()
    appt_store = InMemoryAppointmentStore(staff_store)
    patient_store = InMemoryPatientStore()
    emr_store = EmrStore()

    patient_store.bind_timeline_providers(
        appointments_provider=lambda hosp_id, pid: [
            a
            for a in staff_store.appointments.values()
            if str(a.hospital_id) == hosp_id and a.patient_id == pid
        ],
        emr_provider=lambda hosp_id, pid: [
            ver
            for versions in emr_store._records.values()
            for ver in versions
            if ver.hospital_id == hosp_id and ver.patient_id == pid
        ],
    )

    staff_service = StaffService(staff_store)
    appt_service = AppointmentService(appt_store)
    patient_service = PatientService(patient_store)
    emr_service = EmrService(store=emr_store)

    app = create_app()
    app.dependency_overrides[get_staff_service] = lambda: staff_service
    app.dependency_overrides[get_appointment_service] = lambda: appt_service
    app.dependency_overrides[get_patient_service] = lambda: patient_service
    app.dependency_overrides[get_emr_service] = lambda: emr_service

    hosp_a_id = str(uuid.uuid4())
    hosp_b_id = str(uuid.uuid4())
    doctor_user_id = str(uuid.uuid4())

    admin_a_token = create_token_pair(
        str(uuid.uuid4()), hosp_a_id, Role.HOSPITAL_ADMIN
    )["access_token"]
    receptionist_a_token = create_token_pair(
        str(uuid.uuid4()), hosp_a_id, Role.RECEPTIONIST
    )["access_token"]
    doctor_a_token = create_token_pair(doctor_user_id, hosp_a_id, Role.DOCTOR)["access_token"]
    doctor_b_token = create_token_pair(str(uuid.uuid4()), hosp_b_id, Role.DOCTOR)["access_token"]

    return {
        "client": TestClient(app),
        "hosp_a_id": hosp_a_id,
        "hosp_b_id": hosp_b_id,
        "doctor_user_id": doctor_user_id,
        "admin_a_token": admin_a_token,
        "receptionist_a_token": receptionist_a_token,
        "doctor_a_token": doctor_a_token,
        "doctor_b_token": doctor_b_token,
    }


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_patient_intake_unique_ids_update_audit_search_and_timeline(clinical_test_context) -> None:
    ctx = clinical_test_context
    client: TestClient = ctx["client"]

    # Register two patients without MRN; system generates unique patient_number
    p1 = client.post(
        "/api/v1/patients",
        json={
            "full_name": "Elena Rostova",
            "date_of_birth": "1988-05-14",
            "gender": "female",
            "phone": "+1-555-0101",
            "blood_group": "A+",
            "emergency_contact_name": "Viktor Rostov",
            "emergency_contact_phone": "+1-555-0102",
            "emergency_contact_relation": "spouse",
            "allergies": ["Penicillin"],
            "medications": ["Metformin 500mg"],
            "existing_conditions": ["Type 2 Diabetes"],
            "previous_visits": [
                {
                    "visit_date": "2025-11-10T09:00:00Z",
                    "reason": "Annual Checkup",
                    "notes": "Baseline labs normal.",
                }
            ],
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert p1.status_code == 201
    p1_data = p1.json()
    assert p1_data["patient_number"].startswith("PAT-")
    assert p1_data["allergies"] == ["Penicillin"]

    p2 = client.post(
        "/api/v1/patients",
        json={
            "full_name": "Marcus Vance",
            "date_of_birth": "1975-09-22",
            "blood_group": "O-",
            "existing_conditions": ["Hypertension"],
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert p2.status_code == 201
    assert p2.json()["patient_number"] != p1_data["patient_number"]

    # Update patient 1 and verify audit log
    patch_res = client.patch(
        f"/api/v1/patients/{p1_data['id']}",
        json={
            "allergies": ["Penicillin", "Sulfa"],
            "medications": ["Metformin 500mg", "Lisinopril 10mg"],
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["allergies"] == ["Penicillin", "Sulfa"]

    audit_events = get_audit_service()._memory_sink.list_events(hospital_id=ctx["hosp_a_id"])
    assert any(
        ev.action == AuditAction.DATA_UPDATE.value
        and ev.resource_type == "patient"
        and ev.resource_id == p1_data["id"]
        for ev in audit_events
    )

    # Search & filter
    search_res = client.get(
        "/api/v1/patients",
        params={"q": "Rostova", "blood_group": "A+", "condition": "Diabetes"},
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert search_res.status_code == 200
    assert len(search_res.json()) == 1
    assert search_res.json()[0]["id"] == p1_data["id"]

    # Cross-tenant isolation: Hospital B cannot see Hospital A patients
    other_tenant = client.get("/api/v1/patients", headers=_auth(ctx["doctor_b_token"]))
    assert other_tenant.status_code == 200
    assert other_tenant.json() == []

    # Upload medical document
    doc_res = client.post(
        f"/api/v1/patients/{p1_data['id']}/documents",
        json={
            "title": "HbA1c Lab Report",
            "document_type": "lab_report",
            "file_name": "hba1c.pdf",
            "content_type": "application/pdf",
            "content_base64": base64.b64encode(b"HbA1c: 6.4%").decode("ascii"),
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert doc_res.status_code == 201
    assert doc_res.json()["s3_key"].startswith(f"tenants/{ctx['hosp_a_id']}/patients/")

    # Chronological timeline aggregates intake, previous visit, and uploaded document
    timeline_res = client.get(
        f"/api/v1/patients/{p1_data['id']}/timeline",
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert timeline_res.status_code == 200
    events = timeline_res.json()["events"]
    event_types = [ev["event_type"] for ev in events]
    assert "previous_visit" in event_types
    assert "patient_registered" in event_types
    assert "medical_document" in event_types
    timestamps = [ev["occurred_at"] for ev in events]
    assert timestamps == sorted(timestamps)


def test_appointment_conflict_rejection_confirm_cancel_and_emr_versions(
    clinical_test_context,
) -> None:
    ctx = clinical_test_context
    client: TestClient = ctx["client"]

    # Setup department, doctor, availability, and patient
    dept = client.post(
        "/api/v1/departments",
        json={"name": "General Medicine", "code": "GENMED"},
        headers=_auth(ctx["admin_a_token"]),
    )
    assert dept.status_code == 201
    doctor = client.post(
        "/api/v1/doctors",
        json={
            "user_id": ctx["doctor_user_id"],
            "department_id": dept.json()["id"],
            "full_name": "Dr. House",
            "email": "house@alpha.test",
            "specialization": "Diagnostics",
        },
        headers=_auth(ctx["admin_a_token"]),
    )
    assert doctor.status_code == 201
    doctor_id = doctor.json()["id"]

    target_day = date(2026, 12, 14)
    avail = client.put(
        f"/api/v1/doctors/{doctor_id}/availability",
        json={
            "windows": [
                {
                    "schedule_date": target_day.isoformat(),
                    "start_time": "09:00:00",
                    "end_time": "12:00:00",
                    "slot_duration_minutes": 30,
                    "is_available": True,
                    "is_recurring": False,
                }
            ]
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert avail.status_code == 200

    p1_id = client.post(
        "/api/v1/patients",
        json={"full_name": "Patient One", "date_of_birth": "1992-01-01"},
        headers=_auth(ctx["receptionist_a_token"]),
    ).json()["id"]
    p2_id = client.post(
        "/api/v1/patients",
        json={"full_name": "Patient Two", "date_of_birth": "1993-02-02"},
        headers=_auth(ctx["receptionist_a_token"]),
    ).json()["id"]

    # Book slot 10:00-10:30
    b1 = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doctor_id,
            "patient_id": p1_id,
            "patient_name": "Patient One",
            "scheduled_start": "2026-12-14T10:00:00Z",
            "reason": "Initial consult",
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert b1.status_code == 201
    appt_id = b1.json()["id"]

    # Overlapping booking for another patient is rejected as 409 conflict
    conflict = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doctor_id,
            "patient_id": p2_id,
            "patient_name": "Patient Two",
            "scheduled_start": "2026-12-14T10:15:00Z",
            "reason": "Conflicting consult",
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert conflict.status_code == 409

    # Emergency override succeeds despite overlap
    emerg = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doctor_id,
            "patient_id": p2_id,
            "patient_name": "Patient Two",
            "scheduled_start": "2026-12-14T10:00:00Z",
            "appointment_type": "emergency",
            "is_emergency_override": True,
            "reason": "Acute chest pain",
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert emerg.status_code == 201
    assert emerg.json()["is_emergency_override"] is True

    # Confirm and then cancel appointment 1; GET /appointments reflects status
    confirm_res = client.patch(
        f"/api/v1/appointments/{appt_id}/status",
        json={"status": "confirmed"},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert confirm_res.status_code == 200
    assert confirm_res.json()["status"] == "confirmed"
    assert confirm_res.json()["confirmed_at"] is not None

    cancel_res = client.patch(
        f"/api/v1/appointments/{appt_id}/status",
        json={"status": "cancelled"},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    listed = client.get(
        "/api/v1/appointments",
        params={"patient_id": p1_id},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert listed.status_code == 200
    assert listed.json()[0]["status"] == "cancelled"

    # EMR immutable version history & prescription
    v1 = client.post(
        "/api/v1/emr/records",
        json={
            "patient_id": p1_id,
            "chief_complaint": "Persistent cough",
            "clinical_notes": "Lungs clear on auscultation.",
            "diagnosis_codes": ["R05"],
            "treatment_plan": "Hydration and rest",
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert v1.status_code == 201
    rec_id = v1.json()["record_id"]

    v2 = client.put(
        f"/api/v1/emr/records/{rec_id}",
        json={
            "chief_complaint": "Persistent cough improving",
            "clinical_notes": "Follow-up shows improvement.",
            "diagnosis_codes": ["R05"],
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert v2.status_code == 200
    assert v2.json()["version"] == 2

    versions = client.get(
        f"/api/v1/emr/records/{rec_id}/versions",
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert versions.status_code == 200
    assert [v["version"] for v in versions.json()] == [1, 2]

    rx = client.post(
        "/api/v1/emr/prescriptions",
        json={
            "patient_id": p1_id,
            "record_id": rec_id,
            "medication_name": "Amoxicillin",
            "dosage": "500mg",
            "frequency": "TID",
            "duration_days": 7,
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert rx.status_code == 201
    assert rx.json()["medication_name"] == "Amoxicillin"


def test_recurring_series_emergency_double_book_and_reminder_dispatch(
    clinical_test_context,
) -> None:
    ctx = clinical_test_context
    client: TestClient = ctx["client"]

    dept = client.post(
        "/api/v1/departments",
        json={"name": "Cardiology", "code": "CARDIO"},
        headers=_auth(ctx["admin_a_token"]),
    )
    assert dept.status_code == 201
    doctor = client.post(
        "/api/v1/doctors",
        json={
            "user_id": ctx["doctor_user_id"],
            "department_id": dept.json()["id"],
            "full_name": "Dr. Strange",
            "email": "strange@alpha.test",
            "specialization": "Cardiology",
        },
        headers=_auth(ctx["admin_a_token"]),
    )
    assert doctor.status_code == 201
    doctor_id = doctor.json()["id"]

    # Recurring Monday availability (09:00-12:00 UTC) + unavailable block on 2026-12-28 10:00-11:00
    avail = client.put(
        f"/api/v1/doctors/{doctor_id}/availability",
        json={
            "windows": [
                {
                    "day_of_week": 0,
                    "start_time": "09:00:00",
                    "end_time": "12:00:00",
                    "slot_duration_minutes": 30,
                    "is_available": True,
                    "is_recurring": True,
                },
                {
                    "schedule_date": "2026-12-28",
                    "start_time": "10:00:00",
                    "end_time": "11:00:00",
                    "slot_duration_minutes": 30,
                    "is_available": False,
                    "is_recurring": False,
                    "override_reason": "Board review",
                },
            ]
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert avail.status_code == 200

    p1_id = client.post(
        "/api/v1/patients",
        json={"full_name": "Recurring Patient", "date_of_birth": "1985-04-12"},
        headers=_auth(ctx["receptionist_a_token"]),
    ).json()["id"]
    p2_id = client.post(
        "/api/v1/patients",
        json={"full_name": "Urgent Patient", "date_of_birth": "1979-08-20"},
        headers=_auth(ctx["receptionist_a_token"]),
    ).json()["id"]

    # Recurring 3-week series at 10:00 fails atomically because week 3 (2026-12-28) is blocked
    blocked_series = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doctor_id,
            "patient_id": p1_id,
            "patient_name": "Recurring Patient",
            "scheduled_start": "2026-12-14T10:00:00Z",
            "appointment_type": "follow_up",
            "is_recurring": True,
            "recurrence_rule": "weekly",
            "recurrence_count": 3,
            "reason": "Blocked follow-up",
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert blocked_series.status_code == 409

    # Recurring 3-week series at 09:00 succeeds with 3 conflict-free slots
    series_res = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doctor_id,
            "patient_id": p1_id,
            "patient_name": "Recurring Patient",
            "scheduled_start": "2026-12-14T09:00:00Z",
            "appointment_type": "follow_up",
            "is_recurring": True,
            "recurrence_rule": "weekly",
            "recurrence_count": 3,
            "reason": "Cardiac rehab",
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert series_res.status_code == 201
    series_body = series_res.json()
    assert series_body["occurrences_created"] == 3
    assert len(series_body["series_appointment_ids"]) == 3
    assert series_body["recurrence_group_id"] is not None
    first_appt_id = series_body["id"]

    # Confirm the first appointment
    confirm_res = client.patch(
        f"/api/v1/appointments/{first_appt_id}/status",
        json={"status": "confirmed"},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert confirm_res.status_code == 200
    assert confirm_res.json()["status"] == "confirmed"

    # Emergency override against occupied confirmed slot applies explicit double_booked_priority
    # without dropping the confirmed booking
    emerg_res = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doctor_id,
            "patient_id": p2_id,
            "patient_name": "Urgent Patient",
            "scheduled_start": "2026-12-14T09:00:00Z",
            "appointment_type": "emergency",
            "is_emergency_override": True,
            "reason": "Acute arrhythmia",
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert emerg_res.status_code == 201
    emerg_body = emerg_res.json()
    assert emerg_body["is_emergency_override"] is True
    assert emerg_body["emergency_override_policy"] == "double_booked_priority"
    assert first_appt_id in emerg_body["overridden_appointment_ids"]

    # Verify original confirmed appointment is preserved
    appts_p1 = client.get(
        "/api/v1/appointments",
        params={"patient_id": p1_id},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert appts_p1.status_code == 200
    assert len(appts_p1.json()) == 3
    assert appts_p1.json()[0]["status"] == "confirmed"

    # Dispatch reminder for the confirmed appointment via reminder scheduling endpoint
    dispatch_res = client.post(
        "/api/v1/appointments/reminders/dispatch",
        json={"appointment_id": first_appt_id, "lead_minutes": 1440},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert dispatch_res.status_code == 200
    assert dispatch_res.json()["queued_count"] == 1
    assert first_appt_id in dispatch_res.json()["dispatched_appointment_ids"]
