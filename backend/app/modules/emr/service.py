"""EMR management service preserving immutable version history snapshots and audit trails."""

import copy
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.audit import AuditAction, AuditService, get_audit_service
from app.core.security import AuthenticatedUser, AuthorizationError, Permission, Role
from app.core.tenancy import TenantIsolationError, assert_resource_tenant


class EmrRecordCreateRequest(BaseModel):
    """Payload to create or append a versioned clinical EMR record."""

    record_id: uuid.UUID | None = None
    patient_id: uuid.UUID
    encounter_type: str = Field(default="consultation", min_length=2, max_length=64)
    chief_complaint: str = Field(min_length=2, max_length=500)
    clinical_notes: str = Field(min_length=2, max_length=5000)
    vitals: dict[str, Any] = Field(default_factory=dict)
    diagnosis_codes: list[str] = Field(default_factory=list)


class EmrRecordUpdateRequest(BaseModel):
    """Payload to append a new immutable version snapshot to an existing EMR record."""

    patient_id: uuid.UUID | None = None
    encounter_type: str | None = Field(default=None, min_length=2, max_length=64)
    chief_complaint: str = Field(min_length=2, max_length=500)
    clinical_notes: str = Field(min_length=2, max_length=5000)
    vitals: dict[str, Any] = Field(default_factory=dict)
    diagnosis_codes: list[str] = Field(default_factory=list)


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
    created_at: datetime


class EmrStore:
    """In-memory tenant-scoped versioned EMR store preserving immutable snapshots."""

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
            vitals=copy.deepcopy(payload.vitals),
            diagnosis_codes=list(payload.diagnosis_codes),
            created_at=datetime.now(UTC),
        )
        # Store a new list reference so previously returned lists cannot mutate history.
        self._records[record_id] = [*existing, entry]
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


class EmrService:
    """Service layer for tenant-isolated EMR records with immutable snapshots and audit trails."""

    def __init__(
        self,
        store: EmrStore | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._store = store or get_emr_store()
        self._audit = audit_service or get_audit_service()

    def create_or_append_record(
        self,
        *,
        actor: AuthenticatedUser,
        payload: EmrRecordCreateRequest,
    ) -> EmrRecordVersionResponse:
        """Create a new EMR record or append a new immutable version snapshot."""
        _deny_super_admin_phi(actor)
        try:
            created = self._store.add_version(
                hospital_id=actor.hospital_id,
                author=actor,
                payload=payload,
            )
        except TenantIsolationError:
            self._audit.record(
                hospital_id=actor.hospital_id,
                user_id=actor.user_id,
                user_role=actor.role.value,
                action=AuditAction.TENANT_VIOLATION,
                resource_type="emr_record",
                resource_id=str(payload.record_id) if payload.record_id else None,
                outcome="denied",
                details={"operation": "create_or_append"},
            )
            raise

        action = AuditAction.DATA_CREATE if created.version == 1 else AuditAction.DATA_UPDATE
        details: dict[str, Any] = {
            "version": created.version,
            "patient_id": str(created.patient_id),
            "encounter_type": created.encounter_type,
        }
        if created.version > 1:
            details["previous_version"] = created.version - 1

        self._audit.record(
            hospital_id=actor.hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=action,
            resource_type="emr_record",
            resource_id=str(created.record_id),
            outcome="success",
            details=details,
        )
        return created

    def update_record(
        self,
        *,
        actor: AuthenticatedUser,
        record_id: uuid.UUID,
        payload: EmrRecordUpdateRequest,
    ) -> EmrRecordVersionResponse:
        """Append a new immutable snapshot for an existing EMR record."""
        _deny_super_admin_phi(actor)
        try:
            existing = self._store.get_versions(
                record_id=record_id,
                hospital_id=actor.hospital_id,
            )
        except TenantIsolationError:
            self._audit.record(
                hospital_id=actor.hospital_id,
                user_id=actor.user_id,
                user_role=actor.role.value,
                action=AuditAction.TENANT_VIOLATION,
                resource_type="emr_record",
                resource_id=str(record_id),
                outcome="denied",
                details={"operation": "update"},
            )
            raise

        latest = existing[-1]
        append_payload = EmrRecordCreateRequest(
            record_id=record_id,
            patient_id=payload.patient_id or latest.patient_id,
            encounter_type=payload.encounter_type or latest.encounter_type,
            chief_complaint=payload.chief_complaint,
            clinical_notes=payload.clinical_notes,
            vitals=payload.vitals,
            diagnosis_codes=payload.diagnosis_codes,
        )
        return self.create_or_append_record(actor=actor, payload=append_payload)

    def get_record_versions(
        self,
        *,
        actor: AuthenticatedUser,
        record_id: uuid.UUID,
    ) -> list[EmrRecordVersionResponse]:
        """Return all immutable version snapshots for an EMR record and record an audit read."""
        _deny_super_admin_phi(actor)
        can_read_clinical = Permission.MEDICAL_RECORDS_READ in actor.permissions
        can_read_own = Permission.OWN_RECORDS_READ in actor.permissions
        if not can_read_clinical and not can_read_own:
            self._audit.record(
                hospital_id=actor.hospital_id,
                user_id=actor.user_id,
                user_role=actor.role.value,
                action=AuditAction.RBAC_DENIED,
                resource_type="emr_record",
                resource_id=str(record_id),
                outcome="denied",
                details={"operation": "read_versions"},
            )
            raise AuthorizationError("Insufficient permissions to read EMR records")

        try:
            versions = self._store.get_versions(
                record_id=record_id,
                hospital_id=actor.hospital_id,
            )
        except TenantIsolationError:
            self._audit.record(
                hospital_id=actor.hospital_id,
                user_id=actor.user_id,
                user_role=actor.role.value,
                action=AuditAction.TENANT_VIOLATION,
                resource_type="emr_record",
                resource_id=str(record_id),
                outcome="denied",
                details={"operation": "read_versions"},
            )
            raise

        if not can_read_clinical and str(versions[0].patient_id) != actor.user_id:
            self._audit.record(
                hospital_id=actor.hospital_id,
                user_id=actor.user_id,
                user_role=actor.role.value,
                action=AuditAction.RBAC_DENIED,
                resource_type="emr_record",
                resource_id=str(record_id),
                outcome="denied",
                details={"reason": "patient_own_records_only"},
            )
            raise AuthorizationError("Patients may only access their own medical records")

        self._audit.record(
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
