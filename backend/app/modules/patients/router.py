"""Tenant-isolated patient endpoints enforcing RBAC and Super Admin PHI isolation."""

import uuid

from fastapi import (
    APIRouter,
    Depends,
    Query,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import AuthenticatedUser, Permission, require_permissions
from app.db.session import get_db
from app.modules.patients.schemas import (
    MedicalDocumentCreateRequest,
    MedicalDocumentResponse,
    PatientCreateRequest,
    PatientResponse,
    PatientSearchFilters,
    PatientTimelineResponse,
    PatientUpdateRequest,
)
from app.modules.patients.service import (
    InMemoryPatientStore,
    PatientService,
    SqlAlchemyPatientStore,
)

router = APIRouter(prefix="/patients", tags=["Patients"])

PatientStore = InMemoryPatientStore
_patient_store = InMemoryPatientStore()


def get_patient_store() -> InMemoryPatientStore:
    """Return the shared in-memory patient store instance for isolated tests."""
    return _patient_store


def get_patient_service(
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> PatientService:
    """Provide a PatientService bound to the active database session."""
    return PatientService(SqlAlchemyPatientStore(db))


@router.get(
    "",
    response_model=list[PatientResponse],
    summary="Search and list patients scoped to the authenticated hospital tenant",
)
async def list_patients(
    q: str | None = Query(default=None),  # noqa: B008
    blood_group: str | None = Query(default=None),  # noqa: B008
    condition: str | None = Query(default=None),  # noqa: B008
    allergy: str | None = Query(default=None),  # noqa: B008
    is_active: bool | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> list[PatientResponse]:
    filters = PatientSearchFilters(
        q=q,
        blood_group=blood_group,
        condition=condition,
        allergy=allergy,
        is_active=is_active,
    )
    return await service.list_patients(actor=actor, filters=filters)


@router.post(
    "",
    response_model=PatientResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a patient record in the authenticated hospital tenant",
)
async def create_patient(
    payload: PatientCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_WRITE)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> PatientResponse:
    return await service.register_patient(actor=actor, payload=payload)


@router.get(
    "/{patient_id}",
    response_model=PatientResponse,
    summary="Get a patient record by ID with strict cross-tenant isolation",
)
async def get_patient(
    patient_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> PatientResponse:
    return await service.get_patient(actor=actor, patient_id=patient_id)


@router.patch(
    "/{patient_id}",
    response_model=PatientResponse,
    summary="Update a patient profile and medical intake history with audit logging",
)
async def update_patient(
    patient_id: uuid.UUID,
    payload: PatientUpdateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_WRITE)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> PatientResponse:
    return await service.update_patient(actor=actor, patient_id=patient_id, payload=payload)


@router.get(
    "/{patient_id}/timeline",
    response_model=PatientTimelineResponse,
    summary="Get chronological patient health timeline",
)
async def get_patient_timeline(
    patient_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> PatientTimelineResponse:
    return await service.get_timeline(actor=actor, patient_id=patient_id)


@router.post(
    "/{patient_id}/documents",
    response_model=MedicalDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a medical document or report for a patient",
)
async def upload_patient_document(
    patient_id: uuid.UUID,
    payload: MedicalDocumentCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_WRITE)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> MedicalDocumentResponse:
    return await service.upload_document_base64(
        actor=actor,
        patient_id=patient_id,
        title=payload.title,
        document_type=payload.document_type,
        file_name=payload.file_name,
        content_type=payload.content_type,
        content_base64=payload.content_base64,
        notes=payload.notes,
    )


@router.get(
    "/{patient_id}/documents",
    response_model=list[MedicalDocumentResponse],
    summary="List uploaded medical documents for a patient",
)
async def list_patient_documents(
    patient_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PATIENTS_READ)),  # noqa: B008
    service: PatientService = Depends(get_patient_service),  # noqa: B008
) -> list[MedicalDocumentResponse]:
    return await service.list_documents(actor=actor, patient_id=patient_id)
