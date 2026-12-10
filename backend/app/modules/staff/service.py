"""Services and persistence stores for departments, doctors, staff, attendance, and workload."""

import uuid
from datetime import UTC, date, datetime
from typing import Protocol

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_service
from app.core.security import AuthenticatedUser, AuthorizationError, Role
from app.core.tenancy import assert_resource_tenant
from app.modules.appointments.models import Appointment, AppointmentStatus
from app.modules.staff.models import (
    AttendanceStatus,
    Department,
    DoctorSchedule,
    StaffAttendance,
    StaffProfile,
    StaffStatus,
)
from app.modules.staff.schemas import (
    DepartmentCreate,
    DepartmentResponse,
    DepartmentWorkloadStats,
    DoctorCreate,
    DoctorResponse,
    DoctorUpdate,
    DoctorWorkloadStats,
    HospitalWorkloadResponse,
    StaffAssignmentUpdate,
    StaffAttendanceCreate,
    StaffAttendanceResponse,
    StaffAttendanceUpdate,
    StaffCreate,
    StaffResponse,
)


def _require_hospital_uuid(actor: AuthenticatedUser) -> uuid.UUID:
    if actor.role == Role.SUPER_ADMIN or actor.hospital_id is None:
        raise AuthorizationError("Operation requires a hospital-scoped tenant user")
    return uuid.UUID(str(actor.hospital_id))


def _format_shift_window(attendance: StaffAttendance) -> str:
    return (
        f"{attendance.shift_start.strftime('%H:%M')} - "
        f"{attendance.shift_end.strftime('%H:%M')} UTC"
    )


class StaffStore(Protocol):
    """Persistence contract for staff, departments, schedules, attendance, and workload."""

    async def create_department(self, department: Department) -> Department: ...
    async def list_departments(self, hospital_id: uuid.UUID) -> list[Department]: ...
    async def get_department(self, department_id: uuid.UUID) -> Department | None: ...
    async def get_department_by_code(
        self, hospital_id: uuid.UUID, code: str
    ) -> Department | None: ...

    async def create_staff(self, profile: StaffProfile) -> StaffProfile: ...
    async def update_staff(self, profile: StaffProfile) -> StaffProfile: ...
    async def get_staff(self, staff_id: uuid.UUID) -> StaffProfile | None: ...
    async def get_staff_by_user_id(
        self, hospital_id: uuid.UUID, user_id: uuid.UUID
    ) -> StaffProfile | None: ...
    async def list_staff(
        self,
        hospital_id: uuid.UUID,
        *,
        role: str | None = None,
        department_id: uuid.UUID | None = None,
        specialization: str | None = None,
    ) -> list[StaffProfile]: ...

    async def create_attendance(self, record: StaffAttendance) -> StaffAttendance: ...
    async def update_attendance(self, record: StaffAttendance) -> StaffAttendance: ...
    async def get_attendance(self, attendance_id: uuid.UUID) -> StaffAttendance | None: ...
    async def list_attendance(
        self,
        hospital_id: uuid.UUID,
        *,
        staff_id: uuid.UUID | None = None,
        shift_date: date | None = None,
    ) -> list[StaffAttendance]: ...

    async def list_schedules_for_hospital(
        self, hospital_id: uuid.UUID
    ) -> list[DoctorSchedule]: ...
    async def list_appointments_for_hospital(
        self, hospital_id: uuid.UUID
    ) -> list[Appointment]: ...


