"""Clinician-authorized EMR REST endpoints with immutable versioning and tenant isolation."""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import AuthenticatedUser, Permission, get_current_user, require_permissions
from app.db.session import get_db
from app.modules.emr.schemas import (
    EmrRecordCreateRequest,
    EmrRecordUpdateRequest,
    EmrRecordVersionResponse,
    PrescriptionCreateRequest,
    PrescriptionResponse,
)
from app.modules.emr.service import (
    EmrService,
    EmrStore,
    SqlAlchemyEmrStore,
    get_emr_store,
)

router = APIRouter(prefix="/emr", tags=["EMR"])

__all__ = [
    "EmrRecordCreateRequest",
    "EmrRecordUpdateRequest",
    "EmrRecordVersionResponse",
    "EmrService",
    "EmrStore",
    "get_emr_service",
    "get_emr_store",
    "router",
]


def get_emr_service(
    db: AsyncSession = Depends(get_db),  # noqa: B008
) -> EmrService:
    """Provide an EmrService bound to the active database session."""
    return EmrService(store=SqlAlchemyEmrStore(db))


@router.get(
    "/records",
    response_model=list[EmrRecordVersionResponse],
    summary="List latest EMR records scoped to the hospital tenant",
)
async def list_emr_records(
    patient_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(require_permissions(Permission.MEDICAL_RECORDS_READ)),  # noqa: B008
    service: EmrService = Depends(get_emr_service),  # noqa: B008
) -> list[EmrRecordVersionResponse]:
    return await service.list_records(actor=actor, patient_id=patient_id)


@router.post(
    "/records",
    response_model=EmrRecordVersionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or append a versioned EMR record (clinician-only)",
)
async def create_emr_record(
    payload: EmrRecordCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.MEDICAL_RECORDS_WRITE)),  # noqa: B008
    service: EmrService = Depends(get_emr_service),  # noqa: B008
) -> EmrRecordVersionResponse:
    return await service.create_or_append_record(actor=actor, payload=payload)


@router.put(
    "/records/{record_id}",
    response_model=EmrRecordVersionResponse,
    status_code=status.HTTP_200_OK,
    summary="Append a new immutable version snapshot to an existing EMR record (clinician-only)",
)
async def update_emr_record(
    record_id: uuid.UUID,
    payload: EmrRecordUpdateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.MEDICAL_RECORDS_WRITE)),  # noqa: B008
    service: EmrService = Depends(get_emr_service),  # noqa: B008
) -> EmrRecordVersionResponse:
    return await service.update_record(actor=actor, record_id=record_id, payload=payload)


@router.get(
    "/records/{record_id}/versions",
    response_model=list[EmrRecordVersionResponse],
    summary="List immutable versions of an EMR record",
)
async def get_emr_record_versions(
    record_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: EmrService = Depends(get_emr_service),  # noqa: B008
) -> list[EmrRecordVersionResponse]:
    return await service.get_record_versions(actor=actor, record_id=record_id)


@router.post(
    "/prescriptions",
    response_model=PrescriptionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a prescription for a patient (clinician-only)",
)
async def create_prescription(
    payload: PrescriptionCreateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PRESCRIPTIONS_WRITE)),  # noqa: B008
    service: EmrService = Depends(get_emr_service),  # noqa: B008
) -> PrescriptionResponse:
    return await service.create_prescription(actor=actor, payload=payload)


@router.get(
    "/prescriptions",
    response_model=list[PrescriptionResponse],
    summary="List prescriptions scoped to the hospital tenant",
)
async def list_prescriptions(
    patient_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    actor: AuthenticatedUser = Depends(require_permissions(Permission.PRESCRIPTIONS_READ)),  # noqa: B008
    service: EmrService = Depends(get_emr_service),  # noqa: B008
) -> list[PrescriptionResponse]:
    return await service.list_prescriptions(actor=actor, patient_id=patient_id)
