"""REST endpoints for doctor availability calendars, slots, and appointment booking."""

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
from app.modules.appointments.service import AppointmentService, SqlAlchemyAppointmentStore
from app.modules.staff.schemas import DoctorScheduleResponse

router = APIRouter(tags=["Appointments & Availability"])
_AVAILABILITY_ACTOR = require_roles(Role.HOSPITAL_ADMIN, Role.DOCTOR)


def get_appointment_service(
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> AppointmentService:
    """Provide an AppointmentService bound to the active database session."""
    return AppointmentService(SqlAlchemyAppointmentStore(db))


@router.post(
    "/doctors/{doctor_id}/availability",
    response_model=DoctorAvailabilityResponse,
    summary="Save doctor availability windows and shift attendance",
)
@router.put(
    "/doctors/{doctor_id}/availability",
    response_model=DoctorAvailabilityResponse,
    summary="Save or replace doctor availability windows and shift attendance",
)
async def set_doctor_availability(
    doctor_id: uuid.UUID,
    payload: DoctorAvailabilityUpdateRequest,
    actor: AuthenticatedUser = Depends(_AVAILABILITY_ACTOR),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> DoctorAvailabilityResponse:
    return await service.save_doctor_availability(actor, doctor_id, payload)


@router.get(
    "/doctors/{doctor_id}/availability",
    response_model=list[DoctorScheduleResponse],
    summary="Get saved availability and unavailability windows for a doctor",
)
async def get_doctor_availability(
    doctor_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> list[DoctorScheduleResponse]:
    return await service.get_doctor_availability(actor, doctor_id)


@router.get(
    "/doctors/{doctor_id}/slots",
    response_model=list[AvailableSlotResponse],
    summary="Query active bookable consultation slots for a doctor on a date",
)
async def get_doctor_slots(
    doctor_id: uuid.UUID,
    target_date: date = Query(...),  # noqa: B008
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> list[AvailableSlotResponse]:
    return await service.get_available_slots(actor, doctor_id, target_date)


@router.post(
    "/appointments",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Book an appointment with conflict prevention and emergency override support",
)
async def create_appointment(
    payload: AppointmentCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.APPOINTMENTS_WRITE)),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> AppointmentResponse:
    return await service.book_appointment(actor, payload)


@router.get(
    "/appointments",
    response_model=list[AppointmentResponse],
    summary="List appointments scoped to the authenticated hospital tenant",
)
async def list_appointments(
    doctor_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    patient_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(require_permissions(Permission.APPOINTMENTS_READ)),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> list[AppointmentResponse]:
    return await service.list_appointments(
        actor,
        doctor_id=doctor_id,
        patient_id=patient_id,
    )


@router.patch(
    "/appointments/{appointment_id}/status",
    response_model=AppointmentResponse,
    summary="Update appointment status",
)
async def update_appointment_status(
    appointment_id: uuid.UUID,
    payload: AppointmentStatusUpdateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.APPOINTMENTS_WRITE)),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> AppointmentResponse:
    return await service.update_appointment_status(actor, appointment_id, payload)


@router.post(
    "/appointments/reminders/dispatch",
    response_model=ReminderDispatchResponse,
    summary="Queue automated reminders for confirmed appointments within lead time",
)
async def dispatch_appointment_reminders(
    payload: ReminderDispatchRequest | None = None,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.APPOINTMENTS_WRITE)),  # noqa: B008
    service: AppointmentService = Depends(get_appointment_service),  # noqa: B008
) -> ReminderDispatchResponse:
    return await service.dispatch_due_reminders(actor, payload or ReminderDispatchRequest())
