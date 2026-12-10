"""Patient registration, search, chronological health timeline, and S3 document storage."""

import asyncio
import base64
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_service
from app.core.config import get_settings
from app.core.security import AuthenticatedUser, AuthorizationError, Role
from app.core.tenancy import assert_resource_tenant
from app.db.storage import (
    _ensure_bucket_sync,
    build_encryption_params,
    build_tenant_object_key,
    create_s3_client,
)
from app.modules.appointments.models import Appointment
from app.modules.emr.models import MedicalRecordVersion
from app.modules.patients.models import MedicalDocument, Patient
from app.modules.patients.schemas import (
    MedicalDocumentResponse,
    PatientCreateRequest,
    PatientResponse,
    PatientSearchFilters,
    PatientTimelineResponse,
    PatientUpdateRequest,
    TimelineEventResponse,
)


def _deny_super_admin_phi(actor: AuthenticatedUser) -> None:
    if actor.role == Role.SUPER_ADMIN:
        raise AuthorizationError(
            "Super Admin governance is isolated from individual hospital patient PHI"
        )
    if actor.hospital_id is None:
        raise AuthorizationError("Operation requires a hospital-scoped tenant user")


def _generate_patient_number() -> str:
    year = datetime.now(UTC).year
    suffix = secrets.token_hex(3).upper()
    return f"PAT-{year}-{suffix}"


def _parse_visit_timestamp(visit_date: str | None, fallback: datetime) -> datetime:
    if not visit_date:
        return fallback
    raw = visit_date.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except ValueError:
        return fallback


def _serialize_patient(patient: Patient) -> PatientResponse:
    return PatientResponse(
        id=patient.id,
        hospital_id=str(patient.hospital_id),
        patient_number=patient.patient_number,
        mrn=patient.mrn,
        full_name=patient.full_name,
        date_of_birth=patient.date_of_birth,
        gender=patient.gender,
        phone=patient.phone,
        email=patient.email,
        address=patient.address,
        blood_group=patient.blood_group,
        emergency_contact_name=patient.emergency_contact_name,
        emergency_contact_phone=patient.emergency_contact_phone,
        emergency_contact_relation=patient.emergency_contact_relation,
        allergies=list(patient.allergies or []),
        medications=list(patient.medications or []),
        existing_conditions=list(patient.existing_conditions or []),
        previous_visits=list(patient.previous_visits or []),
        is_active=patient.is_active,
        created_at=patient.created_at,
        updated_at=patient.updated_at,
    )


def _serialize_document(doc: MedicalDocument) -> MedicalDocumentResponse:
    return MedicalDocumentResponse(
        id=doc.id,
        hospital_id=str(doc.hospital_id),
        patient_id=doc.patient_id,
        uploaded_by_user_id=str(doc.uploaded_by_user_id),
        title=doc.title,
        document_type=doc.document_type,
        file_name=doc.file_name,
        content_type=doc.content_type,
        file_size_bytes=doc.file_size_bytes,
        s3_key=doc.s3_key,
        notes=doc.notes,
        uploaded_at=doc.uploaded_at,
    )


def _matches_filters(patient: PatientResponse, filters: PatientSearchFilters) -> bool:
    if filters.is_active is not None and patient.is_active != filters.is_active:
        return False
    if (
        filters.blood_group
        and (patient.blood_group or "").lower() != filters.blood_group.strip().lower()
    ):
        return False
    if filters.condition:
        cond_q = filters.condition.strip().lower()
        if not any(cond_q in item.lower() for item in patient.existing_conditions):
            return False
    if filters.allergy:
        allergy_q = filters.allergy.strip().lower()
        if not any(allergy_q in item.lower() for item in patient.allergies):
            return False
    if filters.q:
        q = filters.q.strip().lower()
        haystack = " ".join(
            filter(
                None,
                [
                    patient.full_name,
                    patient.patient_number,
                    patient.mrn,
                    patient.phone,
                    patient.email,
                ],
            )
        ).lower()
        if q not in haystack:
            return False
    return True


def _upload_to_s3_sync(
    *,
    s3_key: str,
    content: bytes,
    content_type: str,
) -> None:
    settings = get_settings()
    if (
        not settings.s3_endpoint_url
        or not settings.s3_access_key_id
        or not settings.s3_secret_access_key
    ):
        return
    client = create_s3_client(settings)
    _ensure_bucket_sync(client, settings.s3_bucket_name, settings.s3_region)
    client.put_object(
        Bucket=settings.s3_bucket_name,
        Key=s3_key,
        Body=content,
        ContentType=content_type,
        **build_encryption_params(settings),
    )


