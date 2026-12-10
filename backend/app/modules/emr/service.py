"""EMR service preserving immutable version history snapshots, prescriptions, and audit trails."""

import copy
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, AuditService, get_audit_service
from app.core.security import AuthenticatedUser, AuthorizationError, Permission, Role
from app.core.tenancy import TenantIsolationError, assert_resource_tenant
from app.modules.emr.models import MedicalRecord, MedicalRecordVersion, Prescription
from app.modules.emr.schemas import (
    EmrRecordCreateRequest,
    EmrRecordUpdateRequest,
    EmrRecordVersionResponse,
    PrescriptionCreateRequest,
    PrescriptionResponse,
)


def _deny_super_admin_phi(actor: AuthenticatedUser) -> None:
    if actor.role == Role.SUPER_ADMIN:
        raise AuthorizationError(
            "Super Admin governance is isolated from individual hospital patient PHI"
        )
    if actor.hospital_id is None:
        raise AuthorizationError("Operation requires a hospital-scoped tenant user")


class EmrStoreContract(Protocol):
    """Persistence contract for versioned EMR records and prescriptions."""

    async def add_version(
        self,
        *,
        hospital_id: str,
        author: AuthenticatedUser,
        payload: EmrRecordCreateRequest,
    ) -> EmrRecordVersionResponse: ...

    async def get_versions(
        self,
        *,
        record_id: uuid.UUID,
        hospital_id: str,
    ) -> list[EmrRecordVersionResponse]: ...

    async def list_latest_records(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID | None = None,
    ) -> list[EmrRecordVersionResponse]: ...

    async def create_prescription(
        self,
        *,
        hospital_id: str,
        author: AuthenticatedUser,
        payload: PrescriptionCreateRequest,
    ) -> PrescriptionResponse: ...

    async def list_prescriptions(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID | None = None,
    ) -> list[PrescriptionResponse]: ...


