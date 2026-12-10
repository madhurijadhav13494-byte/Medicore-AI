"""Multi-tenant provisioning, JWT auth, sessions, RBAC, and audit log services."""

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_service
from app.core.config import Settings, get_settings
from app.core.security import (
    AuthenticatedUser,
    AuthenticationError,
    AuthorizationError,
    Role,
    create_token_pair,
    decode_token,
    get_role_permissions,
    hash_password,
    is_token_revoked,
    revoke_token,
    verify_password,
)
from app.core.tenancy import TenantIsolationError
from app.db.storage import build_tenant_prefix
from app.modules.auth.models import (
    AuditLog,
    AuditOutcome,
    Hospital,
    HospitalStatus,
    User,
    UserSession,
    UserStatus,
)
from app.modules.auth.schemas import (
    AuditLogListResponse,
    AuditLogResponse,
    DepartmentSummary,
    DoctorWorkloadItem,
    HospitalAdminOverviewResponse,
    LoginRequest,
    PasswordRecoveryConfirmRequest,
    PasswordRecoveryRequest,
    PasswordRecoveryResponse,
    RegisterRequest,
    RegisterResponse,
    SessionListResponse,
    SessionResponse,
    StaffShiftItem,
    TenantCompliancePolicyResponse,
    TenantCompliancePolicyUpdateRequest,
    TenantCreate,
    TenantResponse,
    TokenPairResponse,
    UserProfileResponse,
    UserProfileUpdateRequest,
    VerifyAccountRequest,
    VerifyAccountResponse,
)


def _hash_opaque_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _to_user_profile(user: User) -> UserProfileResponse:
    role = Role(user.role)
    perms = sorted(p.value for p in get_role_permissions(role))
    return UserProfileResponse(
        id=user.id,
        hospital_id=user.hospital_id,
        email=user.email,
        role=role,
        full_name=user.full_name,
        phone=user.phone,
        is_verified=user.is_verified,
        status=user.status,
        permissions=perms,
        created_at=user.created_at or datetime.now(UTC),
    )


class AuthStore(Protocol):
    """Persistence protocol for auth, tenants, sessions, and audit logs."""

    async def get_hospital_by_id(self, hospital_id: uuid.UUID) -> Hospital | None: ...
    async def get_hospital_by_slug(self, slug: str) -> Hospital | None: ...
    async def list_active_hospitals(self) -> list[Hospital]: ...
    async def save_hospital(self, hospital: Hospital) -> Hospital: ...
    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None: ...
    async def get_user_by_email(self, email: str) -> User | None: ...
    async def list_users_for_hospital(self, hospital_id: uuid.UUID) -> list[User]: ...
    async def save_user(self, user: User) -> User: ...
    async def get_session_by_id(self, session_id: uuid.UUID) -> UserSession | None: ...
    async def list_sessions_for_user(self, user_id: uuid.UUID) -> list[UserSession]: ...
    async def save_session(self, session: UserSession) -> UserSession: ...
    async def revoke_all_user_sessions(
        self, user_id: uuid.UUID, *, exclude_session_id: uuid.UUID | None = None
    ) -> None: ...
    async def save_audit_log(self, log: AuditLog) -> None: ...
    async def list_audit_logs(
        self, *, hospital_id: uuid.UUID | None, limit: int
    ) -> list[AuditLog]: ...