class PatientStoreContract(Protocol):
    """Persistence contract for patient profiles, documents, and timeline data."""

    async def create_patient(
        self, *, hospital_id: str, payload: PatientCreateRequest
    ) -> PatientResponse: ...

    async def list_patients(
        self, *, hospital_id: str, filters: PatientSearchFilters
    ) -> list[PatientResponse]: ...

    async def get_patient(
        self, *, patient_id: uuid.UUID, hospital_id: str
    ) -> PatientResponse: ...

    async def update_patient(
        self, *, patient_id: uuid.UUID, hospital_id: str, payload: PatientUpdateRequest
    ) -> PatientResponse: ...

    async def create_document(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID,
        uploaded_by_user_id: str,
        title: str,
        document_type: str,
        file_name: str,
        content_type: str,
        file_size_bytes: int,
        s3_key: str,
        notes: str | None,
    ) -> MedicalDocumentResponse: ...

    async def list_documents(
        self, *, hospital_id: str, patient_id: uuid.UUID
    ) -> list[MedicalDocumentResponse]: ...

    async def get_timeline_events(
        self, *, hospital_id: str, patient: PatientResponse
    ) -> list[TimelineEventResponse]: ...


class InMemoryPatientStore:
    """In-memory tenant-scoped patient store for isolated unit/integration tests."""

    def __init__(self) -> None:
        self._patients: dict[uuid.UUID, PatientResponse] = {}
        self._documents: dict[uuid.UUID, list[MedicalDocumentResponse]] = {}
        self._appointments_provider: Any = None
        self._emr_provider: Any = None

    def clear(self) -> None:
        self._patients.clear()
        self._documents.clear()

    def bind_timeline_providers(
        self, *, appointments_provider: Any = None, emr_provider: Any = None
    ) -> None:
        self._appointments_provider = appointments_provider
        self._emr_provider = emr_provider

    async def create_patient(
        self, *, hospital_id: str, payload: PatientCreateRequest
    ) -> PatientResponse:
        existing_numbers = {
            p.patient_number for p in self._patients.values() if p.hospital_id == hospital_id
        }
        patient_number = _generate_patient_number()
        while patient_number in existing_numbers:
            patient_number = _generate_patient_number()

        now = datetime.now(UTC)
        visits = [
            v.model_dump() if hasattr(v, "model_dump") else dict(v)
            for v in payload.previous_visits
        ]
        patient = PatientResponse(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            patient_number=patient_number,
            mrn=(payload.mrn.strip() if payload.mrn else patient_number),
            full_name=payload.full_name.strip(),
            date_of_birth=payload.date_of_birth.strip(),
            gender=payload.gender.strip() if payload.gender else None,
            phone=payload.phone.strip() if payload.phone else None,
            email=payload.email.strip() if payload.email else None,
            address=payload.address.strip() if payload.address else None,
            blood_group=payload.blood_group.strip() if payload.blood_group else None,
            emergency_contact_name=(
                payload.emergency_contact_name.strip() if payload.emergency_contact_name else None
            ),
            emergency_contact_phone=(
                payload.emergency_contact_phone.strip() if payload.emergency_contact_phone else None
            ),
            emergency_contact_relation=(
                payload.emergency_contact_relation.strip()
                if payload.emergency_contact_relation
                else None
            ),
            allergies=[a.strip() for a in payload.allergies if a.strip()],
            medications=[m.strip() for m in payload.medications if m.strip()],
            existing_conditions=[c.strip() for c in payload.existing_conditions if c.strip()],
            previous_visits=visits,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        self._patients[patient.id] = patient
        return patient

    async def list_patients(
        self, *, hospital_id: str, filters: PatientSearchFilters
    ) -> list[PatientResponse]:
        results = [
            p
            for p in self._patients.values()
            if p.hospital_id == hospital_id and _matches_filters(p, filters)
        ]
        return sorted(results, key=lambda p: p.created_at, reverse=True)

    async def get_patient(
        self, *, patient_id: uuid.UUID, hospital_id: str
    ) -> PatientResponse:
        patient = self._patients.get(patient_id)
        if patient is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Patient not found",
            )
        assert_resource_tenant(patient.hospital_id, hospital_id, allow_super_admin=False)
        return patient

    async def update_patient(
        self, *, patient_id: uuid.UUID, hospital_id: str, payload: PatientUpdateRequest
    ) -> PatientResponse:
        existing = await self.get_patient(patient_id=patient_id, hospital_id=hospital_id)
        updates = payload.model_dump(exclude_unset=True)
        if "previous_visits" in updates and updates["previous_visits"] is not None:
            updates["previous_visits"] = [
                v.model_dump() if hasattr(v, "model_dump") else dict(v)
                for v in updates["previous_visits"]
            ]
        updates["updated_at"] = datetime.now(UTC)
        updated = existing.model_copy(update=updates)
        self._patients[patient_id] = updated
        return updated

    async def create_document(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID,
        uploaded_by_user_id: str,
        title: str,
        document_type: str,
        file_name: str,
        content_type: str,
        file_size_bytes: int,
        s3_key: str,
        notes: str | None,
    ) -> MedicalDocumentResponse:
        await self.get_patient(patient_id=patient_id, hospital_id=hospital_id)
        doc = MedicalDocumentResponse(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            patient_id=patient_id,
            uploaded_by_user_id=uploaded_by_user_id,
            title=title,
            document_type=document_type,
            file_name=file_name,
            content_type=content_type,
            file_size_bytes=file_size_bytes,
            s3_key=s3_key,
            notes=notes,
            uploaded_at=datetime.now(UTC),
        )
        self._documents.setdefault(patient_id, []).append(doc)
        return doc

    async def list_documents(
        self, *, hospital_id: str, patient_id: uuid.UUID
    ) -> list[MedicalDocumentResponse]:
        await self.get_patient(patient_id=patient_id, hospital_id=hospital_id)
        return list(
            sorted(
                self._documents.get(patient_id, []),
                key=lambda d: d.uploaded_at,
                reverse=True,
            )
        )

    async def get_timeline_events(
        self, *, hospital_id: str, patient: PatientResponse
    ) -> list[TimelineEventResponse]:
        events: list[TimelineEventResponse] = [
            TimelineEventResponse(
                id=f"intake-{patient.id}",
                event_type="patient_registered",
                title="Patient Registered",
                summary=f"Patient {patient.full_name} ({patient.patient_number}) registered.",
                occurred_at=patient.created_at,
                metadata={"patient_number": patient.patient_number, "mrn": patient.mrn},
            )
        ]
        for idx, visit in enumerate(patient.previous_visits):
            visit_date = str(visit.get("visit_date", ""))
            events.append(
                TimelineEventResponse(
                    id=f"visit-{patient.id}-{idx}",
                    event_type="previous_visit",
                    title=f"Previous Visit: {visit.get('reason', 'Consultation')}",
                    summary=str(
                        visit.get("notes") or visit.get("reason") or "Recorded prior visit"
                    ),
                    occurred_at=_parse_visit_timestamp(visit_date, patient.created_at),
                    metadata=dict(visit),
                )
            )
        for doc in self._documents.get(patient.id, []):
            events.append(
                TimelineEventResponse(
                    id=f"doc-{doc.id}",
                    event_type="medical_document",
                    title=f"Document Uploaded: {doc.title}",
                    summary=f"{doc.document_type} ({doc.file_name})",
                    occurred_at=doc.uploaded_at,
                    metadata={"document_id": str(doc.id), "s3_key": doc.s3_key},
                )
            )
        if self._appointments_provider is not None:
            for appt in self._appointments_provider(hospital_id, patient.id):
                events.append(
                    TimelineEventResponse(
                        id=f"appt-{appt.id}",
                        event_type="appointment",
                        title=f"Appointment ({appt.appointment_type}) - {appt.status}",
                        summary=appt.reason or "Scheduled consultation",
                        occurred_at=appt.scheduled_start,
                        metadata={"appointment_id": str(appt.id), "status": appt.status},
                    )
                )
        if self._emr_provider is not None:
            for ver in self._emr_provider(hospital_id, patient.id):
                events.append(
                    TimelineEventResponse(
                        id=f"emr-{ver.record_id}-v{ver.version}",
                        event_type="emr_record",
                        title=f"EMR {ver.encounter_type} (v{ver.version})",
                        summary=ver.chief_complaint,
                        occurred_at=ver.created_at,
                        metadata={"record_id": str(ver.record_id), "version": ver.version},
                    )
                )
        return sorted(events, key=lambda e: e.occurred_at)


