"""Transactional appointment scheduling, availability slots, conflict prevention, and reminders."""

import asyncio
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_service
from app.core.security import AuthenticatedUser, AuthorizationError, Role
from app.core.tenancy import assert_resource_tenant
from app.modules.appointments.models import Appointment, AppointmentStatus, AppointmentType
from app.modules.appointments.schemas import (
    AppointmentCreateRequest,
    AppointmentResponse,
    AppointmentStatusUpdateRequest,
    AvailableSlotResponse,
    DoctorAvailabilityResponse,
    DoctorAvailabilityUpdateRequest,
    ReminderDispatchRequest,
    ReminderDispatchResponse,
)
from app.modules.staff.models import (
    AttendanceStatus,
    DoctorSchedule,
    StaffAttendance,
    StaffProfile,
)
from app.modules.staff.schemas import DoctorScheduleResponse
from app.modules.staff.service import InMemoryStaffStore, get_in_memory_staff_store
from app.workers.worker import enqueue_worker_job, process_appointment_reminder

_ACTIVE_APPOINTMENT_STATUSES = {
    AppointmentStatus.SCHEDULED.value,
    AppointmentStatus.CONFIRMED.value,
    AppointmentStatus.CHECKED_IN.value,
    AppointmentStatus.IN_PROGRESS.value,
}

_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    AppointmentStatus.SCHEDULED.value: {
        AppointmentStatus.CONFIRMED.value,
        AppointmentStatus.CHECKED_IN.value,
        AppointmentStatus.IN_PROGRESS.value,
        AppointmentStatus.COMPLETED.value,
        AppointmentStatus.CANCELLED.value,
        AppointmentStatus.NO_SHOW.value,
    },
    AppointmentStatus.CONFIRMED.value: {
        AppointmentStatus.CHECKED_IN.value,
        AppointmentStatus.IN_PROGRESS.value,
        AppointmentStatus.COMPLETED.value,
        AppointmentStatus.CANCELLED.value,
        AppointmentStatus.NO_SHOW.value,
    },
    AppointmentStatus.CHECKED_IN.value: {
        AppointmentStatus.IN_PROGRESS.value,
        AppointmentStatus.COMPLETED.value,
        AppointmentStatus.CANCELLED.value,
        AppointmentStatus.NO_SHOW.value,
    },
    AppointmentStatus.IN_PROGRESS.value: {
        AppointmentStatus.COMPLETED.value,
        AppointmentStatus.CANCELLED.value,
    },
    AppointmentStatus.COMPLETED.value: set(),
    AppointmentStatus.CANCELLED.value: set(),
    AppointmentStatus.NO_SHOW.value: set(),
}


def _require_hospital_uuid(actor: AuthenticatedUser) -> uuid.UUID:
    if actor.role == Role.SUPER_ADMIN or actor.hospital_id is None:
        raise AuthorizationError("Operation requires a hospital-scoped tenant user")
    return uuid.UUID(str(actor.hospital_id))


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _overlaps(start_a: time, end_a: time, start_b: time, end_b: time) -> bool:
    return start_a < end_b and end_a > start_b


def _dt_overlaps(
    start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime
) -> bool:
    return _ensure_utc(start_a) < _ensure_utc(end_b) and _ensure_utc(end_a) > _ensure_utc(start_b)


async def _enqueue_reminder_best_effort(
    appointment: Appointment,
    *,
    lead_minutes: int = 60,
    channel: str = "in_app+email",
) -> tuple[bool, str | None]:
    """Queue an appointment reminder on ARQ, falling back to in-process dispatch if offline."""
    job_payload = {
        "hospital_id": str(appointment.hospital_id),
        "appointment_id": str(appointment.id),
        "patient_id": str(appointment.patient_id),
        "patient_name": appointment.patient_name,
        "doctor_id": str(appointment.doctor_id),
        "scheduled_start": _ensure_utc(appointment.scheduled_start).isoformat(),
        "lead_minutes": lead_minutes,
        "channel": channel,
    }
    try:
        job_id = await asyncio.wait_for(
            enqueue_worker_job("process_appointment_reminder", job_payload),
            timeout=0.5,
        )
        return True, job_id
    except Exception:
        await process_appointment_reminder(
            {"job_try": 1, "max_tries": 1, "jobs_processed": 0},
            job_payload,
        )
        return True, None


