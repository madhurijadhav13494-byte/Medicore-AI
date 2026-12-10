"""SQLAlchemy ORM models for tenant-isolated patient profiles and medical documents."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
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


class Patient(Base):
    """Tenant-isolated patient intake and medical profile record (PATIENTS)."""

    __tablename__ = "patients"
    __table_args__ = (
        UniqueConstraint(
            "hospital_id", "patient_number", name="uq_patients_hospital_patient_number"
        ),
        Index("ix_patients_hospital_full_name", "hospital_id", "full_name"),
        Index("ix_patients_hospital_mrn", "hospital_id", "mrn"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hospital_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    patient_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    mrn: Mapped[str] = mapped_column(String(64), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    date_of_birth: Mapped[str] = mapped_column(String(32), nullable=False)
    gender: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    blood_group: Mapped[str | None] = mapped_column(String(16), nullable=True)
    emergency_contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    emergency_contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    emergency_contact_relation: Mapped[str | None] = mapped_column(String(64), nullable=True)
    allergies: Mapped[list[str]] = mapped_column(
        _JSON_VARIANT,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    medications: Mapped[list[str]] = mapped_column(
        _JSON_VARIANT,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    existing_conditions: Mapped[list[str]] = mapped_column(
        _JSON_VARIANT,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    previous_visits: Mapped[list[dict[str, Any]]] = mapped_column(
        _JSON_VARIANT,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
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

    documents: Mapped[list["MedicalDocument"]] = relationship(
        back_populates="patient",
        cascade="all, delete-orphan",
    )


class MedicalDocument(Base):
    """Uploaded medical report or intake document metadata (MEDICAL_DOCUMENTS)."""

    __tablename__ = "medical_documents"
    __table_args__ = (
        Index("ix_medical_documents_patient_uploaded", "patient_id", "uploaded_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hospital_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("hospitals.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("patients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    document_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="other",
        server_default=text("'other'"),
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="application/octet-stream",
        server_default=text("'application/octet-stream'"),
    )
    file_size_bytes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    patient: Mapped[Patient] = relationship(back_populates="documents")
