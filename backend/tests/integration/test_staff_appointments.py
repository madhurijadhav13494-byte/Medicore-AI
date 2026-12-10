"""Integration tests for Story 2.1-2.3: departments, staff, availability, appointments, workload."""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.security import Role, clear_revoked_tokens_memory, create_token_pair
from app.main import create_app
from app.modules.appointments.router import get_appointment_service
from app.modules.appointments.service import AppointmentService, InMemoryAppointmentStore
from app.modules.staff.router import get_staff_service
from app.modules.staff.service import InMemoryStaffStore, StaffService


@pytest.fixture()
def staff_test_context():
    clear_revoked_tokens_memory()
    staff_store = InMemoryStaffStore()
    appt_store = InMemoryAppointmentStore(staff_store)
    staff_service = StaffService(staff_store)
    appt_service = AppointmentService(appt_store)

    app = create_app()
    app.dependency_overrides[get_staff_service] = lambda: staff_service
    app.dependency_overrides[get_appointment_service] = lambda: appt_service

    hosp_a_id = str(uuid.uuid4())
    hosp_b_id = str(uuid.uuid4())

    admin_a_token = create_token_pair(
        user_id=str(uuid.uuid4()),
        hospital_id=hosp_a_id,
        role=Role.HOSPITAL_ADMIN,
    )["access_token"]
    admin_b_token = create_token_pair(
        user_id=str(uuid.uuid4()),
        hospital_id=hosp_b_id,
        role=Role.HOSPITAL_ADMIN,
    )["access_token"]
    doctor_a_user_id = str(uuid.uuid4())
    doctor_a_token = create_token_pair(
        user_id=doctor_a_user_id,
        hospital_id=hosp_a_id,
        role=Role.DOCTOR,
    )["access_token"]
    receptionist_a_token = create_token_pair(
        user_id=str(uuid.uuid4()),
        hospital_id=hosp_a_id,
        role=Role.RECEPTIONIST,
    )["access_token"]

    client = TestClient(app)
    return {
        "client": client,
        "hosp_a_id": hosp_a_id,
        "hosp_b_id": hosp_b_id,
        "admin_a_token": admin_a_token,
        "admin_b_token": admin_b_token,
        "doctor_a_user_id": doctor_a_user_id,
        "doctor_a_token": doctor_a_token,
        "receptionist_a_token": receptionist_a_token,
    }


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_departments_doctors_staff_crud_and_tenant_isolation(staff_test_context) -> None:
    ctx = staff_test_context
    client: TestClient = ctx["client"]

    # Create department in Hospital A
    dept_res = client.post(
        "/api/v1/departments",
        json={"name": "Cardiology", "code": "cardio", "description": "Heart care"},
        headers=_auth(ctx["admin_a_token"]),
    )
    assert dept_res.status_code == 201
    dept_id = dept_res.json()["id"]
    assert dept_res.json()["code"] == "CARDIO"

    # Create doctor in Hospital A
    doc_res = client.post(
        "/api/v1/doctors",
        json={
            "user_id": ctx["doctor_a_user_id"],
            "department_id": dept_id,
            "full_name": "Dr. Alice Morgan",
            "email": "dr.alice@alpha.test",
            "specialization": "Interventional Cardiology",
            "license_number": "MED-9001",
        },
        headers=_auth(ctx["admin_a_token"]),
    )
    assert doc_res.status_code == 201
    doc_id = doc_res.json()["id"]
    assert doc_res.json()["department_name"] == "Cardiology"

    # Update doctor specialization
    patch_doc = client.patch(
        f"/api/v1/doctors/{doc_id}",
        json={"specialization": "Electrophysiology"},
        headers=_auth(ctx["admin_a_token"]),
    )
    assert patch_doc.status_code == 200
    assert patch_doc.json()["specialization"] == "Electrophysiology"

    # Query doctors in Hospital A
    docs_a = client.get("/api/v1/doctors", headers=_auth(ctx["admin_a_token"]))
    assert docs_a.status_code == 200
    assert len(docs_a.json()) == 1
    assert docs_a.json()[0]["specialization"] == "Electrophysiology"

    # Create staff & update department assignment
    staff_res = client.post(
        "/api/v1/staff",
        json={
            "full_name": "Nurse Nina",
            "email": "nina@alpha.test",
            "role": "nurse",
        },
        headers=_auth(ctx["admin_a_token"]),
    )
    assert staff_res.status_code == 201
    staff_id = staff_res.json()["id"]

    assign_res = client.patch(
        f"/api/v1/staff/{staff_id}/assignments",
        json={"department_id": dept_id},
        headers=_auth(ctx["admin_a_token"]),
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["department_id"] == dept_id

    # Cross-tenant isolation: Hospital B sees zero records from Hospital A
    docs_b = client.get("/api/v1/doctors", headers=_auth(ctx["admin_b_token"]))
    assert docs_b.status_code == 200
    assert docs_b.json() == []

    staff_b = client.get("/api/v1/staff", headers=_auth(ctx["admin_b_token"]))
    assert staff_b.status_code == 200
    assert staff_b.json() == []

    depts_b = client.get("/api/v1/departments", headers=_auth(ctx["admin_b_token"]))
    assert depts_b.status_code == 200
    assert depts_b.json() == []

    # Cross-tenant mutation blocked
    cross_patch = client.patch(
        f"/api/v1/doctors/{doc_id}",
        json={"specialization": "Tampered"},
        headers=_auth(ctx["admin_b_token"]),
    )
    assert cross_patch.status_code == 403


def test_availability_unavailability_conflict_emergency_and_workload(
    staff_test_context,
) -> None:
    ctx = staff_test_context
    client: TestClient = ctx["client"]

    dept_res = client.post(
        "/api/v1/departments",
        json={"name": "Neurology", "code": "NEURO"},
        headers=_auth(ctx["admin_a_token"]),
    )
    dept_id = dept_res.json()["id"]

    doc_res = client.post(
        "/api/v1/doctors",
        json={
            "user_id": ctx["doctor_a_user_id"],
            "department_id": dept_id,
            "full_name": "Dr. Alice Morgan",
            "email": "dr.alice@alpha.test",
            "specialization": "Neurology",
        },
        headers=_auth(ctx["admin_a_token"]),
    )
    doc_id = doc_res.json()["id"]

    target_date = date(2026, 12, 14)  # Monday (day_of_week=0)

    # Doctor sets availability via PUT and blocks 10:00-11:00 as unavailable
    avail_res = client.put(
        f"/api/v1/doctors/{doc_id}/availability",
        json={
            "shift_date": target_date.isoformat(),
            "record_shift_attendance": True,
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
                    "schedule_date": target_date.isoformat(),
                    "start_time": "10:00:00",
                    "end_time": "11:00:00",
                    "slot_duration_minutes": 30,
                    "is_available": False,
                    "is_recurring": False,
                    "override_reason": "Surgical round",
                },
            ],
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert avail_res.status_code == 200
    assert avail_res.json()["attendance_recorded"] is True

    # Attendance record was stored
    att_res = client.get("/api/v1/staff/attendance", headers=_auth(ctx["admin_a_token"]))
    assert att_res.status_code == 200
    assert len(att_res.json()) == 1
    assert att_res.json()[0]["staff_id"] == doc_id

    # Query slots: 09:00, 09:30, 11:00, 11:30 should be available; 10:00 and 10:30 excluded
    slots_res = client.get(
        f"/api/v1/doctors/{doc_id}/slots",
        params={"target_date": target_date.isoformat()},
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert slots_res.status_code == 200
    slot_starts = [s["slot_start"] for s in slots_res.json()]
    assert len(slot_starts) == 4
    assert all("T10:" not in s for s in slot_starts)

    # Normal booking during unavailable range fails with 409
    blocked_book = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doc_id,
            "patient_id": str(uuid.uuid4()),
            "patient_name": "John Doe",
            "scheduled_start": "2026-12-14T10:00:00Z",
            "duration_minutes": 30,
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert blocked_book.status_code == 409

    # Book 09:00 slot succeeds and triggers reminder
    patient_id = str(uuid.uuid4())
    book_ok = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doc_id,
            "patient_id": patient_id,
            "patient_name": "Jane Doe",
            "scheduled_start": "2026-12-14T09:00:00Z",
            "duration_minutes": 30,
            "reason": "Migraine follow-up",
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert book_ok.status_code == 201
    appt_id = book_ok.json()["id"]
    assert book_ok.json()["reminder_sent"] is True

    # Duplicate/conflicting booking at 09:00 rejected
    conflict_book = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doc_id,
            "patient_id": str(uuid.uuid4()),
            "scheduled_start": "2026-12-14T09:00:00Z",
            "duration_minutes": 30,
        },
        headers=_auth(ctx["receptionist_a_token"]),
    )
    assert conflict_book.status_code == 409

    # Emergency override booking during unavailable/conflicting time succeeds
    emerg_book = client.post(
        "/api/v1/appointments",
        json={
            "doctor_id": doc_id,
            "patient_id": str(uuid.uuid4()),
            "patient_name": "Emergency Case",
            "scheduled_start": "2026-12-14T10:00:00Z",
            "duration_minutes": 30,
            "appointment_type": "emergency",
            "is_emergency_override": True,
            "reason": "Acute stroke triage",
        },
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert emerg_book.status_code == 201
    assert emerg_book.json()["is_emergency_override"] is True

    # Transition first appointment to completed
    status_res = client.patch(
        f"/api/v1/appointments/{appt_id}/status",
        json={"status": "completed", "notes": "Consultation finished"},
        headers=_auth(ctx["doctor_a_token"]),
    )
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "completed"

    # Workload stats reflect per-doctor appointment counts scoped to Hospital A
    workload_a = client.get("/api/v1/staff/workload", headers=_auth(ctx["admin_a_token"]))
    assert workload_a.status_code == 200
    w_data = workload_a.json()
    assert w_data["total_doctors"] == 1
    assert w_data["total_appointments"] == 2
    assert w_data["doctors"][0]["completed_appointments"] == 1
    assert w_data["doctors"][0]["scheduled_appointments"] == 1

    # Hospital B workload is isolated (0 doctors, 0 appointments)
    workload_b = client.get("/api/v1/staff/workload", headers=_auth(ctx["admin_b_token"]))
    assert workload_b.status_code == 200
    assert workload_b.json()["total_doctors"] == 0
    assert workload_b.json()["total_appointments"] == 0
