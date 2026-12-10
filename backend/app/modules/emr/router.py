"""Clinician-authorized EMR REST endpoints with immutable versioning and tenant isolation."""

import uuid

from fastapi import APIRouter, Depends, status

from app.core.security import AuthenticatedUser, Permission, get_current_user, require_permissions
from app.modules.emr.service import (
    EmrRecordCreateRequest,
    EmrRecordUpdateRequest,
    EmrRecordVersionResponse,
    EmrService,
    EmrStore,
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
    store: EmrStore = Depends(get_emr_store),  # noqa: B008
) -> EmrService:
    """Provide an EmrService bound to the shared EMR store."""
    return EmrService(store=store)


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
    return service.create_or_append_record(actor=actor, payload=payload)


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
    return service.update_record(actor=actor, record_id=record_id, payload=payload)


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
    return service.get_record_versions(actor=actor, record_id=record_id)