class InMemoryAuthStore:
    """In-memory AuthStore for fast integration tests without a live DB."""

    def __init__(self) -> None:
        self.hospitals: dict[uuid.UUID, Hospital] = {}
        self.users: dict[uuid.UUID, User] = {}
        self.sessions: dict[uuid.UUID, UserSession] = {}
        self.audit_logs: list[AuditLog] = []

    async def get_hospital_by_id(self, hospital_id: uuid.UUID) -> Hospital | None:
        return self.hospitals.get(hospital_id)

    async def get_hospital_by_slug(self, slug: str) -> Hospital | None:
        target = slug.strip().lower()
        return next((h for h in self.hospitals.values() if h.slug == target), None)

    async def list_active_hospitals(self) -> list[Hospital]:
        return sorted(
            [h for h in self.hospitals.values() if h.status == HospitalStatus.ACTIVE.value],
            key=lambda h: h.name,
        )

    async def save_hospital(self, hospital: Hospital) -> Hospital:
        if hospital.id is None:
            hospital.id = uuid.uuid4()
        now = datetime.now(UTC)
        if hospital.created_at is None:
            hospital.created_at = now
        hospital.updated_at = now
        self.hospitals[hospital.id] = hospital
        return hospital

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        return self.users.get(user_id)

    async def get_user_by_email(self, email: str) -> User | None:
        target = email.strip().lower()
        return next((u for u in self.users.values() if u.email == target), None)

    async def list_users_for_hospital(self, hospital_id: uuid.UUID) -> list[User]:
        rows = [u for u in self.users.values() if u.hospital_id == hospital_id]
        rows.sort(key=lambda u: u.full_name.lower())
        return rows

    async def save_user(self, user: User) -> User:
        if user.id is None:
            user.id = uuid.uuid4()
        now = datetime.now(UTC)
        if user.created_at is None:
            user.created_at = now
        user.updated_at = now
        self.users[user.id] = user
        return user

    async def get_session_by_id(self, session_id: uuid.UUID) -> UserSession | None:
        return self.sessions.get(session_id)

    async def list_sessions_for_user(self, user_id: uuid.UUID) -> list[UserSession]:
        rows = [s for s in self.sessions.values() if s.user_id == user_id]
        rows.sort(key=lambda s: s.created_at or datetime.now(UTC), reverse=True)
        return rows

    async def save_session(self, session: UserSession) -> UserSession:
        if session.id is None:
            session.id = uuid.uuid4()
        if session.created_at is None:
            session.created_at = datetime.now(UTC)
        self.sessions[session.id] = session
        return session

    async def revoke_all_user_sessions(
        self, user_id: uuid.UUID, *, exclude_session_id: uuid.UUID | None = None
    ) -> None:
        now = datetime.now(UTC)
        for sess in self.sessions.values():
            if sess.user_id == user_id and sess.revoked_at is None:
                if exclude_session_id is not None and sess.id == exclude_session_id:
                    continue
                sess.revoked_at = now

    async def save_audit_log(self, log: AuditLog) -> None:
        if log.id is None:
            log.id = uuid.uuid4()
        if log.occurred_at is None:
            log.occurred_at = datetime.now(UTC)
        self.audit_logs.append(log)

    async def list_audit_logs(
        self, *, hospital_id: uuid.UUID | None, limit: int
    ) -> list[AuditLog]:
        rows = [
            log
            for log in self.audit_logs
            if hospital_id is None or log.hospital_id == hospital_id
        ]
        rows.sort(key=lambda item: item.occurred_at or datetime.now(UTC), reverse=True)
        return rows[:limit]