class EmrStore:
    """In-memory tenant-scoped versioned EMR store preserving immutable snapshots."""

    def __init__(self) -> None:
        self._records: dict[uuid.UUID, list[EmrRecordVersionResponse]] = {}
        self._prescriptions: list[PrescriptionResponse] = []

    def clear(self) -> None:
        self._records.clear()
        self._prescriptions.clear()

    async def add_version(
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
            treatment_plan=payload.treatment_plan,
            created_at=datetime.now(UTC),
        )
        self._records[record_id] = [*existing, entry]
        return entry

    async def get_versions(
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

    async def list_latest_records(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID | None = None,
    ) -> list[EmrRecordVersionResponse]:
        results: list[EmrRecordVersionResponse] = []
        for versions in self._records.values():
            latest = versions[-1]
            if latest.hospital_id != hospital_id:
                continue
            if patient_id is not None and latest.patient_id != patient_id:
                continue
            results.append(latest)
        return sorted(results, key=lambda r: r.created_at, reverse=True)

    async def create_prescription(
        self,
        *,
        hospital_id: str,
        author: AuthenticatedUser,
        payload: PrescriptionCreateRequest,
    ) -> PrescriptionResponse:
        rx = PrescriptionResponse(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            patient_id=payload.patient_id,
            record_id=payload.record_id,
            prescribed_by_user_id=author.user_id,
            medication_name=payload.medication_name.strip(),
            dosage=payload.dosage.strip(),
            frequency=payload.frequency.strip(),
            duration_days=payload.duration_days,
            instructions=payload.instructions.strip() if payload.instructions else None,
            status="active",
            created_at=datetime.now(UTC),
        )
        self._prescriptions.append(rx)
        return rx

    async def list_prescriptions(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID | None = None,
    ) -> list[PrescriptionResponse]:
        items = [
            rx
            for rx in self._prescriptions
            if rx.hospital_id == hospital_id
            and (patient_id is None or rx.patient_id == patient_id)
        ]
        return sorted(items, key=lambda rx: rx.created_at, reverse=True)


class SqlAlchemyEmrStore:
    """PostgreSQL-backed tenant-isolated versioned EMR and prescription store."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    @staticmethod
    def _serialize_version(ver: MedicalRecordVersion) -> EmrRecordVersionResponse:
        return EmrRecordVersionResponse(
            record_id=ver.record_id,
            version=ver.version,
            hospital_id=str(ver.hospital_id),
            patient_id=ver.patient_id,
            author_user_id=str(ver.author_user_id),
            author_role=ver.author_role,
            encounter_type=ver.encounter_type,
            chief_complaint=ver.chief_complaint,
            clinical_notes=ver.clinical_notes,
            vitals=dict(ver.vitals or {}),
            diagnosis_codes=list(ver.diagnosis_codes or []),
            treatment_plan=ver.treatment_plan,
            created_at=ver.created_at,
        )

    @staticmethod
    def _serialize_prescription(rx: Prescription) -> PrescriptionResponse:
        return PrescriptionResponse(
            id=rx.id,
            hospital_id=str(rx.hospital_id),
            patient_id=rx.patient_id,
            record_id=rx.record_id,
            prescribed_by_user_id=str(rx.prescribed_by_user_id),
            medication_name=rx.medication_name,
            dosage=rx.dosage,
            frequency=rx.frequency,
            duration_days=rx.duration_days,
            instructions=rx.instructions,
            status=rx.status,
            created_at=rx.created_at,
        )

    async def add_version(
        self,
        *,
        hospital_id: str,
        author: AuthenticatedUser,
        payload: EmrRecordCreateRequest,
    ) -> EmrRecordVersionResponse:
        hosp_uuid = uuid.UUID(str(hospital_id))
        author_uuid = uuid.UUID(str(author.user_id))
        record: MedicalRecord | None = None
        if payload.record_id is not None:
            record = await self._db.get(MedicalRecord, payload.record_id)
            if record is not None:
                assert_resource_tenant(
                    str(record.hospital_id), hospital_id, allow_super_admin=False
                )

        if record is None:
            record = MedicalRecord(
                id=payload.record_id or uuid.uuid4(),
                hospital_id=hosp_uuid,
                patient_id=payload.patient_id,
                encounter_type=payload.encounter_type,
                current_version=1,
                created_by_user_id=author_uuid,
            )
            self._db.add(record)
            await self._db.flush()
            version_num = 1
        else:
            version_num = record.current_version + 1
            record.current_version = version_num
            record.encounter_type = payload.encounter_type

        ver = MedicalRecordVersion(
            record_id=record.id,
            hospital_id=hosp_uuid,
            version=version_num,
            patient_id=payload.patient_id,
            author_user_id=author_uuid,
            author_role=author.role.value,
            encounter_type=payload.encounter_type,
            chief_complaint=payload.chief_complaint,
            clinical_notes=payload.clinical_notes,
            vitals=copy.deepcopy(payload.vitals),
            diagnosis_codes=list(payload.diagnosis_codes),
            treatment_plan=payload.treatment_plan,
        )
        self._db.add(ver)
        await self._db.commit()
        await self._db.refresh(ver)
        return self._serialize_version(ver)

    async def get_versions(
        self,
        *,
        record_id: uuid.UUID,
        hospital_id: str,
    ) -> list[EmrRecordVersionResponse]:
        record = await self._db.get(MedicalRecord, record_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="EMR record not found",
            )
        assert_resource_tenant(str(record.hospital_id), hospital_id, allow_super_admin=False)
        rows = (
            await self._db.scalars(
                select(MedicalRecordVersion)
                .where(MedicalRecordVersion.record_id == record_id)
                .order_by(MedicalRecordVersion.version.asc())
            )
        ).all()
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="EMR record not found",
            )
        return [self._serialize_version(r) for r in rows]

    async def list_latest_records(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID | None = None,
    ) -> list[EmrRecordVersionResponse]:
        hosp_uuid = uuid.UUID(str(hospital_id))
        stmt = select(MedicalRecord).where(MedicalRecord.hospital_id == hosp_uuid)
        if patient_id is not None:
            stmt = stmt.where(MedicalRecord.patient_id == patient_id)
        stmt = stmt.order_by(MedicalRecord.updated_at.desc())
        records = (await self._db.scalars(stmt)).all()
        results: list[EmrRecordVersionResponse] = []
        for rec in records:
            ver = await self._db.scalar(
                select(MedicalRecordVersion).where(
                    MedicalRecordVersion.record_id == rec.id,
                    MedicalRecordVersion.version == rec.current_version,
                )
            )
            if ver is not None:
                results.append(self._serialize_version(ver))
        return results

    async def create_prescription(
        self,
        *,
        hospital_id: str,
        author: AuthenticatedUser,
        payload: PrescriptionCreateRequest,
    ) -> PrescriptionResponse:
        rx = Prescription(
            hospital_id=uuid.UUID(str(hospital_id)),
            patient_id=payload.patient_id,
            record_id=payload.record_id,
            prescribed_by_user_id=uuid.UUID(str(author.user_id)),
            medication_name=payload.medication_name.strip(),
            dosage=payload.dosage.strip(),
            frequency=payload.frequency.strip(),
            duration_days=payload.duration_days,
            instructions=payload.instructions.strip() if payload.instructions else None,
            status="active",
        )
        self._db.add(rx)
        await self._db.commit()
        await self._db.refresh(rx)
        return self._serialize_prescription(rx)

    async def list_prescriptions(
        self,
        *,
        hospital_id: str,
        patient_id: uuid.UUID | None = None,
    ) -> list[PrescriptionResponse]:
        hosp_uuid = uuid.UUID(str(hospital_id))
        stmt = select(Prescription).where(Prescription.hospital_id == hosp_uuid)
        if patient_id is not None:
            stmt = stmt.where(Prescription.patient_id == patient_id)
        stmt = stmt.order_by(Prescription.created_at.desc())
        rows = (await self._db.scalars(stmt)).all()
        return [self._serialize_prescription(r) for r in rows]


_emr_store = EmrStore()


def get_emr_store() -> EmrStore:
    """Return the shared in-memory EMR store instance."""
    return _emr_store


class EmrService:
    """Service layer for tenant-isolated EMR records with immutable snapshots and audit trails."""

    def __init__(
        self,
        store: EmrStoreContract | None = None,
        audit_service: AuditService | None = None,
    ) -> None:
        self._store: EmrStoreContract = store or get_emr_store()
        self._audit = audit_service or get_audit_service()

    async def create_or_append_record(
        self,
        *,
        actor: AuthenticatedUser,
        payload: EmrRecordCreateRequest,
    ) -> EmrRecordVersionResponse:
        """Create a new EMR record or append a new immutable version snapshot."""
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        try:
            created = await self._store.add_version(
                hospital_id=hospital_id,
                author=actor,
                payload=payload,
            )
        except TenantIsolationError:
            self._audit.record(
                hospital_id=hospital_id,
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
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=action,
            resource_type="emr_record",
            resource_id=str(created.record_id),
            outcome="success",
            details=details,
        )
        return created

    async def update_record(
        self,
        *,
        actor: AuthenticatedUser,
        record_id: uuid.UUID,
        payload: EmrRecordUpdateRequest,
    ) -> EmrRecordVersionResponse:
        """Append a new immutable snapshot for an existing EMR record."""
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        try:
            existing = await self._store.get_versions(
                record_id=record_id,
                hospital_id=hospital_id,
            )
        except TenantIsolationError:
            self._audit.record(
                hospital_id=hospital_id,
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
            treatment_plan=payload.treatment_plan,
        )
        return await self.create_or_append_record(actor=actor, payload=append_payload)

    async def get_record_versions(
        self,
        *,
        actor: AuthenticatedUser,
        record_id: uuid.UUID,
    ) -> list[EmrRecordVersionResponse]:
        """Return all immutable version snapshots for an EMR record and record an audit read."""
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        can_read_clinical = Permission.MEDICAL_RECORDS_READ in actor.permissions
        can_read_own = Permission.OWN_RECORDS_READ in actor.permissions
        if not can_read_clinical and not can_read_own:
            self._audit.record(
                hospital_id=hospital_id,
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
            versions = await self._store.get_versions(
                record_id=record_id,
                hospital_id=hospital_id,
            )
        except TenantIsolationError:
            self._audit.record(
                hospital_id=hospital_id,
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
                hospital_id=hospital_id,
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
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_READ,
            resource_type="emr_record",
            resource_id=str(record_id),
            outcome="success",
            details={"version_count": len(versions)},
        )
        return versions

    async def list_records(
        self,
        *,
        actor: AuthenticatedUser,
        patient_id: uuid.UUID | None = None,
    ) -> list[EmrRecordVersionResponse]:
        _deny_super_admin_phi(actor)
        return await self._store.list_latest_records(
            hospital_id=str(actor.hospital_id),
            patient_id=patient_id,
        )

    async def create_prescription(
        self,
        *,
        actor: AuthenticatedUser,
        payload: PrescriptionCreateRequest,
    ) -> PrescriptionResponse:
        _deny_super_admin_phi(actor)
        hospital_id = str(actor.hospital_id)
        created = await self._store.create_prescription(
            hospital_id=hospital_id,
            author=actor,
            payload=payload,
        )
        self._audit.record(
            hospital_id=hospital_id,
            user_id=actor.user_id,
            user_role=actor.role.value,
            action=AuditAction.DATA_CREATE,
            resource_type="prescription",
            resource_id=str(created.id),
            outcome="success",
            details={"patient_id": str(created.patient_id)},
        )
        return created

    async def list_prescriptions(
        self,
        *,
        actor: AuthenticatedUser,
        patient_id: uuid.UUID | None = None,
    ) -> list[PrescriptionResponse]:
        _deny_super_admin_phi(actor)
        return await self._store.list_prescriptions(
            hospital_id=str(actor.hospital_id),
            patient_id=patient_id,
        )
