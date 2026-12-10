"""SQLAlchemy ORM model for patient-doctor appointments."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AppointmentStatus(StrEnum):
    """Lifecycle states for a scheduled appointment."""

    SCHEDULED = "scheduled"
    CONFIRMED = "confirmed"
    CHECKED_IN = "checked_in"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class AppointmentType(StrEnum):
    """Appointment booking classifications."""

    ROUTINE = "routine"
    FOLLOW_UP = "follow_up"
    EMERGENCY = "emergency"


_VALID_APPOINTMENT_STATUSES = ", ".join(f"'{s.value}'" for s in AppointmentStatus)
_VALID_APPOINTMENT_TYPES = ", ".join(f"'{t.value}'" for t in AppointmentType)


class Appointment(Base):
    """Tenant-isolated appointment booking between a patient and doctor."""

    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(f"status IN ({_VALID_APPOINTMENT_STATUSES})", name="status_valid"),
        CheckConstraint(
            f"appointment_type IN ({_VALID_APPOINTMENT_TYPES})",
            name="appointment_type_valid",
        ),
        Index("ix_appointments_doctor_start", "doctor_id", "scheduled_start"),
        Index("ix_appointments_hospital_start", "hospital_id", "scheduled_start"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hospital_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    doctor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("staff_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    patient_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    scheduled_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    scheduled_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=AppointmentStatus.SCHEDULED.value,
        server_default=text(f"'{AppointmentStatus.SCHEDULED.value}'"),
    )
    appointment_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=AppointmentType.ROUTINE.value,
        server_default=text(f"'{AppointmentType.ROUTINE.value}'"),
    )
    is_emergency_override: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_recurring: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    recurrence_rule: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recurrence_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_sent: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
