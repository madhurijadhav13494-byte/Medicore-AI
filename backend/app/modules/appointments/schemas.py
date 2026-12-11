"""Pydantic schemas for doctor availability, slot queries, and appointment booking."""

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.appointments.models import AppointmentStatus, AppointmentType
from app.modules.staff.schemas import DoctorScheduleResponse


class DoctorAvailabilityWindow(BaseModel):
    """Single consultation or unavailability window for a doctor."""

    day_of_week: int | None = Field(default=None, ge=0, le=6)
    schedule_date: date | None = None
    start_time: time
    end_time: time
    slot_duration_minutes: int = Field(default=30, ge=5, le=240)
    is_available: bool = True
    is_recurring: bool = True
    override_reason: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_times(self) -> "DoctorAvailabilityWindow":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        if self.is_recurring and self.day_of_week is None and self.schedule_date is None:
            raise ValueError("day_of_week is required for recurring availability")
        if not self.is_recurring and self.schedule_date is None:
            raise ValueError("schedule_date is required for date-specific availability")
        return self


class DoctorAvailabilityUpdateRequest(BaseModel):
    """Request payload to save doctor availability windows and shift attendance."""

    windows: list[DoctorAvailabilityWindow] = Field(min_length=1)
    replace_existing: bool = True
    record_shift_attendance: bool = True
    shift_date: date | None = None

    @model_validator(mode="before")
    @classmethod
    def coerce_single_window(cls, data: Any) -> Any:
        if isinstance(data, dict) and "windows" not in data and "start_time" in data:
            return {"windows": [data]}
        return data


class DoctorAvailabilityResponse(BaseModel):
    """Saved doctor availability windows and attendance sync status."""

    doctor_id: uuid.UUID
    hospital_id: uuid.UUID
    windows: list[DoctorScheduleResponse]
    attendance_recorded: bool


class AvailableSlotResponse(BaseModel):
    """Computed bookable consultation slot for a doctor on a specific date."""

    doctor_id: uuid.UUID
    slot_start: datetime
    slot_end: datetime
    duration_minutes: int
    is_available: bool = True


class AppointmentCreateRequest(BaseModel):
    """Request payload to book an appointment with conflict & emergency override rules."""

    doctor_id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str | None = Field(default=None, max_length=255)
    scheduled_start: datetime
    scheduled_end: datetime | None = None
    duration_minutes: int = Field(default=30, ge=5, le=240)
    appointment_type: AppointmentType = AppointmentType.ROUTINE
    is_emergency_override: bool = False
    reason: str | None = Field(default=None, max_length=500)
    notes: str | None = None
    is_recurring: bool = False
    recurrence_rule: str | None = Field(default=None, max_length=64)
    recurrence_count: int = Field(default=1, ge=1, le=12)
    trigger_reminder: bool = True
    reminder_lead_minutes: int = Field(default=60, ge=5, le=10080)

    @model_validator(mode="after")
    def resolve_end_time(self) -> "AppointmentCreateRequest":
        if self.scheduled_end is None:
            self.scheduled_end = self.scheduled_start + timedelta(minutes=self.duration_minutes)
        if self.scheduled_end <= self.scheduled_start:
            raise ValueError("scheduled_end must be after scheduled_start")
        if self.is_recurring:
            rule = (self.recurrence_rule or "weekly").strip().lower()
            if rule not in {"daily", "weekly", "biweekly", "monthly"}:
                raise ValueError("recurrence_rule must be one of: daily, weekly, biweekly, monthly")
            self.recurrence_rule = rule
        return self


class AppointmentStatusUpdateRequest(BaseModel):
    """Payload to transition appointment lifecycle status."""

    status: AppointmentStatus
    notes: str | None = None


class AppointmentResponse(BaseModel):
    """Tenant-scoped appointment record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID
    doctor_id: uuid.UUID
    doctor_name: str | None = None
    patient_id: uuid.UUID
    patient_name: str | None
    scheduled_start: datetime
    scheduled_end: datetime
    status: str
    appointment_type: str
    is_emergency_override: bool
    reason: str | None
    notes: str | None
    is_recurring: bool = False
    recurrence_rule: str | None = None
    recurrence_group_id: uuid.UUID | None = None
    confirmed_at: datetime | None = None
    cancelled_at: datetime | None = None
    reminder_sent: bool
    occurrences_created: int = 1
    series_appointment_ids: list[uuid.UUID] = Field(default_factory=list)
    overridden_appointment_ids: list[uuid.UUID] = Field(default_factory=list)
    emergency_override_policy: str | None = None
    reminder_queued: bool = False
    created_at: datetime
    updated_at: datetime


class ReminderDispatchRequest(BaseModel):
    """Request payload to queue and dispatch due appointment reminders."""

    lead_minutes: int = Field(default=1440, ge=5, le=10080)
    appointment_id: uuid.UUID | None = None
    channel: str = Field(default="in_app+email", max_length=64)


class ReminderDispatchResponse(BaseModel):
    """Summary of queued and dispatched appointment reminder tasks."""

    checked_count: int
    queued_count: int
    dispatched_appointment_ids: list[uuid.UUID]
    job_ids: list[str]
