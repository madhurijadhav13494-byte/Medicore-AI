"""FastAPI routes for tenant provisioning, authentication, sessions, profile, and audit logs."""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    AuthenticatedUser,
    Permission,
    Role,
    get_current_user,
    require_permissions,
    require_roles,
)
from app.db.session import get_db
from app.modules.auth.schemas import (
    AuditLogListResponse,
    HospitalAdminOverviewResponse,
    LoginRequest,
    PasswordRecoveryConfirmRequest,
    PasswordRecoveryRequest,
    PasswordRecoveryResponse,
    RefreshTokenRequest,
    RegisterRequest,
    RegisterResponse,
    SessionListResponse,
    SessionResponse,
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
from app.modules.auth.service import AuthService, SqlAlchemyAuthStore

router = APIRouter(tags=["Auth & Tenancy"])


def get_auth_service(db: AsyncSession = Depends(get_db)) -> AuthService:  # noqa: B008
    """Provide an AuthService bound to the active database session."""
    return AuthService(SqlAlchemyAuthStore(db))


@router.post(
    "/tenants",
    response_model=TenantResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Provision an isolated hospital tenant (Super Admin only)",
)
async def create_tenant(
    payload: TenantCreate,
    actor: AuthenticatedUser = Depends(require_roles(Role.SUPER_ADMIN)),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> TenantResponse:
    return await service.provision_tenant(payload, actor)


@router.get(
    "/tenants",
    summary="List active hospital tenant slugs for login/registration selection",
)
async def list_tenants(
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> list[dict[str, str]]:
    return await service.list_tenants()


@router.post(
    "/auth/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account within a hospital tenant",
)
async def register(
    payload: RegisterRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> RegisterResponse:
    return await service.register_user(payload)


@router.post(
    "/auth/verify",
    response_model=VerifyAccountResponse,
    summary="Verify and activate a registered user account",
)
async def verify(
    payload: VerifyAccountRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> VerifyAccountResponse:
    return await service.verify_user(payload)


@router.post(
    "/auth/login",
    response_model=TokenPairResponse,
    summary="Authenticate user and issue JWT access + refresh tokens",
)
async def login(
    payload: LoginRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> TokenPairResponse:
    return await service.authenticate_user(payload)


@router.post(
    "/auth/refresh",
    response_model=TokenPairResponse,
    summary="Rotate refresh token and issue a fresh JWT token pair",
)
async def refresh(
    payload: RefreshTokenRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> TokenPairResponse:
    return await service.refresh_user_tokens(payload.refresh_token)


@router.post(
    "/auth/password-recovery/request",
    response_model=PasswordRecoveryResponse,
    summary="Request a password recovery token",
)
async def password_recovery_request(
    payload: PasswordRecoveryRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> PasswordRecoveryResponse:
    return await service.request_password_recovery(payload)


@router.post(
    "/auth/password-recovery",
    response_model=PasswordRecoveryResponse,
    summary="Request a password recovery token (alias)",
)
async def password_recovery_alias(
    payload: PasswordRecoveryRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> PasswordRecoveryResponse:
    return await service.request_password_recovery(payload)


@router.post(
    "/auth/password-recovery/confirm",
    response_model=PasswordRecoveryResponse,
    summary="Confirm password recovery and revoke active sessions",
)
async def password_recovery_confirm(
    payload: PasswordRecoveryConfirmRequest,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> PasswordRecoveryResponse:
    return await service.confirm_password_recovery(payload)


@router.get(
    "/auth/sessions",
    response_model=SessionListResponse,
    summary="List authentication sessions for the current user",
)
async def list_sessions(
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> SessionListResponse:
    return await service.list_user_sessions(actor)


@router.delete(
    "/auth/sessions/{session_id}",
    response_model=SessionResponse,
    summary="Revoke a specific authentication session",
)
async def revoke_session(
    session_id: uuid.UUID,
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> SessionResponse:
    return await service.revoke_user_session(actor, session_id)


@router.get(
    "/users/me",
    response_model=UserProfileResponse,
    summary="Get the authenticated user's profile and permissions",
)
async def get_me(
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> UserProfileResponse:
    return await service.get_user_profile(actor)


@router.patch(
    "/users/me",
    response_model=UserProfileResponse,
    summary="Update the authenticated user's profile or password",
)
async def patch_me(
    payload: UserProfileUpdateRequest,
    actor: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> UserProfileResponse:
    return await service.update_user_profile(actor, payload)


@router.get(
    "/audit-logs",
    response_model=AuditLogListResponse,
    summary="Query immutable audit logs scoped to the caller's hospital tenant",
)
async def get_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    actor: AuthenticatedUser = Depends(require_permissions(Permission.AUDIT_READ)),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> AuditLogListResponse:
    return await service.list_audit_logs(actor, limit=limit)


@router.get(
    "/tenants/compliance",
    response_model=TenantCompliancePolicyResponse,
    summary="Get hospital consent, data retention, and encryption compliance policy",
)
async def get_compliance_policy(
    actor: AuthenticatedUser = Depends(require_permissions(Permission.AUDIT_READ)),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> TenantCompliancePolicyResponse:
    return await service.get_compliance_policy(actor)


@router.patch(
    "/tenants/compliance",
    response_model=TenantCompliancePolicyResponse,
    summary="Update hospital consent policy version or data retention days (Hospital Admin)",
)
async def update_compliance_policy(
    payload: TenantCompliancePolicyUpdateRequest,
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> TenantCompliancePolicyResponse:
    return await service.update_compliance_policy(actor, payload)


@router.get(
    "/admin/staff/overview",
    response_model=HospitalAdminOverviewResponse,
    summary="Get Hospital Admin staff, shift, workload, and compliance overview",
)
async def get_admin_staff_overview(
    actor: AuthenticatedUser = Depends(require_permissions(Permission.USERS_MANAGE)),  # noqa: B008
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> HospitalAdminOverviewResponse:
    return await service.get_hospital_admin_overview(actor)
