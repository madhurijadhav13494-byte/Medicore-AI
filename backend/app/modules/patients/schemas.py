"""Pydantic schemas for patient registration, medical intake, search, timeline, and documents."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PreviousVisitEntry(BaseModel):
    """Summary of a prior visit recorded during patient intake."""

    visit_date: str = Field(min_length=4, max_length=32)
    reason: str = Field(min_length=1, max_length=255)
    clinician_name: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=1000)


class PatientCreateRequest(BaseModel):
    """Request payload to register a patient record within the active hospital tenant."""

    full_name: str = Field(min_length=2, max_length=255)
    mrn: str | None = Field(default=None, min_length=2, max_length=64)
    date_of_birth: str = Field(min_length=4, max_length=32)
    gender: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=1000)
    blood_group: str | None = Field(default=None, max_length=16)
    emergency_contact_name: str | None = Field(default=None, max_length=255)
    emergency_contact_phone: str | None = Field(default=None, max_length=32)
    emergency_contact_relation: str | None = Field(default=None, max_length=64)
    allergies: list[str] = Field(default_factory=list)
    medications: list[str] = Field(default_factory=list)
    existing_conditions: list[str] = Field(default_factory=list)
    previous_visits: list[PreviousVisitEntry | dict[str, Any]] = Field(default_factory=list)


class PatientUpdateRequest(BaseModel):
    """Partial update payload for patient profile and medical history."""

    full_name: str | None = Field(default=None, min_length=2, max_length=255)
    date_of_birth: str | None = Field(default=None, min_length=4, max_length=32)
    gender: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=1000)
    blood_group: str | None = Field(default=None, max_length=16)
    emergency_contact_name: str | None = Field(default=None, max_length=255)
    emergency_contact_phone: str | None = Field(default=None, max_length=32)
    emergency_contact_relation: str | None = Field(default=None, max_length=64)
    allergies: list[str] | None = None
    medications: list[str] | None = None
    existing_conditions: list[str] | None = None
    previous_visits: list[PreviousVisitEntry | dict[str, Any]] | None = None
    is_active: bool | None = None


class PatientSearchFilters(BaseModel):
    """Filter criteria for tenant-scoped patient search."""

    q: str | None = None
    blood_group: str | None = None
    condition: str | None = None
    allergy: str | None = None
    is_active: bool | None = None


class PatientResponse(BaseModel):
    """Tenant-scoped patient record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: str
    patient_number: str
    mrn: str
    full_name: str
    date_of_birth: str
    gender: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    blood_group: str | None = None
    emergency_contact_name: str | None = None
    emergency_contact_phone: str | None = None
    emergency_contact_relation: str | None = None
    allergies: list[str] = Field(default_factory=list)
    medications: list[str] = Field(default_factory=list)
    existing_conditions: list[str] = Field(default_factory=list)
    previous_visits: list[dict[str, Any]] = Field(default_factory=list)
    is_active: bool = True
    created_at: datetime
    updated_at: datetime | None = None


class MedicalDocumentCreateRequest(BaseModel):
    """JSON payload for uploading a medical document (base64 or text content)."""

    title: str = Field(min_length=1, max_length=255)
    document_type: str = Field(default="other", min_length=2, max_length=64)
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/pdf", max_length=128)
    content_base64: str | None = None
    notes: str | None = Field(default=None, max_length=2000)


class MedicalDocumentResponse(BaseModel):
    """Stored medical document metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: str
    patient_id: uuid.UUID
    uploaded_by_user_id: str
    title: str
    document_type: str
    file_name: str
    content_type: str
    file_size_bytes: int
    s3_key: str
    notes: str | None = None
    uploaded_at: datetime


class TimelineEventResponse(BaseModel):
    """Single chronological event in a patient's health timeline."""

    id: str
    event_type: str
    title: str
    summary: str
    occurred_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class PatientTimelineResponse(BaseModel):
    """Chronological patient health timeline aggregating visits, appointments, EMR, and docs."""

    patient_id: uuid.UUID
    patient_number: str
    full_name: str
    events: list[TimelineEventResponse]
