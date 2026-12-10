"""SQLAlchemy ORM models for versioned EMR records and prescriptions."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

_JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class MedicalRecord(Base):
    """Tenant-isolated clinical EMR encounter header (MEDICAL_RECORDS)."""

    __tablename__ = "medical_records"
    __table_args__ = (
        Index("ix_medical_records_hospital_patient", "hospital_id", "patient_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hospital_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    encounter_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="consultation",
        server_default=text("'consultation'"),
    )
    current_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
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

    versions: Mapped[list["MedicalRecordVersion"]] = relationship(
        back_populates="record",
        cascade="all, delete-orphan",
        order_by="MedicalRecordVersion.version",
    )


class MedicalRecordVersion(Base):
    """Immutable snapshot of a clinical EMR record version (MEDICAL_RECORD_VERSIONS)."""

    __tablename__ = "medical_record_versions"
    __table_args__ = (
        UniqueConstraint("record_id", "version", name="uq_medical_record_versions_record_ver"),
        Index("ix_medical_record_versions_patient_created", "patient_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    record_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("medical_records.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    hospital_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    author_user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    author_role: Mapped[str] = mapped_column(String(32), nullable=False)
    encounter_type: Mapped[str] = mapped_column(String(64), nullable=False)
    chief_complaint: Mapped[str] = mapped_column(String(500), nullable=False)
    clinical_notes: Mapped[str] = mapped_column(Text, nullable=False)
    vitals: Mapped[dict[str, Any]] = mapped_column(
        _JSON_VARIANT,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    diagnosis_codes: Mapped[list[str]] = mapped_column(
        _JSON_VARIANT,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    treatment_plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    record: Mapped[MedicalRecord] = relationship(back_populates="versions")


class Prescription(Base):
    """Medication prescription linked to a patient and optional EMR record (PRESCRIPTIONS)."""

    __tablename__ = "prescriptions"
    __table_args__ = (
        Index("ix_prescriptions_hospital_patient", "hospital_id", "patient_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hospital_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("medical_records.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    prescribed_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    medication_name: Mapped[str] = mapped_column(String(255), nullable=False)
    dosage: Mapped[str] = mapped_column(String(128), nullable=False)
    frequency: Mapped[str] = mapped_column(String(128), nullable=False)
    duration_days: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=7,
        server_default=text("7"),
    )
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
