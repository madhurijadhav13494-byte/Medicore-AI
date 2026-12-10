"""Tenant-isolated patient endpoints enforcing RBAC and Super Admin PHI isolation."""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.audit import AuditAction, get_audit_service
from app.core.security import (
    AuthenticatedUser,
    AuthorizationError,
    Permission,
    Role,
    require_permissions,
)
from app.core.tenancy import assert_resource_tenant

router = APIRouter(prefix="/patients", tags=["Patients"])


class PatientCreateRequest(BaseModel):
    """Request payload to register a patient record within the active hospital tenant."""

    full_name: str = Field(min_length=2, max_length=255)
    mrn: str = Field(min_length=2, max_length=64)
    date_of_birth: str = Field(min_length=4, max_length=32)


class PatientResponse(BaseModel):
    """Tenant-scoped patient record."""

    id: uuid.UUID
    hospital_id: str
    full_name: str
    mrn: str
    date_of_birth: str
    created_at: datetime


class PatientStore:
    """In-memory tenant-scoped patient store."""

    def __init__(self) -> None:
        self._patients: dict[uuid.UUID, PatientResponse] = {}

    def clear(self) -> None:
        self._patients.clear()

    def create(self, *, hospital_id: str, payload: PatientCreateRequest) -> PatientResponse:
        patient = PatientResponse(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            full_name=payload.full_name.strip(),
            mrn=payload.mrn.strip(),
            date_of_birth=payload.date_of_birth.strip(),
            created_at=datetime.now(UTC),
        )
        self._patients[patient.id] = patient
        return patient

    def list_for_hospital(self, hospital_id: str) -> list[PatientResponse]:
        return [p for p in self._patients.values() if p.hospital_id == hospital_id]

    def get_by_id(self, *, patient_id: uuid.UUID, hospital_id: str) -> PatientResponse:
        patient = self._patients.get(patient_id)
        if patient is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Patient not found",
            )
        assert_resource_tenant(patient.hospital_id, hospital_id, allow_super_admin=False)
        return patient


_patient_store = PatientStore()


def get_patient_store() -> PatientStore:
    """Return the shared patient store instance."""
    return _patient_store


def _deny_super_admin_phi(actor: AuthenticatedUser) -> None:
    if actor.role == Role.SUPER_ADMIN:
        raise AuthorizationError(
            "Super Admin governance is isolated from individual hospital patient PHI"
        )


@router.get(
    "",
    response_model=list[PatientResponse],
    summary="List patients scoped to the authenticated hospital tenant",
)
async def list_patients(
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
    store: PatientStore = Depends(get_patient_store),  # noqa: B008
) -> list[PatientResponse]:
    _deny_super_admin_phi(actor)
    patients = store.list_for_hospital(actor.hospital_id)
    get_audit_service().record(
        hospital_id=actor.hospital_id,
        user_id=actor.user_id,
        user_role=actor.role.value,
        action=AuditAction.DATA_READ,
        resource_type="patient",
        outcome="success",
        details={"count": len(patients)},
    )
    return patients


@router.post(
    "",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a patient record in the authenticated hospital tenant",
)
async def create_patient(
    payload: PatientCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_WRITE)),  # noqa: B008
    store: PatientStore = Depends(get_patient_store),  # noqa: B008
) -> PatientResponse:
    _deny_super_admin_phi(actor)
    created = store.create(hospital_id=actor.hospital_id, payload=payload)
    get_audit_service().record(
        hospital_id=actor.hospital_id,
        user_id=actor.user_id,
        user_role=actor.role.value,
        action=AuditAction.DATA_CREATE,
        resource_type="patient",
        resource_id=str(created.id),
        outcome="success",
    )
    return created


@router.get(
    "/{patient_id}",
    response_model=PatientResponse,
    summary="Get a patient record by ID with strict cross-tenant isolation",
)
async def get_patient(
    patient_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
    store: PatientStore = Depends(get_patient_store),  # noqa: B008
) -> PatientResponse:
    _deny_super_admin_phi(actor)
    patient = store.get_by_id(patient_id=patient_id, hospital_id=actor.hospital_id)
    get_audit_service().record(
        hospital_id=actor.hospital_id,
        user_id=actor.user_id,
        user_role=actor.role.value,
        action=AuditAction.DATA_READ,
        resource_type="patient",
        resource_id=str(patient_id),
        outcome="success",
    )
    return patient