class InMemoryStaffStore:
    """In-memory staff store for isolated unit and integration testing."""

    def __init__(self) -> None:
        self.departments: dict[uuid.UUID, Department] = {}
        self.staff_profiles: dict[uuid.UUID, StaffProfile] = {}
        self.schedules: dict[uuid.UUID, DoctorSchedule] = {}
        self.attendance: dict[uuid.UUID, StaffAttendance] = {}
        self.appointments: dict[uuid.UUID, Appointment] = {}

    def clear(self) -> None:
        self.departments.clear()
        self.staff_profiles.clear()
        self.schedules.clear()
        self.attendance.clear()
        self.appointments.clear()

    async def create_department(self, department: Department) -> Department:
        now = datetime.now(UTC)
        department.created_at = department.created_at or now
        department.updated_at = now
        self.departments[department.id] = department
        return department

    async def list_departments(self, hospital_id: uuid.UUID) -> list[Department]:
        return [d for d in self.departments.values() if d.hospital_id == hospital_id]

    async def get_department(self, department_id: uuid.UUID) -> Department | None:
        return self.departments.get(department_id)

    async def get_department_by_code(
        self, hospital_id: uuid.UUID, code: str
    ) -> Department | None:
        normalized = code.strip().upper()
        for dept in self.departments.values():
            if dept.hospital_id == hospital_id and dept.code.upper() == normalized:
                return dept
        return None

    async def create_staff(self, profile: StaffProfile) -> StaffProfile:
        now = datetime.now(UTC)
        profile.created_at = profile.created_at or now
        profile.updated_at = now
        self.staff_profiles[profile.id] = profile
        return profile

    async def update_staff(self, profile: StaffProfile) -> StaffProfile:
        profile.updated_at = datetime.now(UTC)
        self.staff_profiles[profile.id] = profile
        return profile

    async def get_staff(self, staff_id: uuid.UUID) -> StaffProfile | None:
        return self.staff_profiles.get(staff_id)

    async def get_staff_by_user_id(
        self, hospital_id: uuid.UUID, user_id: uuid.UUID
    ) -> StaffProfile | None:
        for profile in self.staff_profiles.values():
            if profile.hospital_id == hospital_id and profile.user_id == user_id:
                return profile
        return None

    async def list_staff(
        self,
        hospital_id: uuid.UUID,
        *,
        role: str | None = None,
        department_id: uuid.UUID | None = None,
        specialization: str | None = None,
    ) -> list[StaffProfile]:
        results = [p for p in self.staff_profiles.values() if p.hospital_id == hospital_id]
        if role is not None:
            results = [p for p in results if p.role == role]
        if department_id is not None:
            results = [p for p in results if p.department_id == department_id]
        if specialization is not None:
            needle = specialization.strip().lower()
            results = [
                p for p in results if p.specialization and needle in p.specialization.lower()
            ]
        return results

    async def create_attendance(self, record: StaffAttendance) -> StaffAttendance:
        now = datetime.now(UTC)
        record.created_at = record.created_at or now
        record.updated_at = now
        self.attendance[record.id] = record
        return record

    async def update_attendance(self, record: StaffAttendance) -> StaffAttendance:
        record.updated_at = datetime.now(UTC)
        self.attendance[record.id] = record
        return record

    async def get_attendance(self, attendance_id: uuid.UUID) -> StaffAttendance | None:
        return self.attendance.get(attendance_id)

    async def list_attendance(
        self,
        hospital_id: uuid.UUID,
        *,
        staff_id: uuid.UUID | None = None,
        shift_date: date | None = None,
    ) -> list[StaffAttendance]:
        items = [a for a in self.attendance.values() if a.hospital_id == hospital_id]
        if staff_id is not None:
            items = [a for a in items if a.staff_id == staff_id]
        if shift_date is not None:
            items = [a for a in items if a.shift_date == shift_date]
        return items

    async def list_schedules_for_hospital(
        self, hospital_id: uuid.UUID
    ) -> list[DoctorSchedule]:
        return [s for s in self.schedules.values() if s.hospital_id == hospital_id]

    async def list_appointments_for_hospital(
        self, hospital_id: uuid.UUID
    ) -> list[Appointment]:
        return [a for a in self.appointments.values() if a.hospital_id == hospital_id]