class AppointmentStore(Protocol):
    """Persistence contract for doctor availability and appointments."""

    async def get_doctor(self, doctor_id: uuid.UUID) -> StaffProfile | None: ...
    async def list_doctor_schedules(
        self, hospital_id: uuid.UUID, doctor_id: uuid.UUID
    ) -> list[DoctorSchedule]: ...
    async def replace_doctor_schedules(
        self,
        hospital_id: uuid.UUID,
        doctor_id: uuid.UUID,
        schedules: list[DoctorSchedule],
        *,
        replace_existing: bool,
    ) -> list[DoctorSchedule]: ...
    async def add_attendance_records(self, records: list[StaffAttendance]) -> None: ...

    async def list_doctor_appointments(
        self, hospital_id: uuid.UUID, doctor_id: uuid.UUID
    ) -> list[Appointment]: ...
    async def list_appointments(
        self,
        hospital_id: uuid.UUID,
        *,
        doctor_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
    ) -> list[Appointment]: ...
    async def create_appointment(self, appointment: Appointment) -> Appointment: ...
    async def get_appointment(self, appointment_id: uuid.UUID) -> Appointment | None: ...
    async def update_appointment(self, appointment: Appointment) -> Appointment: ...


class InMemoryAppointmentStore:
    """In-memory store sharing state with InMemoryStaffStore for fast tests."""

    def __init__(self, staff_store: InMemoryStaffStore | None = None) -> None:
        self._staff_store = staff_store or get_in_memory_staff_store()

    async def get_doctor(self, doctor_id: uuid.UUID) -> StaffProfile | None:
        return await self._staff_store.get_staff(doctor_id)

    async def list_doctor_schedules(
        self, hospital_id: uuid.UUID, doctor_id: uuid.UUID
    ) -> list[DoctorSchedule]:
        return [
            s
            for s in self._staff_store.schedules.values()
            if s.hospital_id == hospital_id and s.doctor_id == doctor_id
        ]

    async def replace_doctor_schedules(
        self,
        hospital_id: uuid.UUID,
        doctor_id: uuid.UUID,
        schedules: list[DoctorSchedule],
        *,
        replace_existing: bool,
    ) -> list[DoctorSchedule]:
        if replace_existing:
            to_delete = [
                sid
                for sid, s in self._staff_store.schedules.items()
                if s.hospital_id == hospital_id and s.doctor_id == doctor_id
            ]
            for sid in to_delete:
                del self._staff_store.schedules[sid]
        now = datetime.now(UTC)
        for sched in schedules:
            sched.created_at = sched.created_at or now
            sched.updated_at = now
            self._staff_store.schedules[sched.id] = sched
        return await self.list_doctor_schedules(hospital_id, doctor_id)

    async def add_attendance_records(self, records: list[StaffAttendance]) -> None:
        for rec in records:
            await self._staff_store.create_attendance(rec)

    async def list_doctor_appointments(
        self, hospital_id: uuid.UUID, doctor_id: uuid.UUID
    ) -> list[Appointment]:
        return [
            a
            for a in self._staff_store.appointments.values()
            if a.hospital_id == hospital_id and a.doctor_id == doctor_id
        ]

    async def list_appointments(
        self,
        hospital_id: uuid.UUID,
        *,
        doctor_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
    ) -> list[Appointment]:
        items = [
            a for a in self._staff_store.appointments.values() if a.hospital_id == hospital_id
        ]
        if doctor_id is not None:
            items = [a for a in items if a.doctor_id == doctor_id]
        if patient_id is not None:
            items = [a for a in items if a.patient_id == patient_id]
        return sorted(items, key=lambda a: a.scheduled_start)

    async def create_appointment(self, appointment: Appointment) -> Appointment:
        now = datetime.now(UTC)
        appointment.created_at = appointment.created_at or now
        appointment.updated_at = now
        self._staff_store.appointments[appointment.id] = appointment
        return appointment

    async def get_appointment(self, appointment_id: uuid.UUID) -> Appointment | None:
        return self._staff_store.appointments.get(appointment_id)

    async def update_appointment(self, appointment: Appointment) -> Appointment:
        appointment.updated_at = datetime.now(UTC)
        self._staff_store.appointments[appointment.id] = appointment
        return appointment


