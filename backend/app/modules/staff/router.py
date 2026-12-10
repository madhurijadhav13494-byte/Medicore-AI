"""REST endpoints for departments, doctor profiles, staff assignments, attendance, and workload."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    AuthenticatedUser,
    Permission,
    Role,
    get_current_user,
    require_permissions,
    require_roles,
)
from app.db.session import get_db
from app.modules.staff.schemas import (
    DepartmentCreate,
    DepartmentResponse,
    DoctorCreate,
    DoctorResponse,
    DoctorUpdate,
    HospitalWorkloadResponse,
    StaffAssignmentUpdate,
    StaffAttendanceCreate,
    StaffAttendanceResponse,
    StaffAttendanceUpdate,
    StaffCreate,
    StaffResponse,
)
from app.modules.staff.service import SqlAlchemyStaffStore, StaffService

router = APIRouter(tags=["Staff & Departments"])
_ATTENDANCE_ACTOR = require_roles(
    Role.HOSPITAL_ADMIN,
    Role.DOCTOR,
    Role.NURSE,
    Role.RECEPTIONIST,
    Role.PHARMACIST,
    Role.LAB_TECHNICIAN,
)


def get_staff_service(db: AsyncSession = Depends(get_db)) -> StaffService:  # noqa: B008
    """Provide a StaffService bound to the active database session."""
    return StaffService(SqlAlchemyStaffStore(db))


@router.post(
    "/departments",
    response_model=DepartmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a clinical or administrative department",
)
async def create_department(
    payload: DepartmentCreate,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> DepartmentResponse:
    return await service.create_department(actor, payload)


@router.get(
    "/departments",
    response_model=list[DepartmentResponse],
    summary="List departments scoped to the authenticated hospital tenant",
)
async def list_departments(
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> list[DepartmentResponse]:
    return await service.list_departments(actor)


@router.post(
    "/doctors",
    response_model=DoctorResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a doctor profile and specialization record",
)
async def create_doctor(
    payload: DoctorCreate,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> DoctorResponse:
    return await service.create_doctor(actor, payload)


@router.get(
    "/doctors",
    response_model=list[DoctorResponse],
    summary="List doctors scoped to the authenticated hospital tenant",
)
async def list_doctors(
    department_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    specialization: str | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> list[DoctorResponse]:
    return await service.list_doctors(
        actor,
        department_id=department_id,
        specialization=specialization,
    )


@router.patch(
    "/doctors/{doctor_id}",
    response_model=DoctorResponse,
    summary="Update doctor specialization, availability, or department assignment",
)
async def update_doctor(
    doctor_id: uuid.UUID,
    payload: DoctorUpdate,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> DoctorResponse:
    return await service.update_doctor(actor, doctor_id, payload)


@router.post(
    "/staff",
    response_model=StaffResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a staff profile within the hospital tenant",
)
async def create_staff(
    payload: StaffCreate,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> StaffResponse:
    return await service.create_staff(actor, payload)


@router.get(
    "/staff",
    response_model=list[StaffResponse],
    summary="List hospital staff scoped to the authenticated hospital tenant",
)
async def list_staff(
    role: str | None = Query(default=None),  # noqa: B008
    department_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> list[StaffResponse]:
    return await service.list_staff(actor, role=role, department_id=department_id)


@router.patch(
    "/staff/{staff_id}/assignments",
    response_model=StaffResponse,
    summary="Update staff department assignment, role, or availability",
)
async def update_staff_assignment(
    staff_id: uuid.UUID,
    payload: StaffAssignmentUpdate,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> StaffResponse:
    return await service.update_staff_assignment(actor, staff_id, payload)


@router.post(
    "/staff/attendance",
    response_model=StaffAttendanceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record a staff shift and attendance status",
)
async def record_staff_attendance(
    payload: StaffAttendanceCreate,
    actor: AuthenticatedUser = Depends(_ATTENDANCE_ACTOR),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> StaffAttendanceResponse:
    return await service.record_attendance(actor, payload)


@router.get(
    "/staff/attendance",
    response_model=list[StaffAttendanceResponse],
    summary="List staff shifts and attendance records for the hospital tenant",
)
async def list_staff_attendance(
    staff_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    shift_date: date | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(_ATTENDANCE_ACTOR),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> list[StaffAttendanceResponse]:
    return await service.list_attendance(actor, staff_id=staff_id, shift_date=shift_date)


@router.patch(
    "/staff/attendance/{attendance_id}",
    response_model=StaffAttendanceResponse,
    summary="Update staff attendance check-in/check-out status",
)
async def update_staff_attendance(
    attendance_id: uuid.UUID,
    payload: StaffAttendanceUpdate,
    actor: AuthenticatedUser = Depends(_ATTENDANCE_ACTOR),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> StaffAttendanceResponse:
    return await service.update_attendance(actor, attendance_id, payload)


@router.get(
    "/staff/workload",
    response_model=HospitalWorkloadResponse,
    summary="Get per-doctor appointment counts and department workload statistics",
)
async def get_staff_workload(
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: StaffService = Depends(get_staff_service),  # noqa: B008
) -> HospitalWorkloadResponse:
    return await service.get_workload_statistics(actor)
