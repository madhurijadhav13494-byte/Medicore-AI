"""Pydantic schemas for EMR diagnoses, clinical observations, prescriptions, and version history."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EmrRecordCreateRequest(BaseModel):
    """Payload to create or append a versioned clinical EMR record."""

    record_id: uuid.UUID | None = None
    patient_id: uuid.UUID
    encounter_type: str = Field(default="consultation", min_length=2, max_length=64)
    chief_complaint: str = Field(min_length=2, max_length=500)
    clinical_notes: str = Field(min_length=2, max_length=5000)
    vitals: dict[str, Any] = Field(default_factory=dict)
    diagnosis_codes: list[str] = Field(default_factory=list)
    treatment_plan: str | None = Field(default=None, max_length=5000)


class EmrRecordUpdateRequest(BaseModel):
    """Payload to append a new immutable version snapshot to an existing EMR record."""

    patient_id: uuid.UUID | None = None
    encounter_type: str | None = Field(default=None, min_length=2, max_length=64)
    chief_complaint: str = Field(min_length=2, max_length=500)
    clinical_notes: str = Field(min_length=2, max_length=5000)
    vitals: dict[str, Any] = Field(default_factory=dict)
    diagnosis_codes: list[str] = Field(default_factory=list)
    treatment_plan: str | None = Field(default=None, max_length=5000)


class EmrRecordVersionResponse(BaseModel):
    """Immutable snapshot of a single EMR record version."""

    model_config = ConfigDict(frozen=True)

    record_id: uuid.UUID
    version: int
    hospital_id: str
    patient_id: uuid.UUID
    author_user_id: str
    author_role: str
    encounter_type: str
    chief_complaint: str
    clinical_notes: str
    vitals: dict[str, Any]
    diagnosis_codes: list[str]
    treatment_plan: str | None = None
    created_at: datetime


class PrescriptionCreateRequest(BaseModel):
    """Payload to issue a medication prescription for a patient."""

    patient_id: uuid.UUID
    record_id: uuid.UUID | None = None
    medication_name: str = Field(min_length=2, max_length=255)
    dosage: str = Field(min_length=1, max_length=128)
    frequency: str = Field(min_length=1, max_length=128)
    duration_days: int = Field(default=7, ge=1, le=365)
    instructions: str | None = Field(default=None, max_length=2000)


class PrescriptionResponse(BaseModel):
    """Issued medication prescription."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hospital_id: str
    patient_id: uuid.UUID
    record_id: uuid.UUID | None = None
    prescribed_by_user_id: str
    medication_name: str
    dosage: str
    frequency: str
    duration_days: int
    instructions: str | None = None
    status: str
    created_at: datetime