class SqlAlchemyAppointmentStore:
    """Async SQLAlchemy-backed store for doctor schedules and transactional appointments."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_doctor(self, doctor_id: uuid.UUID) -> StaffProfile | None:
        stmt = select(StaffProfile).where(StaffProfile.id == doctor_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_doctor_schedules(
        self, hospital_id: uuid.UUID, doctor_id: uuid.UUID
    ) -> list[DoctorSchedule]:
        stmt = (
            select(DoctorSchedule)
            .where(
                DoctorSchedule.hospital_id == hospital_id,
                DoctorSchedule.doctor_id == doctor_id,
            )
            .order_by(DoctorSchedule.day_of_week.asc(), DoctorSchedule.start_time.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def replace_doctor_schedules(
        self,
        hospital_id: uuid.UUID,
        doctor_id: uuid.UUID,
        schedules: list[DoctorSchedule],
        *,
        replace_existing: bool,
    ) -> list[DoctorSchedule]:
        if replace_existing:
            await self._session.execute(
                delete(DoctorSchedule).where(
                    DoctorSchedule.hospital_id == hospital_id,
                    DoctorSchedule.doctor_id == doctor_id,
                )
            )
        for sched in schedules:
            self._session.add(sched)
        await self._session.commit()
        return await self.list_doctor_schedules(hospital_id, doctor_id)

    async def add_attendance_records(self, records: list[StaffAttendance]) -> None:
        for rec in records:
            self._session.add(rec)
        await self._session.commit()

    async def list_doctor_appointments(
        self, hospital_id: uuid.UUID, doctor_id: uuid.UUID
    ) -> list[Appointment]:
        stmt = select(Appointment).where(
            Appointment.hospital_id == hospital_id,
            Appointment.doctor_id == doctor_id,
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_appointments(
        self,
        hospital_id: uuid.UUID,
        *,
        doctor_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
    ) -> list[Appointment]:
        stmt = select(Appointment).where(Appointment.hospital_id == hospital_id)
        if doctor_id is not None:
            stmt = stmt.where(Appointment.doctor_id == doctor_id)
        if patient_id is not None:
            stmt = stmt.where(Appointment.patient_id == patient_id)
        stmt = stmt.order_by(Appointment.scheduled_start.asc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def create_appointment(self, appointment: Appointment) -> Appointment:
        self._session.add(appointment)
        await self._session.commit()
        await self._session.refresh(appointment)
        return appointment

    async def get_appointment(self, appointment_id: uuid.UUID) -> Appointment | None:
        stmt = select(Appointment).where(Appointment.id == appointment_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def update_appointment(self, appointment: Appointment) -> Appointment:
        await self._session.commit()
        await self._session.refresh(appointment)
        return appointment


class AppointmentService:
    """Scheduling service enforcing conflict prevention, unavailability, and emergency rules."""

    def __init__(self, store: AppointmentStore) -> None:
        self._store = store

    async def _require_doctor_in_tenant(
        self, doctor_id: uuid.UUID, hospital_id: uuid.UUID
    ) -> StaffProfile:
        doctor = await self._store.get_doctor(doctor_id)
        if doctor is None or doctor.role != Role.DOCTOR.value:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doctor not found")
        assert_resource_tenant(str(doctor.hospital_id), str(hospital_id), allow_super_admin=False)
        return doctor

    async def save_doctor_availability(
        self,
        actor: AuthenticatedUser,
        doctor_id: uuid.UUID,
        payload: DoctorAvailabilityUpdateRequest,
    ) -> DoctorAvailabilityResponse:
        hospital_id = _require_hospital_uuid(actor)
        doctor = await self._require_doctor_in_tenant(doctor_id, hospital_id)

        if actor.role == Role.DOCTOR:
            actor_uid = uuid.UUID(actor.user_id)
            if doctor.user_id is not None and doctor.user_id != actor_uid:
                raise AuthorizationError("Doctors may only update their own availability")

        new_schedules: list[DoctorSchedule] = []
        attendance_records: list[StaffAttendance] = []
        target_shift_date = payload.shift_date or datetime.now(UTC).date()

        for win in payload.windows:
            new_schedules.append(
                DoctorSchedule(
                    id=uuid.uuid4(),
                    hospital_id=hospital_id,
                    doctor_id=doctor.id,
                    day_of_week=win.day_of_week,
                    schedule_date=win.schedule_date,
                    start_time=win.start_time,
                    end_time=win.end_time,
                    slot_duration_minutes=win.slot_duration_minutes,
                    is_available=win.is_available,
                    is_recurring=win.is_recurring,
                    override_reason=win.override_reason,
                )
            )
            if payload.record_shift_attendance and win.is_available:
                attendance_records.append(
                    StaffAttendance(
                        id=uuid.uuid4(),
                        hospital_id=hospital_id,
                        staff_id=doctor.id,
                        shift_date=win.schedule_date or target_shift_date,
                        shift_start=win.start_time,
                        shift_end=win.end_time,
                        shift_window=(
                            f"{win.start_time.strftime('%H:%M')} - "
                            f"{win.end_time.strftime('%H:%M')} UTC"
                        ),
                        attendance_status=AttendanceStatus.SCHEDULED.value,
                        notes=win.override_reason or "Consultation shift from availability",
                    )
                )

        saved = await self._store.replace_doctor_schedules(
            hospital_id,
            doctor.id,
            new_schedules,
            replace_existing=payload.replace_existing,
        )
        if attendance_records:
            await self._store.add_attendance_records(attendance_records)

        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="doctor_availability",
            resource_id=str(doctor.id),
            outcome="success",
            details={
                "windows_count": len(saved),
                "attendance_recorded": bool(attendance_records),
            },
        )
        return DoctorAvailabilityResponse(
            doctor_id=doctor.id,
            hospital_id=hospital_id,
            windows=[DoctorScheduleResponse.model_validate(s) for s in saved],
            attendance_recorded=bool(attendance_records),
        )

    async def get_doctor_availability(
        self, actor: AuthenticatedUser, doctor_id: uuid.UUID
    ) -> list[DoctorScheduleResponse]:
        hospital_id = _require_hospital_uuid(actor)
        await self._require_doctor_in_tenant(doctor_id, hospital_id)
        schedules = await self._store.list_doctor_schedules(hospital_id, doctor_id)
        return [DoctorScheduleResponse.model_validate(s) for s in schedules]

    async def get_available_slots(
        self,
        actor: AuthenticatedUser,
        doctor_id: uuid.UUID,
        target_date: date,
    ) -> list[AvailableSlotResponse]:
        hospital_id = _require_hospital_uuid(actor)
        doctor = await self._require_doctor_in_tenant(doctor_id, hospital_id)
        if not doctor.is_available:
            return []

        schedules = await self._store.list_doctor_schedules(hospital_id, doctor_id)
        appointments = await self._store.list_doctor_appointments(hospital_id, doctor_id)
        active_appointments = [
            a for a in appointments if a.status in _ACTIVE_APPOINTMENT_STATUSES
        ]

        day_of_week = target_date.weekday()
        available_windows = [
            s
            for s in schedules
            if s.is_available
            and (
                s.schedule_date == target_date
                or (s.is_recurring and s.day_of_week == day_of_week)
            )
        ]
        unavailable_windows = [
            s
            for s in schedules
            if not s.is_available
            and (
                s.schedule_date == target_date
                or (s.is_recurring and s.day_of_week == day_of_week)
            )
        ]

        slots: list[AvailableSlotResponse] = []
        seen_starts: set[datetime] = set()
        for win in available_windows:
            cursor = datetime.combine(target_date, win.start_time, tzinfo=UTC)
            window_end = datetime.combine(target_date, win.end_time, tzinfo=UTC)
            step = timedelta(minutes=win.slot_duration_minutes)

            while cursor + step <= window_end:
                slot_end = cursor + step
                slot_start_t = cursor.time()
                slot_end_t = slot_end.time()

                blocked = any(
                    _overlaps(slot_start_t, slot_end_t, blk.start_time, blk.end_time)
                    for blk in unavailable_windows
                )
                booked = any(
                    _dt_overlaps(cursor, slot_end, appt.scheduled_start, appt.scheduled_end)
                    for appt in active_appointments
                )
                if not blocked and not booked and cursor not in seen_starts:
                    seen_starts.add(cursor)
                    slots.append(
                        AvailableSlotResponse(
                            doctor_id=doctor_id,
                            slot_start=cursor,
                            slot_end=slot_end,
                            duration_minutes=win.slot_duration_minutes,
                            is_available=True,
                        )
                    )
                cursor = slot_end

        return sorted(slots, key=lambda s: s.slot_start)

    async def book_appointment(
        self,
        actor: AuthenticatedUser,
        payload: AppointmentCreateRequest,
    ) -> AppointmentResponse:
        hospital_id = _require_hospital_uuid(actor)
        doctor = await self._require_doctor_in_tenant(payload.doctor_id, hospital_id)

        start_dt = _ensure_utc(payload.scheduled_start)
        end_dt = _ensure_utc(payload.scheduled_end or start_dt + timedelta(minutes=30))
        is_emergency = (
            payload.is_emergency_override
            or payload.appointment_type == AppointmentType.EMERGENCY
        )

        recurrence_count = payload.recurrence_count if payload.is_recurring else 1
        recurrence_days_map = {
            "daily": 1,
            "weekly": 7,
            "biweekly": 14,
            "monthly": 30,
        }
        recurrence_days = recurrence_days_map.get(payload.recurrence_rule or "weekly", 7)
        recurrence_group_id = uuid.uuid4() if payload.is_recurring else None

        occurrences = [
            (
                start_dt + timedelta(days=idx * recurrence_days),
                end_dt + timedelta(days=idx * recurrence_days),
            )
            for idx in range(recurrence_count)
        ]

        # Check doctor availability, unavailability blocks, and conflicts across occurrences
        schedules = await self._store.list_doctor_schedules(hospital_id, doctor.id)
        has_available_windows = any(s.is_available for s in schedules)
        existing = await self._store.list_doctor_appointments(hospital_id, doctor.id)
        overridden_ids: list[uuid.UUID] = []
        overrode_unavailable = False

        for occ_start, occ_end in occurrences:
            target_date = occ_start.date()
            day_of_week = target_date.weekday()
            available_windows = [
                s
                for s in schedules
                if s.is_available
                and (
                    s.schedule_date == target_date
                    or (s.is_recurring and s.day_of_week == day_of_week)
                )
            ]
            unavailable_blocks = [
                s
                for s in schedules
                if not s.is_available
                and (
                    s.schedule_date == target_date
                    or (s.is_recurring and s.day_of_week == day_of_week)
                )
                and _overlaps(occ_start.time(), occ_end.time(), s.start_time, s.end_time)
            ]
            within_available = any(
                win.start_time <= occ_start.time() and win.end_time >= occ_end.time()
                for win in available_windows
            )
            if (not doctor.is_available or unavailable_blocks) and not is_emergency:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Doctor is unavailable for the requested time range",
                )
            if has_available_windows and not within_available and not is_emergency:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Doctor has no available consultation window on {target_date.isoformat()}"
                    ),
                )
            if is_emergency and (
                not doctor.is_available
                or unavailable_blocks
                or (has_available_windows and not within_available)
            ):
                overrode_unavailable = True

            for appt in existing:
                if appt.status not in _ACTIVE_APPOINTMENT_STATUSES:
                    continue
                if (
                    appt.patient_id == payload.patient_id
                    and _ensure_utc(appt.scheduled_start) == occ_start
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Duplicate appointment for patient at the same time",
                    )
                if _dt_overlaps(occ_start, occ_end, appt.scheduled_start, appt.scheduled_end):
                    if not is_emergency:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail="Appointment slot conflicts with an existing booking",
                        )
                    if appt.id not in overridden_ids:
                        overridden_ids.append(appt.id)

        emergency_override_policy: str | None = None
        if is_emergency:
            if overridden_ids:
                emergency_override_policy = "double_booked_priority"
            elif overrode_unavailable:
                emergency_override_policy = "unavailable_window_override"
            else:
                emergency_override_policy = "emergency_priority"

        created_items: list[Appointment] = []
        for occ_start, occ_end in occurrences:
            appointment = Appointment(
                id=uuid.uuid4(),
                hospital_id=hospital_id,
                doctor_id=doctor.id,
                patient_id=payload.patient_id,
                patient_name=payload.patient_name.strip() if payload.patient_name else None,
                scheduled_start=occ_start,
                scheduled_end=occ_end,
                status=AppointmentStatus.SCHEDULED.value,
                appointment_type=payload.appointment_type.value,
                is_emergency_override=is_emergency,
                reason=payload.reason.strip() if payload.reason else None,
                notes=payload.notes.strip() if payload.notes else None,
                is_recurring=payload.is_recurring,
                recurrence_rule=payload.recurrence_rule if payload.is_recurring else None,
                recurrence_group_id=recurrence_group_id,
                reminder_sent=payload.trigger_reminder,
            )
            created_items.append(await self._store.create_appointment(appointment))

        created = created_items[0]
        reminder_queued = False
        if payload.trigger_reminder:
            reminder_queued, _ = await _enqueue_reminder_best_effort(
                created,
                lead_minutes=payload.reminder_lead_minutes,
            )

        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="appointment",
            resource_id=str(created.id),
            outcome="success",
            details={
                "doctor_id": str(doctor.id),
                "patient_id": str(created.patient_id),
                "is_emergency_override": created.is_emergency_override,
                "emergency_override_policy": emergency_override_policy,
                "overridden_appointment_ids": [str(oid) for oid in overridden_ids],
                "occurrences_created": len(created_items),
                "reminder_sent": created.reminder_sent,
                "reminder_queued": reminder_queued,
            },
        )
        return AppointmentResponse(
            id=created.id,
            hospital_id=created.hospital_id,
            doctor_id=created.doctor_id,
            doctor_name=doctor.full_name,
            patient_id=created.patient_id,
            patient_name=created.patient_name,
            scheduled_start=created.scheduled_start,
            scheduled_end=created.scheduled_end,
            status=created.status,
            appointment_type=created.appointment_type,
            is_emergency_override=created.is_emergency_override,
            reason=created.reason,
            notes=created.notes,
            is_recurring=created.is_recurring,
            recurrence_rule=created.recurrence_rule,
            recurrence_group_id=created.recurrence_group_id,
            confirmed_at=created.confirmed_at,
            cancelled_at=created.cancelled_at,
            reminder_sent=created.reminder_sent,
            occurrences_created=len(created_items),
            series_appointment_ids=[item.id for item in created_items],
            overridden_appointment_ids=overridden_ids,
            emergency_override_policy=emergency_override_policy,
            reminder_queued=reminder_queued,
            created_at=created.created_at,
            updated_at=created.updated_at,
        )

    async def list_appointments(
        self,
        actor: AuthenticatedUser,
        *,
        doctor_id: uuid.UUID | None = None,
        patient_id: uuid.UUID | None = None,
    ) -> list[AppointmentResponse]:
        hospital_id = _require_hospital_uuid(actor)
        appointments = await self._store.list_appointments(
            hospital_id,
            doctor_id=doctor_id,
            patient_id=patient_id,
        )
        results: list[AppointmentResponse] = []
        for appt in appointments:
            doc = await self._store.get_doctor(appt.doctor_id)
            results.append(
                AppointmentResponse(
                    id=appt.id,
                    hospital_id=appt.hospital_id,
                    doctor_id=appt.doctor_id,
                    doctor_name=doc.full_name if doc else None,
                    patient_id=appt.patient_id,
                    patient_name=appt.patient_name,
                    scheduled_start=appt.scheduled_start,
                    scheduled_end=appt.scheduled_end,
                    status=appt.status,
                    appointment_type=appt.appointment_type,
                    is_emergency_override=appt.is_emergency_override,
                    reason=appt.reason,
                    notes=appt.notes,
                    is_recurring=appt.is_recurring,
                    recurrence_rule=appt.recurrence_rule,
                    recurrence_group_id=appt.recurrence_group_id,
                    confirmed_at=appt.confirmed_at,
                    cancelled_at=appt.cancelled_at,
                    reminder_sent=appt.reminder_sent,
                    created_at=appt.created_at,
                    updated_at=appt.updated_at,
                )
            )
        return results

    async def update_appointment_status(
        self,
        actor: AuthenticatedUser,
        appointment_id: uuid.UUID,
        payload: AppointmentStatusUpdateRequest,
    ) -> AppointmentResponse:
        hospital_id = _require_hospital_uuid(actor)
        appointment = await self._store.get_appointment(appointment_id)
        if appointment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Appointment not found",
            )
        assert_resource_tenant(
            str(appointment.hospital_id), str(hospital_id), allow_super_admin=False
        )

        target_status = payload.status.value
        if target_status != appointment.status:
            allowed = _ALLOWED_TRANSITIONS.get(appointment.status, set())
            if target_status not in allowed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Cannot transition appointment from "
                        f"{appointment.status} to {target_status}"
                    ),
                )

        appointment.status = target_status
        reminder_queued = False
        now = datetime.now(UTC)
        if target_status == AppointmentStatus.CONFIRMED.value and appointment.confirmed_at is None:
            appointment.confirmed_at = now
            if _ensure_utc(appointment.scheduled_start) <= now + timedelta(minutes=1440):
                reminder_queued, _ = await _enqueue_reminder_best_effort(
                    appointment,
                    lead_minutes=1440,
                )
                appointment.reminder_sent = True
        if target_status == AppointmentStatus.CANCELLED.value and appointment.cancelled_at is None:
            appointment.cancelled_at = now
        if payload.notes is not None:
            appointment.notes = payload.notes.strip()
        updated = await self._store.update_appointment(appointment)
        doc = await self._store.get_doctor(updated.doctor_id)

        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="appointment",
            resource_id=str(updated.id),
            outcome="success",
            details={"status": updated.status, "reminder_queued": reminder_queued},
        )
        return AppointmentResponse(
            id=updated.id,
            hospital_id=updated.hospital_id,
            doctor_id=updated.doctor_id,
            doctor_name=doc.full_name if doc else None,
            patient_id=updated.patient_id,
            patient_name=updated.patient_name,
            scheduled_start=updated.scheduled_start,
            scheduled_end=updated.scheduled_end,
            status=updated.status,
            appointment_type=updated.appointment_type,
            is_emergency_override=updated.is_emergency_override,
            reason=updated.reason,
            notes=updated.notes,
            is_recurring=updated.is_recurring,
            recurrence_rule=updated.recurrence_rule,
            recurrence_group_id=updated.recurrence_group_id,
            confirmed_at=updated.confirmed_at,
            cancelled_at=updated.cancelled_at,
            reminder_sent=updated.reminder_sent,
            reminder_queued=reminder_queued,
            created_at=updated.created_at,
            updated_at=updated.updated_at,
        )

    async def dispatch_due_reminders(
        self,
        actor: AuthenticatedUser,
        payload: ReminderDispatchRequest,
    ) -> ReminderDispatchResponse:
        """Queue automated reminder tasks for confirmed appointments within lead time."""
        hospital_id = _require_hospital_uuid(actor)
        now = datetime.now(UTC)
        window_end = now + timedelta(minutes=payload.lead_minutes)

        if payload.appointment_id is not None:
            appt = await self._store.get_appointment(payload.appointment_id)
            if appt is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Appointment not found",
                )
            assert_resource_tenant(
                str(appt.hospital_id), str(hospital_id), allow_super_admin=False
            )
            candidates = [appt]
        else:
            candidates = await self._store.list_appointments(hospital_id)

        dispatched_ids: list[uuid.UUID] = []
        job_ids: list[str] = []
        for appt in candidates:
            if appt.status != AppointmentStatus.CONFIRMED.value:
                continue
            start_utc = _ensure_utc(appt.scheduled_start)
            if payload.appointment_id is None and not (now <= start_utc <= window_end):
                continue
            queued, job_id = await _enqueue_reminder_best_effort(
                appt,
                lead_minutes=payload.lead_minutes,
                channel=payload.channel,
            )
            if queued:
                appt.reminder_sent = True
                await self._store.update_appointment(appt)
                dispatched_ids.append(appt.id)
                if job_id:
                    job_ids.append(job_id)

        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="appointment_reminder",
            resource_id=str(payload.appointment_id or hospital_id),
            outcome="success",
            details={
                "checked_count": len(candidates),
                "queued_count": len(dispatched_ids),
                "lead_minutes": payload.lead_minutes,
            },
        )
        return ReminderDispatchResponse(
            checked_count=len(candidates),
            queued_count=len(dispatched_ids),
            dispatched_appointment_ids=dispatched_ids,
            job_ids=job_ids,
        )