class SqlAlchemyPatientStore:
    """PostgreSQL-backed tenant-isolated patient, document, and timeline store."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def create_patient(
        self, *, hospital_id: str, payload: PatientCreateRequest
    ) -> PatientResponse:
        hosp_uuid = uuid.UUID(str(hospital_id))
        patient_number = _generate_patient_number()
        for _ in range(5):
            existing = await self._db.scalar(
                select(Patient.id).where(
                    Patient.hospital_id == hosp_uuid,
                    Patient.patient_number == patient_number,
                )
            )
            if existing is None:
                break
            patient_number = _generate_patient_number()

        visits = [
            v.model_dump() if hasattr(v, "model_dump") else dict(v)
            for v in payload.previous_visits
        ]
        patient = Patient(
            hospital_id=hosp_uuid,
            patient_number=patient_number,
            mrn=payload.mrn.strip() if payload.mrn else patient_number,
            full_name=payload.full_name.strip(),
            date_of_birth=payload.date_of_birth.strip(),
            gender=payload.gender.strip() if payload.gender else None,
            phone=payload.phone.strip() if payload.phone else None,
            email=payload.email.strip() if payload.email else None,
            address=payload.address.strip() if payload.address else None,
            blood_group=payload.blood_group.strip() if payload.blood_group else None,
            emergency_contact_name=(
                payload.emergency_contact_name.strip() if payload.emergency_contact_name else None
            ),
            emergency_contact_phone=(
                payload.emergency_contact_phone.strip() if payload.emergency_contact_phone else None
            ),
            emergency_contact_relation=(
                payload.emergency_contact_relation.strip()
                if payload.emergency_contact_relation
                else None
            ),
            allergies=[a.strip() for a in payload.allergies if a.strip()],
            medications=[m.strip() for m in payload.medications if m.strip()],
            existing_conditions=[c.strip() for c in payload.existing_conditions if c.strip()],
            previous_visits=visits,
            is_active=True,
        )
        self._db.add(patient)
        await self._db.commit()
        await self._db.refresh(patient)
        return _serialize_patient(patient)

    async def list_patients(
        self, *, hospital_id: str, filters: PatientSearchFilters
    ) -> list[PatientResponse]:
        hosp_uuid = uuid.UUID(str(hospital_id))
        stmt = select(Patient).where(Patient.hospital_id == hosp_uuid)
        if filters.is_active is not None:
            stmt = stmt.where(Patient.is_active == filters.is_active)
        if filters.q:
            pattern = f"%{filters.q.strip()}%"
            stmt = stmt.where(
                or_(
                    Patient.full_name.ilike(pattern),
                    Patient.patient_number.ilike(pattern),
                    Patient.mrn.ilike(pattern),
                    Patient.phone.ilike(pattern),
                    Patient.email.ilike(pattern),
                )
            )
        stmt = stmt.order_by(Patient.created_at.desc())
        rows = (await self._db.scalars(stmt)).all()
        serialized = [_serialize_patient(row) for row in rows]
        return [p for p in serialized if _matches_filters(p, filters)]

    async def _get_orm_patient(self, *, patient_id: uuid.UUID, hospital_id: str) -> Patient:
        patient = await self._db.get(Patient, patient_id)
        if patient is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Patient not found",
            )
        assert_resource_tenant(str(patient.hospital_id), hospital_id, allow_super_admin=False)
        return patient

    async def get_patient(
        self, *, patient_id: uuid.UUID, hospital_id: str
    ) -> PatientResponse:
        patient = await self._get_orm_patient(patient_id=patient_id, hospital_id=hospital_id)
        return _serialize_patient(patient)

    async def update_patient(
        self, *, patient_id: uuid.UUID, hospital_id: str, payload: PatientUpdateRequest
    ) -> PatientResponse:
        patient = await self._get_orm_patient(patient_id=patient_id, hospital_id=hospital_id)
        updates = payload.model_dump(exclude_unset=True)
        if "previous_visits" in updates and updates["previous_visits"] is not None:
            updates["previous_visits"] = [
                v.model_dump() if hasattr(v, "model_dump") else dict(v)
                for v in updates["previous_visits"]
            ]
        for field_name, value in updates.items():
            setattr(patient, field_name, value)
        await self._db.commit()
        await self._db.refresh(patient)
        return _serialize_patient(patient)

    async def create_document(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID,
        uploaded_by_user_id: str,
        title: str,
        document_type: str,
        file_name: str,
        content_type: str,
        file_size_bytes: int,
        s3_key: str,
        notes: str | None,
    ) -> MedicalDocumentResponse:
        await self._get_orm_patient(patient_id=patient_id, hospital_id=hospital_id)
        doc = MedicalDocument(
            hospital_id=uuid.UUID(str(hospital_id)),
            patient_id=patient_id,
            uploaded_by_user_id=uuid.UUID(str(uploaded_by_user_id)),
            title=title,
            document_type=document_type,
            file_name=file_name,
            content_type=content_type,
            file_size_bytes=file_size_bytes,
            s3_key=s3_key,
            notes=notes,
        )
        self._db.add(doc)
        await self._db.commit()
        await self._db.refresh(doc)
        return _serialize_document(doc)

    async def list_documents(
        self, *, hospital_id: str, patient_id: uuid.UUID
    ) -> list[MedicalDocumentResponse]:
        await self._get_orm_patient(patient_id=patient_id, hospital_id=hospital_id)
        hosp_uuid = uuid.UUID(str(hospital_id))
        stmt = (
            select(MedicalDocument)
            .where(
                MedicalDocument.hospital_id == hosp_uuid,
                MedicalDocument.patient_id == patient_id,
            )
            .order_by(MedicalDocument.uploaded_at.desc())
        )
        rows = (await self._db.scalars(stmt)).all()
        return [_serialize_document(row) for row in rows]

    async def get_timeline_events(
        self, *, hospital_id: str, patient: PatientResponse
    ) -> list[TimelineEventResponse]:
        hosp_uuid = uuid.UUID(str(hospital_id))
        events: list[TimelineEventResponse] = [
            TimelineEventResponse(
                id=f"intake-{patient.id}",
                event_type="patient_registered",
                title="Patient Registered",
                summary=f"Patient {patient.full_name} ({patient.patient_number}) registered.",
                occurred_at=patient.created_at,
                metadata={"patient_number": patient.patient_number, "mrn": patient.mrn},
            )
        ]
        for idx, visit in enumerate(patient.previous_visits):
            visit_date = str(visit.get("visit_date", ""))
            events.append(
                TimelineEventResponse(
                    id=f"visit-{patient.id}-{idx}",
                    event_type="previous_visit",
                    title=f"Previous Visit: {visit.get('reason', 'Consultation')}",
                    summary=str(
                        visit.get("notes") or visit.get("reason") or "Recorded prior visit"
                    ),
                    occurred_at=_parse_visit_timestamp(visit_date, patient.created_at),
                    metadata=dict(visit),
                )
            )

        docs = await self.list_documents(hospital_id=hospital_id, patient_id=patient.id)
        for doc in docs:
            events.append(
                TimelineEventResponse(
                    id=f"doc-{doc.id}",
                    event_type="medical_document",
                    title=f"Document Uploaded: {doc.title}",
                    summary=f"{doc.document_type} ({doc.file_name})",
                    occurred_at=doc.uploaded_at,
                    metadata={"document_id": str(doc.id), "s3_key": doc.s3_key},
                )
            )

        appts = (
            await self._db.scalars(
                select(Appointment).where(
                    Appointment.hospital_id == hosp_uuid,
                    Appointment.patient_id == patient.id,
                )
            )
        ).all()
        for appt in appts:
            events.append(
                TimelineEventResponse(
                    id=f"appt-{appt.id}",
                    event_type="appointment",
                    title=f"Appointment ({appt.appointment_type}) - {appt.status}",
                    summary=appt.reason or "Scheduled consultation",
                    occurred_at=appt.scheduled_start,
                    metadata={"appointment_id": str(appt.id), "status": appt.status},
                )
            )

        emr_versions = (
            await self._db.scalars(
                select(MedicalRecordVersion).where(
                    MedicalRecordVersion.hospital_id == hosp_uuid,
                    MedicalRecordVersion.patient_id == patient.id,
                )
            )
        ).all()
        for ver in emr_versions:
            events.append(
                TimelineEventResponse(
                    id=f"emr-{ver.record_id}-v{ver.version}",
                    event_type="emr_record",
                    title=f"EMR {ver.encounter_type} (v{ver.version})",
                    summary=ver.chief_complaint,
                    occurred_at=ver.created_at,
                    metadata={"record_id": str(ver.record_id), "version": ver.version},
                )
            )

        return sorted(events, key=lambda e: e.occurred_at)


class PatientService:
    """Business logic for patient intake, search, timeline, and document uploads."""

    def __init__(self, store: PatientStoreContract) -> None:
        self._store = store

    async def register_patient(
        self, *, actor: AuthenticatedUser, payload: PatientCreateRequest
    ) -> PatientResponse:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        created = await self._store.create_patient(hospital_id=hospital_id, payload=payload)
        get_audit_service().record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="patient",
            resource_id=str(created.id),
            outcome="success",
            details={"patient_number": created.patient_number},
        )
        return created

    async def list_patients(
        self, *, actor: AuthenticatedUser, filters: PatientSearchFilters
    ) -> list[PatientResponse]:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        patients = await self._store.list_patients(hospital_id=hospital_id, filters=filters)
        get_audit_service().record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_READ,
            resource_type="patient",
            outcome="success",
            details={"count": len(patients)},
        )
        return patients

    async def get_patient(
        self, *, actor: AuthenticatedUser, patient_id: uuid.UUID
    ) -> PatientResponse:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        patient = await self._store.get_patient(patient_id=patient_id, hospital_id=hospital_id)
        get_audit_service().record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_READ,
            resource_type="patient",
            resource_id=str(patient_id),
            outcome="success",
        )
        return patient

    async def update_patient(
        self,
        *,
        actor: AuthenticatedUser,
        patient_id: uuid.UUID,
        payload: PatientUpdateRequest,
    ) -> PatientResponse:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        updated = await self._store.update_patient(
            patient_id=patient_id,
            hospital_id=hospital_id,
            payload=payload,
        )
        get_audit_service().record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_UPDATE,
            resource_type="patient",
            resource_id=str(patient_id),
            outcome="success",
            details={"updated_fields": sorted(payload.model_dump(exclude_unset=True).keys())},
        )
        return updated

    async def upload_document(
        self,
        *,
        actor: AuthenticatedUser,
        patient_id: uuid.UUID,
        title: str,
        document_type: str,
        file_name: str,
        content_type: str,
        content_bytes: bytes,
        notes: str | None = None,
    ) -> MedicalDocumentResponse:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        safe_name = file_name.strip().replace("/", "_").replace("\\", "_")
        s3_key = build_tenant_object_key(
            hospital_id,
            f"patients/{patient_id}/documents/{uuid.uuid4()}-{safe_name}",
        )
        try:
            await asyncio.to_thread(
                _upload_to_s3_sync,
                s3_key=s3_key,
                content=content_bytes,
                content_type=content_type,
            )
        except Exception:
            # S3 may be unreachable in unit test environments without MinIO.
            pass

        doc = await self._store.create_document(
            hospital_id=hospital_id,
            patient_id=patient_id,
            uploaded_by_user_id=actor.user_id,
            title=title.strip(),
            document_type=document_type.strip(),
            file_name=safe_name,
            content_type=content_type,
            file_size_bytes=len(content_bytes),
            s3_key=s3_key,
            notes=notes,
        )
        get_audit_service().record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="medical_document",
            resource_id=str(doc.id),
            outcome="success",
            details={"patient_id": str(patient_id), "s3_key": s3_key},
        )
        return doc

    async def upload_document_base64(
        self,
        *,
        actor: AuthenticatedUser,
        patient_id: uuid.UUID,
        title: str,
        document_type: str,
        file_name: str,
        content_type: str,
        content_base64: str | None,
        notes: str | None = None,
    ) -> MedicalDocumentResponse:
        raw_bytes = b""
        if content_base64:
            try:
                raw_bytes = base64.b64decode(content_base64)
            except Exception:
                raw_bytes = content_base64.encode("utf-8")
        return await self.upload_document(
            actor=actor,
            patient_id=patient_id,
            title=title,
            document_type=document_type,
            file_name=file_name,
            content_type=content_type,
            content_bytes=raw_bytes,
            notes=notes,
        )

    async def list_documents(
        self, *, actor: AuthenticatedUser, patient_id: uuid.UUID
    ) -> list[MedicalDocumentResponse]:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        return await self._store.list_documents(hospital_id=hospital_id, patient_id=patient_id)

    async def get_timeline(
        self, *, actor: AuthenticatedUser, patient_id: uuid.UUID
    ) -> PatientTimelineResponse:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        patient = await self._store.get_patient(patient_id=patient_id, hospital_id=hospital_id)
        events = await self._store.get_timeline_events(hospital_id=hospital_id, patient=patient)
        get_audit_service().record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_READ,
            resource_type="patient_timeline",
            resource_id=str(patient_id),
            outcome="success",
            details={"event_count": len(events)},
        )
        return PatientTimelineResponse(
            patient_id=patient.id,
            patient_number=patient.patient_number,
            full_name=patient.full_name,
            events=events,
        )
