"""Clinician-authorized EMR REST endpoints with immutable versioning and tenant isolation."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.audit import AuditAction, get_audit_service
from app.core.security import (
    AuthenticatedUser,
    AuthorizationError,
    Permission,
    Role,
    get_current_user,
    require_permissions,
)
from app.core.tenancy import assert_resource_tenant

router = APIRouter(prefix="/emr", tags=["EMR"])


class EmrRecordCreateRequest(BaseModel):
    """Payload to create or append a versioned clinical EMR record."""

    record_id: uuid.UUID | None = None
    patient_id: uuid.UUID
    encounter_type: str = Field(default="consultation", min_length=2, max_length=64)
    chief_complaint: str = Field(min_length=2, max_length=500)
    clinical_notes: str = Field(min_length=2, max_length=5000)
    vitals: dict[str, Any] = Field(default_factory=dict)
    diagnosis_codes: list[str] = Field(default_factory=list)


class EmrRecordVersionResponse(BaseModel):
    """Immutable snapshot of a single EMR record version."""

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
    created_at: datetime


class EmrStore:
    """In-memory tenant-scoped versioned EMR store."""

    def __init__(self) -> None:
        self._records: dict[uuid.UUID, list[EmrRecordVersionResponse]] = {}

    def clear(self) -> None:
        self._records.clear()

    def add_version(
        self,
        *,
        hospital_id: str,
        author: AuthenticatedUser,
        payload: EmrRecordCreateRequest,
    ) -> EmrRecordVersionResponse:
        record_id = payload.record_id or uuid.uuid4()
        existing = self._records.get(record_id, [])
        if existing:
            assert_resource_tenant(existing[0].hospital_id, hospital_id, allow_super_admin=False)
        version_num = len(existing) + 1
        entry = EmrRecordVersionResponse(
            record_id=record_id,
            version=version_num,
            hospital_id=hospital_id,
            patient_id=payload.patient_id,
            author_user_id=author.user_id,
            author_role=author.role.value,
            encounter_type=payload.encounter_type,
            chief_complaint=payload.chief_complaint,
            clinical_notes=payload.clinical_notes,
            vitals=payload.vitals,
            diagnosis_codes=payload.diagnosis_codes,
            created_at=datetime.now(UTC),
        )
        existing.append(entry)
        self._records[record_id] = existing
        return entry

    def get_versions(
        self,
        *,
        record_id: uuid.UUID,
        hospital_id: str,
    ) -> list[EmrRecordVersionResponse]:
        versions = self._records.get(record_id)
        if not versions:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="EMR record not found",
            )
        assert_resource_tenant(versions[0].hospital_id, hospital_id, allow_super_admin=False)
        return list(versions)


_emr_store = EmrStore()


def get_emr_store() -> EmrStore:
    """Return the shared EMR store instance."""
    return _emr_store


def _deny_super_admin_phi(actor: AuthenticatedUser) -> None:
    if actor.role == Role.SUPER_ADMIN:
        raise AuthorizationError(
            "Super Admin governance is isolated from individual hospital patient PHI"
        )


@router.post(
    "/records",
    response_model=EmrRecordVersionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or append a versioned EMR record (clinician-only)",
)
async def create_emr_record(
    payload: EmrRecordCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.MEDICAL_RECORDS_WRITE)),  # noqa: B008
    store: EmrStore = Depends(get_emr_store),  # noqa: B008
) -> EmrRecordVersionResponse:
    _deny_super_admin_phi(actor)
    created = store.add_version(
        hospital_id=actor.hospital_id,
        author=actor,
        payload=payload,
    )
    get_audit_service().record(
        hospital_id=actor.hospital_id,
        user_id=actor.user_id,
        user_role=actor.role.value,
        action=AuditAction.DATA_CREATE,
        resource_type="emr_record",
        resource_id=str(created.record_id),
        outcome="success",
        details={"version": created.version},
    )
    return created


@router.get(
    "/records/{record_id}/versions",
    response_model=list[EmrRecordVersionResponse],
    summary="List immutable versions of an EMR record",
)
async def get_emr_record_versions(
    record_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    store: EmrStore = Depends(get_emr_store),  # noqa: B008
) -> list[EmrRecordVersionResponse]:
    _deny_super_admin_phi(actor)
    can_read_clinical = Permission.MEDICAL_RECORDS_READ in actor.permissions
    can_read_own = Permission.OWN_RECORDS_READ in actor.permissions
    if not can_read_clinical and not can_read_own:
        raise AuthorizationError("Insufficient permissions to read EMR records")

    versions = store.get_versions(record_id=record_id, hospital_id=actor.hospital_id)
    if not can_read_clinical and str(versions[0].patient_id) != actor.user_id:
        raise AuthorizationError("Patients may only access their own medical records")

    get_audit_service().record(
        hospital_id=actor.hospital_id,
        user_id=actor.user_id,
        user_role=actor.role.value,
        action=AuditAction.DATA_READ,
        resource_type="emr_record",
        resource_id=str(record_id),
        outcome="success",
        details={"version_count": len(versions)},
    )
    return versions