class SqlAlchemyStaffStore:
    """Async SQLAlchemy-backed store for staff, departments, schedules, and attendance."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_department(self, department: Department) -> Department:
        self._session.add(department)
        await self._session.commit()
        await self._session.refresh(department)
        return department

    async def list_departments(self, hospital_id: uuid.UUID) -> list[Department]:
        stmt = (
            select(Department)
            .where(Department.hospital_id == hospital_id)
            .order_by(Department.name.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_department(self, department_id: uuid.UUID) -> Department | None:
        stmt = select(Department).where(Department.id == department_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_department_by_code(
        self, hospital_id: uuid.UUID, code: str
    ) -> Department | None:
        stmt = select(Department).where(
            Department.hospital_id == hospital_id,
            Department.code == code.strip().upper(),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def create_staff(self, profile: StaffProfile) -> StaffProfile:
        self._session.add(profile)
        await self._session.commit()
        await self._session.refresh(profile)
        return profile

    async def update_staff(self, profile: StaffProfile) -> StaffProfile:
        await self._session.commit()
        await self._session.refresh(profile)
        return profile

    async def get_staff(self, staff_id: uuid.UUID) -> StaffProfile | None:
        stmt = select(StaffProfile).where(StaffProfile.id == staff_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_staff_by_user_id(
        self, hospital_id: uuid.UUID, user_id: uuid.UUID
    ) -> StaffProfile | None:
        stmt = select(StaffProfile).where(
            StaffProfile.hospital_id == hospital_id,
            StaffProfile.user_id == user_id,
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_staff(
        self,
        hospital_id: uuid.UUID,
        *,
        role: str | None = None,
        department_id: uuid.UUID | None = None,
        specialization: str | None = None,
    ) -> list[StaffProfile]:
        stmt = select(StaffProfile).where(StaffProfile.hospital_id == hospital_id)
        if role is not None:
            stmt = stmt.where(StaffProfile.role == role)
        if department_id is not None:
            stmt = stmt.where(StaffProfile.department_id == department_id)
        if specialization is not None:
            stmt = stmt.where(StaffProfile.specialization.ilike(f"%{specialization.strip()}%"))
        stmt = stmt.order_by(StaffProfile.full_name.asc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def create_attendance(self, record: StaffAttendance) -> StaffAttendance:
        self._session.add(record)
        await self._session.commit()
        await self._session.refresh(record)
        return record

    async def update_attendance(self, record: StaffAttendance) -> StaffAttendance:
        await self._session.commit()
        await self._session.refresh(record)
        return record

    async def get_attendance(self, attendance_id: uuid.UUID) -> StaffAttendance | None:
        stmt = select(StaffAttendance).where(StaffAttendance.id == attendance_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_attendance(
        self,
        hospital_id: uuid.UUID,
        *,
        staff_id: uuid.UUID | None = None,
        shift_date: date | None = None,
    ) -> list[StaffAttendance]:
        stmt = select(StaffAttendance).where(StaffAttendance.hospital_id == hospital_id)
        if staff_id is not None:
            stmt = stmt.where(StaffAttendance.staff_id == staff_id)
        if shift_date is not None:
            stmt = stmt.where(StaffAttendance.shift_date == shift_date)
        stmt = stmt.order_by(StaffAttendance.shift_date.desc(), StaffAttendance.shift_start.asc())
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_schedules_for_hospital(
        self, hospital_id: uuid.UUID
    ) -> list[DoctorSchedule]:
        stmt = select(DoctorSchedule).where(DoctorSchedule.hospital_id == hospital_id)
        return list((await self._session.execute(stmt)).scalars().all())

    async def list_appointments_for_hospital(
        self, hospital_id: uuid.UUID
    ) -> list[Appointment]:
        stmt = select(Appointment).where(Appointment.hospital_id == hospital_id)
        return list((await self._session.execute(stmt)).scalars().all())


_shared_in_memory_staff_store = InMemoryStaffStore()


def get_in_memory_staff_store() -> InMemoryStaffStore:
    """Return the shared in-memory staff store for tests."""
    return _shared_in_memory_staff_store


class StaffService:
    """Business logic for departments, doctors, staff, attendance, and workload."""

    def __init__(self, store: StaffStore) -> None:
        self._store = store

    async def _resolve_department_name_map(
        self, hospital_id: uuid.UUID
    ) -> dict[uuid.UUID, str]:
        depts = await self._store.list_departments(hospital_id)
        return {d.id: d.name for d in depts}

    async def _validate_department_in_tenant(
        self, department_id: uuid.UUID | None, hospital_id: uuid.UUID
    ) -> Department | None:
        if department_id is None:
            return None
        dept = await self._store.get_department(department_id)
        if dept is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Department not found",
            )
        assert_resource_tenant(str(dept.hospital_id), str(hospital_id), allow_super_admin=False)
        return dept

    def _to_doctor_response(
        self, profile: StaffProfile, dept_map: dict[uuid.UUID, str]
    ) -> DoctorResponse:
        return DoctorResponse(
            id=profile.id,
            hospital_id=profile.hospital_id,
            user_id=profile.user_id,
            department_id=profile.department_id,
            department_name=dept_map.get(profile.department_id) if profile.department_id else None,
            full_name=profile.full_name,
            email=profile.email,
            role=profile.role,
            specialization=profile.specialization,
            license_number=profile.license_number,
            qualification=profile.qualification,
            phone=profile.phone,
            consultation_fee=profile.consultation_fee,
            is_available=profile.is_available,
            status=profile.status,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )

    def _to_staff_response(
        self, profile: StaffProfile, dept_map: dict[uuid.UUID, str]
    ) -> StaffResponse:
        return StaffResponse(
            id=profile.id,
            hospital_id=profile.hospital_id,
            user_id=profile.user_id,
            department_id=profile.department_id,
            department_name=dept_map.get(profile.department_id) if profile.department_id else None,
            full_name=profile.full_name,
            email=profile.email,
            role=profile.role,
            specialization=profile.specialization,
            license_number=profile.license_number,
            qualification=profile.qualification,
            phone=profile.phone,
            is_available=profile.is_available,
            status=profile.status,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )

    async def create_department(
        self, actor: AuthenticatedUser, payload: DepartmentCreate
    ) -> DepartmentResponse:
        hospital_id = _require_hospital_uuid(actor)
        code = payload.code.strip().upper()
        existing = await self._store.get_department_by_code(hospital_id, code)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Department with this code already exists in hospital",
            )
        department = Department(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            name=payload.name.strip(),
            code=code,
            description=payload.description.strip() if payload.description else None,
            head_doctor_id=payload.head_doctor_id,
            is_active=True,
        )
        created = await self._store.create_department(department)
        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="department",
            resource_id=str(created.id),
            outcome="success",
            details={"code": created.code, "name": created.name},
        )
        return DepartmentResponse.model_validate(created)

    async def list_departments(self, actor: AuthenticatedUser) -> list[DepartmentResponse]:
        hospital_id = _require_hospital_uuid(actor)
        departments = await self._store.list_departments(hospital_id)
        return [DepartmentResponse.model_validate(d) for d in departments]

    async def create_doctor(
        self, actor: AuthenticatedUser, payload: DoctorCreate
    ) -> DoctorResponse:
        hospital_id = _require_hospital_uuid(actor)
        await self._validate_department_in_tenant(payload.department_id, hospital_id)
        profile = StaffProfile(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            user_id=payload.user_id,
            department_id=payload.department_id,
            full_name=payload.full_name.strip(),
            email=payload.email.strip().lower(),
            role=Role.DOCTOR.value,
            specialization=payload.specialization.strip(),
            license_number=payload.license_number.strip() if payload.license_number else None,
            qualification=payload.qualification.strip() if payload.qualification else None,
            phone=payload.phone.strip() if payload.phone else None,
            consultation_fee=payload.consultation_fee,
            is_available=payload.is_available,
            status=StaffStatus.ACTIVE.value,
        )
        created = await self._store.create_staff(profile)
        dept_map = await self._resolve_department_name_map(hospital_id)
        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="doctor_profile",
            resource_id=str(created.id),
            outcome="success",
            details={"specialization": created.specialization},
        )
        return self._to_doctor_response(created, dept_map)

    async def list_doctors(
        self,
        actor: AuthenticatedUser,
        *,
        department_id: uuid.UUID | None = None,
        specialization: str | None = None,
    ) -> list[DoctorResponse]:
        hospital_id = _require_hospital_uuid(actor)
        doctors = await self._store.list_staff(
            hospital_id,
            role=Role.DOCTOR.value,
            department_id=department_id,
            specialization=specialization,
        )
        dept_map = await self._resolve_department_name_map(hospital_id)
        return [self._to_doctor_response(d, dept_map) for d in doctors]

    async def update_doctor(
        self,
        actor: AuthenticatedUser,
        doctor_id: uuid.UUID,
        payload: DoctorUpdate,
    ) -> DoctorResponse:
        hospital_id = _require_hospital_uuid(actor)
        profile = await self._store.get_staff(doctor_id)
        if profile is None or profile.role != Role.DOCTOR.value:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Doctor not found")
        assert_resource_tenant(str(profile.hospital_id), str(hospital_id), allow_super_admin=False)

        if payload.department_id is not None:
            await self._validate_department_in_tenant(payload.department_id, hospital_id)
            profile.department_id = payload.department_id
        if payload.full_name is not None:
            profile.full_name = payload.full_name.strip()
        if payload.specialization is not None:
            profile.specialization = payload.specialization.strip()
        if payload.license_number is not None:
            profile.license_number = payload.license_number.strip()
        if payload.qualification is not None:
            profile.qualification = payload.qualification.strip()
        if payload.phone is not None:
            profile.phone = payload.phone.strip()
        if payload.consultation_fee is not None:
            profile.consultation_fee = payload.consultation_fee
        if payload.is_available is not None:
            profile.is_available = payload.is_available
        if payload.status is not None:
            profile.status = payload.status.value

        updated = await self._store.update_staff(profile)
        dept_map = await self._resolve_department_name_map(hospital_id)
        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="doctor_profile",
            resource_id=str(updated.id),
            outcome="success",
            details={"specialization": updated.specialization, "status": updated.status},
        )
        return self._to_doctor_response(updated, dept_map)

    async def create_staff(
        self, actor: AuthenticatedUser, payload: StaffCreate
    ) -> StaffResponse:
        hospital_id = _require_hospital_uuid(actor)
        await self._validate_department_in_tenant(payload.department_id, hospital_id)
        profile = StaffProfile(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            user_id=payload.user_id,
            department_id=payload.department_id,
            full_name=payload.full_name.strip(),
            email=payload.email.strip().lower(),
            role=payload.role.strip().lower(),
            specialization=payload.specialization.strip() if payload.specialization else None,
            license_number=payload.license_number.strip() if payload.license_number else None,
            qualification=payload.qualification.strip() if payload.qualification else None,
            phone=payload.phone.strip() if payload.phone else None,
            is_available=payload.is_available,
            status=StaffStatus.ACTIVE.value,
        )
        created = await self._store.create_staff(profile)
        dept_map = await self._resolve_department_name_map(hospital_id)
        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="staff_profile",
            resource_id=str(created.id),
            outcome="success",
            details={"role": created.role, "department_id": str(created.department_id)},
        )
        return self._to_staff_response(created, dept_map)

    async def list_staff(
        self,
        actor: AuthenticatedUser,
        *,
        role: str | None = None,
        department_id: uuid.UUID | None = None,
    ) -> list[StaffResponse]:
        hospital_id = _require_hospital_uuid(actor)
        members = await self._store.list_staff(
            hospital_id,
            role=role,
            department_id=department_id,
        )
        dept_map = await self._resolve_department_name_map(hospital_id)
        return [self._to_staff_response(m, dept_map) for m in members]

    async def update_staff_assignment(
        self,
        actor: AuthenticatedUser,
        staff_id: uuid.UUID,
        payload: StaffAssignmentUpdate,
    ) -> StaffResponse:
        hospital_id = _require_hospital_uuid(actor)
        profile = await self._store.get_staff(staff_id)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Staff profile not found",
            )
        assert_resource_tenant(str(profile.hospital_id), str(hospital_id), allow_super_admin=False)

        if payload.department_id is not None:
            await self._validate_department_in_tenant(payload.department_id, hospital_id)
            profile.department_id = payload.department_id
        if payload.role is not None:
            profile.role = payload.role.strip().lower()
        if payload.specialization is not None:
            profile.specialization = payload.specialization.strip()
        if payload.status is not None:
            profile.status = payload.status.value
        if payload.is_available is not None:
            profile.is_available = payload.is_available

        updated = await self._store.update_staff(profile)
        dept_map = await self._resolve_department_name_map(hospital_id)
        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="staff_profile",
            resource_id=str(updated.id),
            outcome="success",
            details={"department_id": str(updated.department_id), "status": updated.status},
        )
        return self._to_staff_response(updated, dept_map)

    async def record_attendance(
        self, actor: AuthenticatedUser, payload: StaffAttendanceCreate
    ) -> StaffAttendanceResponse:
        hospital_id = _require_hospital_uuid(actor)
        profile = await self._store.get_staff(payload.staff_id)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Staff profile not found",
            )
        assert_resource_tenant(str(profile.hospital_id), str(hospital_id), allow_super_admin=False)

        now = datetime.now(UTC)
        check_in_at = now if payload.attendance_status == AttendanceStatus.ON_DUTY else None
        record = StaffAttendance(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            staff_id=profile.id,
            shift_date=payload.shift_date,
            shift_start=payload.shift_start,
            shift_end=payload.shift_end,
            shift_window=(
                f"{payload.shift_start.strftime('%H:%M')} - "
                f"{payload.shift_end.strftime('%H:%M')} UTC"
            ),
            attendance_status=payload.attendance_status.value,
            check_in_at=check_in_at,
            notes=payload.notes,
        )
        created = await self._store.create_attendance(record)
        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="staff_attendance",
            resource_id=str(created.id),
            outcome="success",
            details={"staff_id": str(profile.id), "status": created.attendance_status},
        )
        return StaffAttendanceResponse(
            id=created.id,
            hospital_id=created.hospital_id,
            staff_id=created.staff_id,
            staff_name=profile.full_name,
            role=profile.role,
            shift_date=created.shift_date,
            shift_start=created.shift_start,
            shift_end=created.shift_end,
            shift_window=created.shift_window or _format_shift_window(created),
            attendance_status=created.attendance_status,
            check_in_at=created.check_in_at,
            check_out_at=created.check_out_at,
            notes=created.notes,
            created_at=created.created_at,
        )

    async def update_attendance(
        self,
        actor: AuthenticatedUser,
        attendance_id: uuid.UUID,
        payload: StaffAttendanceUpdate,
    ) -> StaffAttendanceResponse:
        hospital_id = _require_hospital_uuid(actor)
        record = await self._store.get_attendance(attendance_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attendance record not found",
            )
        assert_resource_tenant(str(record.hospital_id), str(hospital_id), allow_super_admin=False)

        record.attendance_status = payload.attendance_status.value
        if payload.check_in_at is not None:
            record.check_in_at = payload.check_in_at
        elif payload.attendance_status == AttendanceStatus.ON_DUTY and record.check_in_at is None:
            record.check_in_at = datetime.now(UTC)
        if payload.check_out_at is not None:
            record.check_out_at = payload.check_out_at
        elif (
            payload.attendance_status == AttendanceStatus.CHECKED_OUT
            and record.check_out_at is None
        ):
            record.check_out_at = datetime.now(UTC)
        if payload.notes is not None:
            record.notes = payload.notes

        updated = await self._store.update_attendance(record)
        profile = await self._store.get_staff(updated.staff_id)
        return StaffAttendanceResponse(
            id=updated.id,
            hospital_id=updated.hospital_id,
            staff_id=updated.staff_id,
            staff_name=profile.full_name if profile else None,
            role=profile.role if profile else None,
            shift_date=updated.shift_date,
            shift_start=updated.shift_start,
            shift_end=updated.shift_end,
            shift_window=updated.shift_window,
            attendance_status=updated.attendance_status,
            check_in_at=updated.check_in_at,
            check_out_at=updated.check_out_at,
            notes=updated.notes,
            created_at=updated.created_at,
        )

    async def list_attendance(
        self,
        actor: AuthenticatedUser,
        *,
        staff_id: uuid.UUID | None = None,
        shift_date: date | None = None,
    ) -> list[StaffAttendanceResponse]:
        hospital_id = _require_hospital_uuid(actor)
        records = await self._store.list_attendance(
            hospital_id,
            staff_id=staff_id,
            shift_date=shift_date,
        )
        staff_list = await self._store.list_staff(hospital_id)
        staff_map = {s.id: s for s in staff_list}
        return [
            StaffAttendanceResponse(
                id=r.id,
                hospital_id=r.hospital_id,
                staff_id=r.staff_id,
                staff_name=staff_map[r.staff_id].full_name if r.staff_id in staff_map else None,
                role=staff_map[r.staff_id].role if r.staff_id in staff_map else None,
                shift_date=r.shift_date,
                shift_start=r.shift_start,
                shift_end=r.shift_end,
                shift_window=r.shift_window,
                attendance_status=r.attendance_status,
                check_in_at=r.check_in_at,
                check_out_at=r.check_out_at,
                notes=r.notes,
                created_at=r.created_at,
            )
            for r in records
        ]

    async def get_workload_statistics(
        self, actor: AuthenticatedUser
    ) -> HospitalWorkloadResponse:
        hospital_id = _require_hospital_uuid(actor)
        departments = await self._store.list_departments(hospital_id)
        staff_members = await self._store.list_staff(hospital_id)
        schedules = await self._store.list_schedules_for_hospital(hospital_id)
        attendance_records = await self._store.list_attendance(hospital_id)
        appointments = await self._store.list_appointments_for_hospital(hospital_id)

        dept_map = {d.id: d for d in departments}
        doctors = [s for s in staff_members if s.role == Role.DOCTOR.value]

        doctor_stats: list[DoctorWorkloadStats] = []
        for doc in doctors:
            doc_appts = [a for a in appointments if a.doctor_id == doc.id]
            total_appts = len(doc_appts)
            scheduled_appts = sum(
                1
                for a in doc_appts
                if a.status
                in {
                    AppointmentStatus.SCHEDULED.value,
                    AppointmentStatus.CHECKED_IN.value,
                    AppointmentStatus.IN_PROGRESS.value,
                }
            )
            completed_appts = sum(
                1 for a in doc_appts if a.status == AppointmentStatus.COMPLETED.value
            )
            cancelled_appts = sum(
                1
                for a in doc_appts
                if a.status
                in {AppointmentStatus.CANCELLED.value, AppointmentStatus.NO_SHOW.value}
            )

            doc_schedules = [
                s for s in schedules if s.doctor_id == doc.id and s.is_available
            ]
            scheduled_minutes = sum(
                (s.end_time.hour * 60 + s.end_time.minute)
                - (s.start_time.hour * 60 + s.start_time.minute)
                for s in doc_schedules
            )
            scheduled_hours = round(scheduled_minutes / 60.0, 2)
            # Capacity estimate: 2 consultations per scheduled hour, minimum baseline 8 slots/day
            slot_capacity = max(1, int(scheduled_hours * 2)) if scheduled_hours > 0 else 8
            active_appts = scheduled_appts + completed_appts
            utilization_pct = min(100, round(100 * active_appts / slot_capacity))

            dept_name = (
                dept_map[doc.department_id].name
                if doc.department_id and doc.department_id in dept_map
                else None
            )
            doctor_stats.append(
                DoctorWorkloadStats(
                    doctor_id=doc.id,
                    user_id=doc.user_id,
                    doctor_name=doc.full_name,
                    specialization=doc.specialization,
                    department_name=dept_name,
                    total_appointments=total_appts,
                    scheduled_appointments=scheduled_appts,
                    completed_appointments=completed_appts,
                    cancelled_appointments=cancelled_appts,
                    scheduled_hours=scheduled_hours,
                    utilization_pct=utilization_pct,
                    is_available=doc.is_available,
                )
            )

        on_duty_staff_ids = {
            a.staff_id
            for a in attendance_records
            if a.attendance_status == AttendanceStatus.ON_DUTY.value
        }

        dept_stats: list[DepartmentWorkloadStats] = []
        for dept in departments:
            dept_staff = [s for s in staff_members if s.department_id == dept.id]
            dept_doctors = [s for s in dept_staff if s.role == Role.DOCTOR.value]
            dept_doc_ids = {d.id for d in dept_doctors}
            dept_appts = sum(1 for a in appointments if a.doctor_id in dept_doc_ids)
            on_duty = sum(
                1
                for s in dept_staff
                if s.id in on_duty_staff_ids or s.status == StaffStatus.ACTIVE.value
            )
            utilization = (
                min(100, round(100 * on_duty / max(1, len(dept_staff))))
                if dept_staff
                else 0
            )
            dept_stats.append(
                DepartmentWorkloadStats(
                    department_id=dept.id,
                    department_name=dept.name,
                    staff_count=len(dept_staff),
                    doctor_count=len(dept_doctors),
                    on_duty_count=on_duty,
                    total_appointments=dept_appts,
                    utilization_pct=utilization,
                )
            )

        get_audit_service().record(
            hospital_id=str(hospital_id),
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_READ,
            resource_type="staff_workload",
            outcome="success",
            details={
                "total_doctors": len(doctors),
                "total_appointments": len(appointments),
            },
        )

        return HospitalWorkloadResponse(
            hospital_id=hospital_id,
            total_doctors=len(doctors),
            total_staff=len(staff_members),
            total_appointments=len(appointments),
            doctors=doctor_stats,
            departments=dept_stats,
        )


async def ensure_staff_seed_data(session: AsyncSession) -> None:
    """Seed default departments and staff profiles for the demo hospital idempotently."""
    from app.modules.auth.models import Hospital, User

    demo_hospital = (
        await session.execute(select(Hospital).where(Hospital.slug == "medicore-demo"))
    ).scalar_one_or_none()
    if demo_hospital is None:
        return

    existing_depts = (
        await session.execute(
            select(Department).where(Department.hospital_id == demo_hospital.id)
        )
    ).scalars().all()
    dept_by_code = {d.code: d for d in existing_depts}

    default_depts = [
        ("GENMED", "General Medicine", "Primary outpatient and inpatient medical care"),
        ("NURSING", "Inpatient Nursing", "Ward nursing and bedside clinical support"),
        ("INTAKE", "Patient Intake", "Front-desk registration and appointment scheduling"),
        ("ADMIN", "Administration & Compliance", "Hospital operations and governance"),
    ]
    for code, name, desc in default_depts:
        if code not in dept_by_code:
            dept = Department(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                name=name,
                code=code,
                description=desc,
                is_active=True,
            )
            session.add(dept)
            dept_by_code[code] = dept
    await session.flush()

    existing_staff = (
        await session.execute(
            select(StaffProfile).where(StaffProfile.hospital_id == demo_hospital.id)
        )
    ).scalars().all()
    existing_emails = {s.email.lower() for s in existing_staff}

    users = (
        await session.execute(select(User).where(User.hospital_id == demo_hospital.id))
    ).scalars().all()
    role_dept_map = {
        Role.DOCTOR.value: dept_by_code["GENMED"].id,
        Role.NURSE.value: dept_by_code["NURSING"].id,
        Role.RECEPTIONIST.value: dept_by_code["INTAKE"].id,
        Role.HOSPITAL_ADMIN.value: dept_by_code["ADMIN"].id,
    }
    for u in users:
        if u.role == Role.PATIENT.value or u.email.lower() in existing_emails:
            continue
        session.add(
            StaffProfile(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                user_id=u.id,
                department_id=role_dept_map.get(u.role),
                full_name=u.full_name,
                email=u.email,
                role=u.role,
                specialization="Internal Medicine" if u.role == Role.DOCTOR.value else None,
                is_available=True,
                status=StaffStatus.ACTIVE.value,
            )
        )
    await session.commit()