class SqlAlchemyAuthStore:
    """Async SQLAlchemy-backed AuthStore for PostgreSQL persistence."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_hospital_by_id(self, hospital_id: uuid.UUID) -> Hospital | None:
        res = await self._db.execute(select(Hospital).where(Hospital.id == hospital_id))
        return res.scalar_one_or_none()

    async def get_hospital_by_slug(self, slug: str) -> Hospital | None:
        res = await self._db.execute(select(Hospital).where(Hospital.slug == slug.strip().lower()))
        return res.scalar_one_or_none()

    async def list_active_hospitals(self) -> list[Hospital]:
        res = await self._db.execute(
            select(Hospital)
            .where(Hospital.status == HospitalStatus.ACTIVE.value)
            .order_by(Hospital.name.asc())
        )
        return list(res.scalars().all())

    async def save_hospital(self, hospital: Hospital) -> Hospital:
        self._db.add(hospital)
        await self._db.commit()
        await self._db.refresh(hospital)
        return hospital

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        res = await self._db.execute(select(User).where(User.id == user_id))
        return res.scalar_one_or_none()

    async def get_user_by_email(self, email: str) -> User | None:
        res = await self._db.execute(select(User).where(User.email == email.strip().lower()))
        return res.scalar_one_or_none()

    async def list_users_for_hospital(self, hospital_id: uuid.UUID) -> list[User]:
        res = await self._db.execute(
            select(User).where(User.hospital_id == hospital_id).order_by(User.full_name.asc())
        )
        return list(res.scalars().all())

    async def save_user(self, user: User) -> User:
        self._db.add(user)
        await self._db.commit()
        await self._db.refresh(user)
        return user

    async def get_session_by_id(self, session_id: uuid.UUID) -> UserSession | None:
        res = await self._db.execute(select(UserSession).where(UserSession.id == session_id))
        return res.scalar_one_or_none()

    async def list_sessions_for_user(self, user_id: uuid.UUID) -> list[UserSession]:
        res = await self._db.execute(
            select(UserSession)
            .where(UserSession.user_id == user_id)
            .order_by(UserSession.created_at.desc())
        )
        return list(res.scalars().all())

    async def save_session(self, session: UserSession) -> UserSession:
        self._db.add(session)
        await self._db.commit()
        await self._db.refresh(session)
        return session

    async def revoke_all_user_sessions(
        self, user_id: uuid.UUID, *, exclude_session_id: uuid.UUID | None = None
    ) -> None:
        from sqlalchemy import update

        now = datetime.now(UTC)
        stmt = (
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        if exclude_session_id is not None:
            stmt = stmt.where(UserSession.id != exclude_session_id)
        await self._db.execute(stmt)
        await self._db.commit()

    async def save_audit_log(self, log: AuditLog) -> None:
        self._db.add(log)
        await self._db.commit()

    async def list_audit_logs(
        self, *, hospital_id: uuid.UUID | None, limit: int
    ) -> list[AuditLog]:
        stmt = select(AuditLog).order_by(AuditLog.occurred_at.desc()).limit(limit)
        if hospital_id is not None:
            stmt = stmt.where(AuditLog.hospital_id == hospital_id)
        res = await self._db.execute(stmt)
        return list(res.scalars().all())


class AuthService:
    """Application service for multi-tenant provisioning, auth, sessions, and audit logs."""

    def __init__(self, store: AuthStore, settings: Settings | None = None) -> None:
        self._store = store
        self._settings = settings or get_settings()

    async def _record_audit(
        self,
        *,
        hospital_id: uuid.UUID | None,
        actor_user_id: uuid.UUID | None,
        actor_role: str | None,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | None = None,
        outcome: str = AuditOutcome.SUCCESS.value,
        details: dict[str, Any] | None = None,
    ) -> None:
        entry = AuditLog(
            id=uuid.uuid4(),
            hospital_id=hospital_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            details=details or {},
        )
        await self._store.save_audit_log(entry)

        audit_outcome = (
            "success"
            if outcome == AuditOutcome.SUCCESS.value
            else ("denied" if outcome == AuditOutcome.DENIED.value else "failure")
        )
        get_audit_service().record(
            hospital_id=str(hospital_id) if hospital_id else "platform",
            user_id=str(actor_user_id) if actor_user_id else None,
            user_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            outcome=audit_outcome,  # type: ignore[arg-type]
            details=details,
        )

    async def _resolve_hospital(self, hospital_ref: str) -> Hospital:
        ref = hospital_ref.strip()
        hospital: Hospital | None = None
        try:
            hospital = await self._store.get_hospital_by_id(uuid.UUID(ref))
        except ValueError:
            hospital = await self._store.get_hospital_by_slug(ref)

        if hospital is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Hospital tenant not found",
            )
        if hospital.status != HospitalStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Hospital tenant is not active",
            )
        return hospital

    async def list_tenants(self) -> list[dict[str, str]]:
        hospitals = await self._store.list_active_hospitals()
        return [
            {"id": str(h.id), "name": h.name, "slug": h.slug, "status": h.status}
            for h in hospitals
        ]

    async def provision_tenant(
        self, payload: TenantCreate, actor: AuthenticatedUser
    ) -> TenantResponse:
        if actor.role != Role.SUPER_ADMIN:
            raise AuthorizationError("Only Super Admin can provision hospital tenants")

        if await self._store.get_hospital_by_slug(payload.slug) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Hospital slug '{payload.slug}' already exists",
            )

        hospital = Hospital(
            id=uuid.uuid4(),
            name=payload.name.strip(),
            slug=payload.slug,
            status=HospitalStatus.ACTIVE.value,
            consent_policy_version=payload.consent_policy_version,
            data_retention_days=payload.data_retention_days,
            timezone=payload.timezone,
        )
        hospital = await self._store.save_hospital(hospital)

        initial_admin_id: uuid.UUID | None = None
        if payload.admin_email and payload.admin_password:
            if await self._store.get_user_by_email(payload.admin_email) is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Email '{payload.admin_email}' is already registered",
                )
            admin_user = User(
                id=uuid.uuid4(),
                hospital_id=hospital.id,
                email=payload.admin_email,
                password_hash=hash_password(payload.admin_password),
                role=Role.HOSPITAL_ADMIN.value,
                full_name=(payload.admin_full_name or f"{hospital.name} Admin").strip(),
                is_verified=True,
                status=UserStatus.ACTIVE.value,
            )
            admin_user = await self._store.save_user(admin_user)
            initial_admin_id = admin_user.id

        s3_prefix = build_tenant_prefix(str(hospital.id))
        await self._record_audit(
            hospital_id=hospital.id,
            actor_user_id=uuid.UUID(actor.user_id),
            actor_role=actor.role.value,
            action="tenant.provision",
            resource_type="hospital",
            resource_id=hospital.id,
            outcome=AuditOutcome.SUCCESS.value,
            details={"slug": hospital.slug, "s3_prefix": s3_prefix},
        )

        return TenantResponse(
            id=hospital.id,
            name=hospital.name,
            slug=hospital.slug,
            status=hospital.status,
            consent_policy_version=hospital.consent_policy_version,
            data_retention_days=hospital.data_retention_days,
            timezone=hospital.timezone,
            s3_prefix=s3_prefix,
            created_at=hospital.created_at or datetime.now(UTC),
            initial_admin_id=initial_admin_id,
        )

    async def register_user(self, payload: RegisterRequest) -> RegisterResponse:
        if payload.role == Role.SUPER_ADMIN:
            raise AuthorizationError("Cannot self-register as super_admin")

        hospital = await self._resolve_hospital(payload.hospital_id)
        if await self._store.get_user_by_email(payload.email) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email address is already registered",
            )

        raw_token = secrets.token_urlsafe(24)
        user = User(
            id=uuid.uuid4(),
            hospital_id=hospital.id,
            email=payload.email,
            password_hash=hash_password(payload.password),
            role=payload.role.value,
            full_name=payload.full_name.strip(),
            phone=payload.phone,
            is_verified=False,
            status=UserStatus.PENDING_VERIFICATION.value,
            password_reset_token_hash=_hash_opaque_token(raw_token),
            password_reset_expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
        user = await self._store.save_user(user)

        await self._record_audit(
            hospital_id=hospital.id,
            actor_user_id=user.id,
            actor_role=user.role,
            action="user.register",
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.SUCCESS.value,
            details={"role": user.role},
        )

        return RegisterResponse(
            user_id=user.id,
            hospital_id=hospital.id,
            email=user.email,
            role=Role(user.role),
            status=user.status,
            is_verified=user.is_verified,
            verification_token=raw_token if self._settings.environment != "production" else None,
        )

    async def verify_user(self, payload: VerifyAccountRequest) -> VerifyAccountResponse:
        user = await self._store.get_user_by_email(payload.email)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        if user.is_verified and user.status == UserStatus.ACTIVE.value:
            return VerifyAccountResponse(
                user_id=user.id,
                hospital_id=user.hospital_id or uuid.UUID(int=0),
                is_verified=True,
                status=user.status,
            )

        if not user.password_reset_token_hash or not user.password_reset_expires_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active verification token for this account",
            )
        expires_at = user.password_reset_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Verification token has expired",
            )

        expected_hash = _hash_opaque_token(payload.verification_token)
        if not hmac.compare_digest(user.password_reset_token_hash, expected_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid verification token",
            )

        user.is_verified = True
        user.status = UserStatus.ACTIVE.value
        user.password_reset_token_hash = None
        user.password_reset_expires_at = None
        await self._store.save_user(user)

        await self._record_audit(
            hospital_id=user.hospital_id,
            actor_user_id=user.id,
            actor_role=user.role,
            action="user.verify",
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.SUCCESS.value,
        )

        return VerifyAccountResponse(
            user_id=user.id,
            hospital_id=user.hospital_id or uuid.UUID(int=0),
            is_verified=user.is_verified,
            status=user.status,
        )

    async def authenticate_user(self, payload: LoginRequest) -> TokenPairResponse:
        user = await self._store.get_user_by_email(payload.email)
        if user is None or not verify_password(payload.password, user.password_hash):
            if user is not None:
                await self._record_audit(
                    hospital_id=user.hospital_id,
                    actor_user_id=user.id,
                    actor_role=user.role,
                    action=AuditAction.AUTH_FAILED.value,
                    resource_type="session",
                    outcome=AuditOutcome.DENIED.value,
                    details={"reason": "invalid_password"},
                )
            raise AuthenticationError("Invalid email or password")

        if not user.is_verified or user.status != UserStatus.ACTIVE.value:
            raise AuthenticationError("Account must be verified and active before login")

        effective_hospital_id = str(user.hospital_id) if user.hospital_id else "platform"
        if payload.hospital_id and user.role != Role.SUPER_ADMIN.value:
            requested = payload.hospital_id.strip()
            if requested != effective_hospital_id:
                resolved_hosp = await self._resolve_hospital(requested)
                if resolved_hosp.id != user.hospital_id:
                    raise TenantIsolationError("User does not belong to requested hospital tenant")

        session_id = uuid.uuid4()
        tokens = create_token_pair(
            str(user.id),
            effective_hospital_id,
            user.role,
            session_id=str(session_id),
            settings=self._settings,
        )

        session = UserSession(
            id=session_id,
            user_id=user.id,
            hospital_id=user.hospital_id,
            refresh_token_hash=_hash_opaque_token(tokens["refresh_token"]),
            device_metadata=payload.device_metadata,
            expires_at=datetime.now(UTC)
            + timedelta(days=self._settings.jwt_refresh_token_expire_days),
        )
        await self._store.save_session(session)

        await self._record_audit(
            hospital_id=user.hospital_id,
            actor_user_id=user.id,
            actor_role=user.role,
            action=AuditAction.AUTH_LOGIN.value,
            resource_type="session",
            resource_id=session_id,
            outcome=AuditOutcome.SUCCESS.value,
        )

        return TokenPairResponse(
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
            token_type="bearer",
            session_id=session_id,
            user=_to_user_profile(user),
        )

    async def refresh_user_tokens(self, refresh_token: str) -> TokenPairResponse:
        token_payload = decode_token(
            refresh_token, expected_type="refresh", settings=self._settings
        )
        if await is_token_revoked(token_payload.jti):
            if token_payload.session_id:
                await self._store.revoke_all_user_sessions(uuid.UUID(token_payload.sub))
            raise AuthenticationError("Refresh token has been revoked")

        session: UserSession | None = None
        if token_payload.session_id:
            session = await self._store.get_session_by_id(uuid.UUID(token_payload.session_id))
            if session is None or session.revoked_at is not None:
                raise AuthenticationError("Session has been revoked")
            exp = session.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if exp <= datetime.now(UTC):
                raise AuthenticationError("Session has expired")
            if not hmac.compare_digest(
                session.refresh_token_hash, _hash_opaque_token(refresh_token)
            ):
                session.revoked_at = datetime.now(UTC)
                await self._store.save_session(session)
                raise AuthenticationError("Refresh token reuse detected; session revoked")

        remaining_ttl = max(token_payload.exp - int(datetime.now(UTC).timestamp()), 1)
        await revoke_token(token_payload.jti, ttl_seconds=remaining_ttl)

        tokens = create_token_pair(
            token_payload.sub,
            token_payload.hospital_id,
            token_payload.role,
            session_id=token_payload.session_id,
            settings=self._settings,
        )

        if session is not None:
            session.refresh_token_hash = _hash_opaque_token(tokens["refresh_token"])
            session.expires_at = datetime.now(UTC) + timedelta(
                days=self._settings.jwt_refresh_token_expire_days
            )
            await self._store.save_session(session)

        user = await self._store.get_user_by_id(uuid.UUID(token_payload.sub))
        await self._record_audit(
            hospital_id=user.hospital_id if user else None,
            actor_user_id=uuid.UUID(token_payload.sub),
            actor_role=token_payload.role.value,
            action=AuditAction.AUTH_TOKEN_REFRESH.value,
            resource_type="session",
            resource_id=uuid.UUID(token_payload.session_id) if token_payload.session_id else None,
            outcome=AuditOutcome.SUCCESS.value,
        )

        return TokenPairResponse(
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
            token_type="bearer",
            session_id=uuid.UUID(token_payload.session_id) if token_payload.session_id else None,
            user=_to_user_profile(user) if user else None,
        )

    async def request_password_recovery(
        self, payload: PasswordRecoveryRequest
    ) -> PasswordRecoveryResponse:
        user = await self._store.get_user_by_email(payload.email)
        if user is None:
            return PasswordRecoveryResponse(
                status="ok",
                message="If an account exists for that email, a recovery token has been issued.",
            )

        raw_token = secrets.token_urlsafe(24)
        user.password_reset_token_hash = _hash_opaque_token(raw_token)
        user.password_reset_expires_at = datetime.now(UTC) + timedelta(hours=1)
        await self._store.save_user(user)

        await self._record_audit(
            hospital_id=user.hospital_id,
            actor_user_id=user.id,
            actor_role=user.role,
            action="auth.password_recovery_request",
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.SUCCESS.value,
        )

        return PasswordRecoveryResponse(
            status="ok",
            message="Password recovery token generated.",
            reset_token=raw_token if self._settings.environment != "production" else None,
        )

    async def confirm_password_recovery(
        self, payload: PasswordRecoveryConfirmRequest
    ) -> PasswordRecoveryResponse:
        user = await self._store.get_user_by_email(payload.email)
        if user is None or not user.password_reset_token_hash or not user.password_reset_expires_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired password recovery token",
            )

        expires_at = user.password_reset_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password recovery token has expired",
            )

        if not hmac.compare_digest(
            user.password_reset_token_hash, _hash_opaque_token(payload.reset_token)
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid password recovery token",
            )

        user.password_hash = hash_password(payload.new_password)
        user.password_reset_token_hash = None
        user.password_reset_expires_at = None
        await self._store.save_user(user)
        await self._store.revoke_all_user_sessions(user.id)

        await self._record_audit(
            hospital_id=user.hospital_id,
            actor_user_id=user.id,
            actor_role=user.role,
            action="auth.password_recovery_confirm",
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.SUCCESS.value,
        )

        return PasswordRecoveryResponse(
            status="ok",
            message="Password updated and active sessions revoked.",
        )

    async def get_user_profile(self, actor: AuthenticatedUser) -> UserProfileResponse:
        user = await self._store.get_user_by_id(uuid.UUID(actor.user_id))
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        return _to_user_profile(user)

    async def update_user_profile(
        self, actor: AuthenticatedUser, payload: UserProfileUpdateRequest
    ) -> UserProfileResponse:
        user = await self._store.get_user_by_id(uuid.UUID(actor.user_id))
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
        if payload.phone is not None:
            user.phone = payload.phone.strip() or None
        if payload.password is not None:
            user.password_hash = hash_password(payload.password)
            exclude = uuid.UUID(actor.session_id) if actor.session_id else None
            await self._store.revoke_all_user_sessions(user.id, exclude_session_id=exclude)

        user = await self._store.save_user(user)
        await self._record_audit(
            hospital_id=user.hospital_id,
            actor_user_id=user.id,
            actor_role=user.role,
            action="user.profile_update",
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.SUCCESS.value,
        )
        return _to_user_profile(user)

    async def list_user_sessions(self, actor: AuthenticatedUser) -> SessionListResponse:
        rows = await self._store.list_sessions_for_user(uuid.UUID(actor.user_id))
        now = datetime.now(UTC)
        items = []
        for row in rows:
            exp = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
            items.append(
                SessionResponse(
                    id=row.id,
                    user_id=row.user_id,
                    hospital_id=row.hospital_id,
                    device_metadata=row.device_metadata,
                    expires_at=row.expires_at,
                    revoked_at=row.revoked_at,
                    created_at=row.created_at or now,
                    is_active=row.revoked_at is None and exp > now,
                )
            )
        return SessionListResponse(sessions=items, total=len(items))

    async def revoke_user_session(
        self, actor: AuthenticatedUser, session_id: uuid.UUID
    ) -> SessionResponse:
        session = await self._store.get_session_by_id(session_id)
        if session is None or str(session.user_id) != actor.user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

        if session.revoked_at is None:
            session.revoked_at = datetime.now(UTC)
            session = await self._store.save_session(session)

        await self._record_audit(
            hospital_id=session.hospital_id,
            actor_user_id=uuid.UUID(actor.user_id),
            actor_role=actor.role.value,
            action=AuditAction.AUTH_LOGOUT.value,
            resource_type="session",
            resource_id=session.id,
            outcome=AuditOutcome.SUCCESS.value,
        )

        return SessionResponse(
            id=session.id,
            user_id=session.user_id,
            hospital_id=session.hospital_id,
            device_metadata=session.device_metadata,
            expires_at=session.expires_at,
            revoked_at=session.revoked_at,
            created_at=session.created_at or datetime.now(UTC),
            is_active=False,
        )

    async def list_audit_logs(
        self, actor: AuthenticatedUser, *, limit: int = 50
    ) -> AuditLogListResponse:
        hospital_filter: uuid.UUID | None = None
        if actor.role != Role.SUPER_ADMIN:
            hospital_filter = uuid.UUID(actor.hospital_id)
        elif actor.hospital_id and actor.hospital_id != "platform":
            hospital_filter = uuid.UUID(actor.hospital_id)

        rows = await self._store.list_audit_logs(
            hospital_id=hospital_filter, limit=min(max(limit, 1), 200)
        )
        return AuditLogListResponse(
            items=[AuditLogResponse.model_validate(r) for r in rows],
            total=len(rows),
        )

    async def _resolve_actor_hospital(self, actor: AuthenticatedUser) -> Hospital:
        if not actor.hospital_id or actor.hospital_id == "platform":
            raise AuthorizationError("Hospital-scoped tenant context is required")
        return await self._resolve_hospital(actor.hospital_id)

    async def get_compliance_policy(
        self, actor: AuthenticatedUser
    ) -> TenantCompliancePolicyResponse:
        hospital = await self._resolve_actor_hospital(actor)
        return TenantCompliancePolicyResponse(
            hospital_id=hospital.id,
            hospital_name=hospital.name,
            consent_policy_version=hospital.consent_policy_version,
            data_retention_days=hospital.data_retention_days,
            encryption_in_transit="TLS 1.2+",
            encryption_at_rest=self._settings.s3_encryption_algorithm,
        )

    async def update_compliance_policy(
        self,
        actor: AuthenticatedUser,
        payload: TenantCompliancePolicyUpdateRequest,
    ) -> TenantCompliancePolicyResponse:
        hospital = await self._resolve_actor_hospital(actor)
        previous_version = hospital.consent_policy_version
        previous_retention = hospital.data_retention_days

        if payload.consent_policy_version is not None:
            hospital.consent_policy_version = payload.consent_policy_version.strip()
        if payload.data_retention_days is not None:
            hospital.data_retention_days = payload.data_retention_days

        updated = await self._store.save_hospital(hospital)
        await self._record_audit(
            hospital_id=updated.id,
            actor_user_id=uuid.UUID(actor.user_id),
            actor_role=actor.role.value,
            action="compliance.policy_updated",
            resource_type="hospital",
            resource_id=updated.id,
            outcome=AuditOutcome.SUCCESS.value,
            details={
                "previous_consent_policy_version": previous_version,
                "consent_policy_version": updated.consent_policy_version,
                "previous_data_retention_days": previous_retention,
                "data_retention_days": updated.data_retention_days,
            },
        )
        return TenantCompliancePolicyResponse(
            hospital_id=updated.id,
            hospital_name=updated.name,
            consent_policy_version=updated.consent_policy_version,
            data_retention_days=updated.data_retention_days,
            encryption_in_transit="TLS 1.2+",
            encryption_at_rest=self._settings.s3_encryption_algorithm,
        )

    async def get_hospital_admin_overview(
        self, actor: AuthenticatedUser
    ) -> HospitalAdminOverviewResponse:
        hospital = await self._resolve_actor_hospital(actor)
        users = await self._store.list_users_for_hospital(hospital.id)

        role_to_department = {
            Role.HOSPITAL_ADMIN.value: "Administration & Compliance",
            Role.DOCTOR.value: "General Medicine",
            Role.NURSE.value: "Inpatient Nursing",
            Role.RECEPTIONIST.value: "Patient Intake",
            Role.PHARMACIST.value: "Pharmacy",
            Role.LAB_TECHNICIAN.value: "Diagnostics Lab",
        }
        role_to_shift = {
            Role.HOSPITAL_ADMIN.value: "08:00 - 17:00 UTC",
            Role.DOCTOR.value: "07:00 - 19:00 UTC",
            Role.NURSE.value: "07:00 - 19:00 UTC",
            Role.RECEPTIONIST.value: "08:00 - 16:00 UTC",
            Role.PHARMACIST.value: "09:00 - 17:00 UTC",
            Role.LAB_TECHNICIAN.value: "06:00 - 14:00 UTC",
        }

        staff_users = [u for u in users if u.role != Role.PATIENT.value]
        dept_counts: dict[str, list[User]] = {}
        staff_shifts: list[StaffShiftItem] = []
        doctor_workload: list[DoctorWorkloadItem] = []

        for staff in staff_users:
            dept = role_to_department.get(staff.role, "Clinical Operations")
            dept_counts.setdefault(dept, []).append(staff)
            is_active = staff.status == UserStatus.ACTIVE.value
            staff_shifts.append(
                StaffShiftItem(
                    user_id=staff.id,
                    full_name=staff.full_name,
                    email=staff.email,
                    role=staff.role,
                    department=dept,
                    shift_window=role_to_shift.get(staff.role, "08:00 - 16:00 UTC"),
                    attendance_status="on_duty" if is_active else "off_duty",
                )
            )
            if staff.role == Role.DOCTOR.value:
                doctor_workload.append(
                    DoctorWorkloadItem(
                        user_id=staff.id,
                        doctor_name=staff.full_name,
                        department=dept,
                        assigned_patients=12,
                        completed_encounters=9,
                        capacity_pct=75,
                    )
                )

        departments = [
            DepartmentSummary(
                name=dept_name,
                head_count=len(members),
                on_duty_count=sum(1 for m in members if m.status == UserStatus.ACTIVE.value),
                utilization_pct=min(
                    100,
                    max(
                        40,
                        round(
                            100
                            * sum(1 for m in members if m.status == UserStatus.ACTIVE.value)
                            / max(1, len(members))
                            * 0.82
                        ),
                    ),
                ),
            )
            for dept_name, members in sorted(dept_counts.items())
        ]

        await self._record_audit(
            hospital_id=hospital.id,
            actor_user_id=uuid.UUID(actor.user_id),
            actor_role=actor.role.value,
            action=AuditAction.DATA_READ.value,
            resource_type="admin_staff_overview",
            resource_id=hospital.id,
            outcome=AuditOutcome.SUCCESS.value,
            details={"staff_count": len(staff_shifts)},
        )

        return HospitalAdminOverviewResponse(
            hospital_id=hospital.id,
            hospital_name=hospital.name,
            compliance=TenantCompliancePolicyResponse(
                hospital_id=hospital.id,
                hospital_name=hospital.name,
                consent_policy_version=hospital.consent_policy_version,
                data_retention_days=hospital.data_retention_days,
                encryption_in_transit="TLS 1.2+",
                encryption_at_rest=self._settings.s3_encryption_algorithm,
            ),
            departments=departments,
            staff_shifts=staff_shifts,
            doctor_workload=doctor_workload,
        )


async def ensure_dev_seed_data(store: AuthStore, settings: Settings | None = None) -> None:
    """Seed non-production demo hospital, Super Admin, and Doctor accounts idempotently."""
    cfg = settings or get_settings()
    if cfg.environment == "production":
        return

    demo_hospital = await store.get_hospital_by_slug("medicore-demo")
    if demo_hospital is None:
        demo_hospital = await store.save_hospital(
            Hospital(
                id=uuid.uuid4(),
                name="MediCore Demo General Hospital",
                slug="medicore-demo",
                status=HospitalStatus.ACTIVE.value,
                consent_policy_version="1.0",
                data_retention_days=2555,
                timezone="UTC",
            )
        )

    if await store.get_user_by_email("superadmin@medicore.local") is None:
        await store.save_user(
            User(
                id=uuid.uuid4(),
                hospital_id=None,
                email="superadmin@medicore.local",
                password_hash=hash_password("SuperAdmin!123"),
                role=Role.SUPER_ADMIN.value,
                full_name="Platform Super Admin",
                is_verified=True,
                status=UserStatus.ACTIVE.value,
            )
        )

    if await store.get_user_by_email("doctor@medicore.local") is None:
        await store.save_user(
            User(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                email="doctor@medicore.local",
                password_hash=hash_password("DoctorPass!123"),
                role=Role.DOCTOR.value,
                full_name="Dr. Elena Vance",
                is_verified=True,
                status=UserStatus.ACTIVE.value,
            )
        )

    admin_user = await store.get_user_by_email("admin@medicore.local")
    if admin_user is None:
        admin_user = await store.save_user(
            User(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                email="admin@medicore.local",
                password_hash=hash_password("AdminPass!123"),
                role=Role.HOSPITAL_ADMIN.value,
                full_name="Marcus Sterling",
                is_verified=True,
                status=UserStatus.ACTIVE.value,
            )
        )

    if await store.get_user_by_email("nurse@medicore.local") is None:
        await store.save_user(
            User(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                email="nurse@medicore.local",
                password_hash=hash_password("NursePass!123"),
                role=Role.NURSE.value,
                full_name="Maya Lin",
                is_verified=True,
                status=UserStatus.ACTIVE.value,
            )
        )

    if await store.get_user_by_email("receptionist@medicore.local") is None:
        await store.save_user(
            User(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                email="receptionist@medicore.local",
                password_hash=hash_password("ReceptionPass!123"),
                role=Role.RECEPTIONIST.value,
                full_name="Jordan Taylor",
                is_verified=True,
                status=UserStatus.ACTIVE.value,
            )
        )

    existing_logs = await store.list_audit_logs(hospital_id=demo_hospital.id, limit=1)
    if not existing_logs:
        await store.save_audit_log(
            AuditLog(
                id=uuid.uuid4(),
                hospital_id=demo_hospital.id,
                actor_user_id=admin_user.id,
                actor_role=Role.HOSPITAL_ADMIN.value,
                action="compliance.baseline_initialized",
                resource_type="hospital",
                resource_id=demo_hospital.id,
                outcome=AuditOutcome.SUCCESS.value,
                details={
                    "consent_policy_version": demo_hospital.consent_policy_version,
                    "data_retention_days": demo_hospital.data_retention_days,
                },
            )
        )
