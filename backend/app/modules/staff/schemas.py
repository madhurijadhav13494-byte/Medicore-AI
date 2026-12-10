"""Pydantic schemas for departments, doctors, staff, attendance, schedules, and workload stats."""

import uuid
from datetime import date, datetime, time

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.staff.models import AttendanceStatus, StaffStatus


class DepartmentCreate(BaseModel):
    """Payload to create a clinical or administrative department."""

    name: str = Field(min_length=2, max_length=150)
    code: str = Field(min_length=2, max_length=50)
    description: str | None = Field(default=None, max_length=1000)
    head_doctor_id: uuid.UUID | None = None


class DepartmentResponse(BaseModel):
    """Tenant-scoped department record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID
    name: str
    code: str
    description: str | None
    head_doctor_id: uuid.UUID | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DoctorCreate(BaseModel):
    """Payload to register a doctor profile within the hospital tenant."""

    user_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    full_name: str = Field(min_length=2, max_length=255)
    email: str = Field(min_length=3, max_length=255)
    specialization: str = Field(min_length=2, max_length=150)
    license_number: str | None = Field(default=None, max_length=100)
    qualification: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    consultation_fee: int | None = Field(default=None, ge=0)
    is_available: bool = True


class DoctorUpdate(BaseModel):
    """Payload to update a doctor profile, specialization, or department assignment."""

    department_id: uuid.UUID | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=255)
    specialization: str | None = Field(default=None, min_length=2, max_length=150)
    license_number: str | None = Field(default=None, max_length=100)
    qualification: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    consultation_fee: int | None = Field(default=None, ge=0)
    is_available: bool | None = None
    status: StaffStatus | None = None


class DoctorResponse(BaseModel):
    """Tenant-scoped doctor profile."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID
    user_id: uuid.UUID | None
    department_id: uuid.UUID | None
    department_name: str | None = None
    full_name: str
    email: str
    role: str
    specialization: str | None
    license_number: str | None
    qualification: str | None
    phone: str | None
    consultation_fee: int | None
    is_available: bool
    status: str
    created_at: datetime
    updated_at: datetime


class StaffCreate(BaseModel):
    """Payload to create a hospital staff record."""

    user_id: uuid.UUID | None = None
    department_id: uuid.UUID | None = None
    full_name: str = Field(min_length=2, max_length=255)
    email: str = Field(min_length=3, max_length=255)
    role: str = Field(min_length=2, max_length=32)
    specialization: str | None = Field(default=None, max_length=150)
    license_number: str | None = Field(default=None, max_length=100)
    qualification: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    is_available: bool = True


class StaffAssignmentUpdate(BaseModel):
    """Payload to update staff department assignment, role, or operational status."""

    department_id: uuid.UUID | None = None
    role: str | None = Field(default=None, min_length=2, max_length=32)
    specialization: str | None = Field(default=None, max_length=150)
    status: StaffStatus | None = None
    is_available: bool | None = None


class StaffResponse(BaseModel):
    """Tenant-scoped staff profile."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID
    user_id: uuid.UUID | None
    department_id: uuid.UUID | None
    department_name: str | None = None
    full_name: str
    email: str
    role: str
    specialization: str | None
    license_number: str | None
    qualification: str | None
    phone: str | None
    is_available: bool
    status: str
    created_at: datetime
    updated_at: datetime


class StaffAttendanceCreate(BaseModel):
    """Payload to record a staff shift assignment or attendance entry."""

    staff_id: uuid.UUID
    shift_date: date
    shift_start: time
    shift_end: time
    attendance_status: AttendanceStatus = AttendanceStatus.SCHEDULED
    notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_shift_times(self) -> "StaffAttendanceCreate":
        if self.shift_end <= self.shift_start:
            raise ValueError("shift_end must be after shift_start")
        return self


class StaffAttendanceUpdate(BaseModel):
    """Payload to update staff shift attendance (check-in, check-out, or leave)."""

    attendance_status: AttendanceStatus
    check_in_at: datetime | None = None
    check_out_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=500)


class StaffAttendanceResponse(BaseModel):
    """Recorded staff shift and attendance status."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID
    staff_id: uuid.UUID
    staff_name: str | None = None
    role: str | None = None
    shift_date: date
    shift_start: time
    shift_end: time
    shift_window: str
    attendance_status: str
    check_in_at: datetime | None
    check_out_at: datetime | None
    notes: str | None
    created_at: datetime


class DoctorScheduleCreate(BaseModel):
    """Doctor availability or unavailability window."""

    day_of_week: int | None = Field(default=None, ge=0, le=6)
    schedule_date: date | None = None
    start_time: time
    end_time: time
    slot_duration_minutes: int = Field(default=30, ge=5, le=240)
    is_available: bool = True
    is_recurring: bool = True
    override_reason: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_window(self) -> "DoctorScheduleCreate":
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        if self.is_recurring and self.day_of_week is None and self.schedule_date is None:
            raise ValueError("day_of_week is required for recurring schedules")
        if not self.is_recurring and self.schedule_date is None:
            raise ValueError("schedule_date is required for non-recurring schedules")
        return self


class DoctorScheduleResponse(BaseModel):
    """Persisted doctor availability/unavailability window."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: uuid.UUID
    doctor_id: uuid.UUID
    day_of_week: int | None
    schedule_date: date | None
    start_time: time
    end_time: time
    slot_duration_minutes: int
    is_available: bool
    is_recurring: bool
    override_reason: str | None
    created_at: datetime


class DoctorWorkloadStats(BaseModel):
    """Per-doctor appointment and capacity workload metrics."""

    doctor_id: uuid.UUID
    user_id: uuid.UUID | None = None
    doctor_name: str
    specialization: str | None = None
    department_name: str | None = None
    total_appointments: int
    scheduled_appointments: int
    completed_appointments: int
    cancelled_appointments: int
    scheduled_hours: float
    utilization_pct: int
    is_available: bool


class DepartmentWorkloadStats(BaseModel):
    """Per-department staffing and appointment capacity metrics."""

    department_id: uuid.UUID | None = None
    department_name: str
    staff_count: int
    doctor_count: int
    on_duty_count: int
    total_appointments: int
    utilization_pct: int


class HospitalWorkloadResponse(BaseModel):
    """Hospital-scoped doctor and department workload statistics."""

    hospital_id: uuid.UUID
    total_doctors: int
    total_staff: int
    total_appointments: int
    doctors: list[DoctorWorkloadStats]
    departments: list[DepartmentWorkloadStats]
