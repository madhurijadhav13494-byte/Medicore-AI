import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections.abc import Callable
from enum import StrEnum
from typing import Any, Literal

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.logging import bind_log_context
from app.core.tenancy import TenantContext, resolve_tenant_context, set_current_tenant

TokenType = Literal["access", "refresh"]

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_REVOCATION_PREFIX = "medicore:revoked_token:"

_in_memory_revoked_jtis: dict[str, float] = {}
_bearer_scheme = HTTPBearer(auto_error=False)


class Role(StrEnum):
    """Eight platform RBAC roles defined in FR-003."""

    SUPER_ADMIN = "super_admin"
    HOSPITAL_ADMIN = "hospital_admin"
    DOCTOR = "doctor"
    NURSE = "nurse"
    RECEPTIONIST = "receptionist"
    PHARMACIST = "pharmacist"
    LAB_TECHNICIAN = "lab_technician"
    PATIENT = "patient"


class Permission(StrEnum):
    """Least-privilege granular permissions."""

    TENANTS_MANAGE = "tenants:manage"
    USERS_MANAGE = "users:manage"
    AUDIT_READ = "audit:read"
    PATIENTS_READ = "patients:read"
    PATIENTS_WRITE = "patients:write"
    APPOINTMENTS_READ = "appointments:read"
    APPOINTMENTS_WRITE = "appointments:write"
    MEDICAL_RECORDS_READ = "medical_records:read"
    MEDICAL_RECORDS_WRITE = "medical_records:write"
    PRESCRIPTIONS_READ = "prescriptions:read"
    PRESCRIPTIONS_WRITE = "prescriptions:write"
    PRESCRIPTIONS_DISPENSE = "prescriptions:dispense"
    LAB_RESULTS_READ = "lab_results:read"
    LAB_RESULTS_WRITE = "lab_results:write"
    KNOWLEDGE_BASE_READ = "knowledge_base:read"
    KNOWLEDGE_BASE_WRITE = "knowledge_base:write"
    AI_ASSISTANT_USE = "ai_assistant:use"
    OWN_PROFILE_READ = "own_profile:read"
    OWN_PROFILE_WRITE = "own_profile:write"
    OWN_RECORDS_READ = "own_records:read"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.SUPER_ADMIN: frozenset(Permission),
    Role.HOSPITAL_ADMIN: frozenset(
        {
            Permission.USERS_MANAGE,
            Permission.AUDIT_READ,
            Permission.PATIENTS_READ,
            Permission.PATIENTS_WRITE,
            Permission.APPOINTMENTS_READ,
            Permission.APPOINTMENTS_WRITE,
            Permission.MEDICAL_RECORDS_READ,
            Permission.PRESCRIPTIONS_READ,
            Permission.LAB_RESULTS_READ,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.KNOWLEDGE_BASE_WRITE,
            Permission.AI_ASSISTANT_USE,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
        }
    ),
    Role.DOCTOR: frozenset(
        {
            Permission.PATIENTS_READ,
            Permission.PATIENTS_WRITE,
            Permission.APPOINTMENTS_READ,
            Permission.APPOINTMENTS_WRITE,
            Permission.MEDICAL_RECORDS_READ,
            Permission.MEDICAL_RECORDS_WRITE,
            Permission.PRESCRIPTIONS_READ,
            Permission.PRESCRIPTIONS_WRITE,
            Permission.LAB_RESULTS_READ,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.AI_ASSISTANT_USE,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
        }
    ),
    Role.NURSE: frozenset(
        {
            Permission.PATIENTS_READ,
            Permission.APPOINTMENTS_READ,
            Permission.MEDICAL_RECORDS_READ,
            Permission.MEDICAL_RECORDS_WRITE,
            Permission.PRESCRIPTIONS_READ,
            Permission.LAB_RESULTS_READ,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.AI_ASSISTANT_USE,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
        }
    ),
    Role.RECEPTIONIST: frozenset(
        {
            Permission.PATIENTS_READ,
            Permission.PATIENTS_WRITE,
            Permission.APPOINTMENTS_READ,
            Permission.APPOINTMENTS_WRITE,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
        }
    ),
    Role.PHARMACIST: frozenset(
        {
            Permission.PATIENTS_READ,
            Permission.PRESCRIPTIONS_READ,
            Permission.PRESCRIPTIONS_DISPENSE,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
        }
    ),
    Role.LAB_TECHNICIAN: frozenset(
        {
            Permission.PATIENTS_READ,
            Permission.LAB_RESULTS_READ,
            Permission.LAB_RESULTS_WRITE,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
        }
    ),
    Role.PATIENT: frozenset(
        {
            Permission.APPOINTMENTS_READ,
            Permission.APPOINTMENTS_WRITE,
            Permission.KNOWLEDGE_BASE_READ,
            Permission.AI_ASSISTANT_USE,
            Permission.OWN_PROFILE_READ,
            Permission.OWN_PROFILE_WRITE,
            Permission.OWN_RECORDS_READ,
        }
    ),
}


class AuthenticationError(HTTPException):
    """Raised when authentication credentials are missing, expired, or invalid."""

    def __init__(self, detail: str = "Invalid or expired authentication credentials") -> None:
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )


class AuthorizationError(HTTPException):
    """Raised when an authenticated user lacks required RBAC roles or permissions."""

    def __init__(self, detail: str = "Insufficient permissions") -> None:
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


class TokenPayload(BaseModel):
    """Validated JWT claims payload."""

    sub: str
    hospital_id: str
    role: Role
    token_type: TokenType
    jti: str
    iat: int
    exp: int
    session_id: str | None = None


class AuthenticatedUser(BaseModel):
    """Authenticated principal extracted from a verified access token."""

    user_id: str
    hospital_id: str
    role: Role
    permissions: frozenset[Permission] = Field(default_factory=frozenset)
    session_id: str | None = None
    jti: str


def normalize_role(role: Role | str) -> Role:
    """Coerce a role string or enum into a validated Role enum member."""
    if isinstance(role, Role):
        return role
    try:
        return Role(role.strip().lower())
    except ValueError as exc:
        raise AuthenticationError(f"Unsupported role: {role}") from exc


def get_role_permissions(role: Role | str) -> frozenset[Permission]:
    """Return the least-privilege permission set assigned to a role."""
    resolved = normalize_role(role)
    return ROLE_PERMISSIONS[resolved]


def has_permission(role: Role | str, permission: Permission) -> bool:
    """Return True if the given role grants the requested permission."""
    return permission in get_role_permissions(role)


def hash_password(password: str) -> str:
    """Hash a plaintext password with a random salt using scrypt."""
    if not password or not password.strip():
        raise ValueError("Password must not be empty")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    hash_b64 = base64.urlsafe_b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    if not plain_password or not hashed_password:
        return False
    try:
        parts = hashed_password.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[5].encode("ascii"))
        derived = hashlib.scrypt(
            plain_password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(f"{segment}{padding}".encode("ascii"))


def _sign_hs256(signing_input: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return _b64url_encode(digest)


def _create_token(
    *,
    user_id: str,
    hospital_id: str,
    role: Role | str,
    token_type: TokenType,
    ttl_seconds: int,
    session_id: str | None = None,
    settings: Settings | None = None,
) -> str:
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    cfg = settings or get_settings()
    resolved_role = normalize_role(role)
    now = int(time.time())
    header = {"alg": cfg.jwt_algorithm, "typ": "JWT"}
    payload: dict[str, Any] = {
        "sub": user_id.strip(),
        "hospital_id": hospital_id.strip(),
        "role": resolved_role.value,
        "token_type": token_type,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + ttl_seconds,
    }
    if session_id:
        payload["session_id"] = session_id

    if not payload["sub"] or not payload["hospital_id"]:
        raise ValueError("user_id and hospital_id must not be empty")

    encoded_header = _b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    encoded_payload = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
    signature = _sign_hs256(signing_input, cfg.secret_key.get_secret_value())
    return f"{encoded_header}.{encoded_payload}.{signature}"


def create_access_token(
    user_id: str,
    hospital_id: str,
    role: Role | str,
    *,
    expires_minutes: int | None = None,
    session_id: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Issue a signed JWT access token bound to a user, role, and hospital tenant."""
    cfg = settings or get_settings()
    minutes = (
        expires_minutes if expires_minutes is not None else cfg.jwt_access_token_expire_minutes
    )
    return _create_token(
        user_id=user_id,
        hospital_id=hospital_id,
        role=role,
        token_type="access",
        ttl_seconds=minutes * 60,
        session_id=session_id,
        settings=cfg,
    )


def create_refresh_token(
    user_id: str,
    hospital_id: str,
    role: Role | str,
    *,
    expires_days: int | None = None,
    session_id: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Issue a signed JWT refresh token bound to a user, role, and hospital tenant."""
    cfg = settings or get_settings()
    days = expires_days if expires_days is not None else cfg.jwt_refresh_token_expire_days
    return _create_token(
        user_id=user_id,
        hospital_id=hospital_id,
        role=role,
        token_type="refresh",
        ttl_seconds=days * 86400,
        session_id=session_id,
        settings=cfg,
    )


def create_token_pair(
    user_id: str,
    hospital_id: str,
    role: Role | str,
    *,
    session_id: str | None = None,
    settings: Settings | None = None,
) -> dict[str, str]:
    """Issue both access and refresh JWT tokens for an authenticated session."""
    sid = session_id or str(uuid.uuid4())
    return {
        "access_token": create_access_token(
            user_id,
            hospital_id,
            role,
            session_id=sid,
            settings=settings,
        ),
        "refresh_token": create_refresh_token(
            user_id,
            hospital_id,
            role,
            session_id=sid,
            settings=settings,
        ),
        "token_type": "bearer",
    }


def decode_token(
    token: str,
    *,
    expected_type: TokenType | None = None,
    settings: Settings | None = None,
) -> TokenPayload:
    """Verify JWT signature, expiration, and claims, returning TokenPayload."""
    if not token or token.count(".") != 2:
        raise AuthenticationError("Malformed authentication token")

    cfg = settings or get_settings()
    encoded_header, encoded_payload, signature = token.split(".")
    try:
        header = json.loads(_b64url_decode(encoded_header).decode("utf-8"))
        if header.get("alg") != cfg.jwt_algorithm:
            raise AuthenticationError("Unsupported token algorithm")

        signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
        expected_sig = _sign_hs256(signing_input, cfg.secret_key.get_secret_value())
        if not hmac.compare_digest(signature, expected_sig):
            raise AuthenticationError("Invalid token signature")

        raw_payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
        payload = TokenPayload.model_validate(raw_payload)
    except AuthenticationError:
        raise
    except Exception as exc:
        raise AuthenticationError("Invalid token payload") from exc

    now = int(time.time())
    if payload.exp <= now:
        raise AuthenticationError("Token has expired")
    if expected_type is not None and payload.token_type != expected_type:
        raise AuthenticationError(f"Expected {expected_type} token")
    return payload


async def revoke_token(
    jti: str,
    ttl_seconds: int = 86400,
    *,
    redis_client: Any | None = None,
) -> None:
    """Record a token JTI as revoked in Redis (or in-memory fallback)."""
    clean_jti = jti.strip()
    if not clean_jti:
        raise ValueError("jti must not be empty")
    expires_at = time.time() + max(ttl_seconds, 1)
    _in_memory_revoked_jtis[clean_jti] = expires_at
    if redis_client is not None:
        await redis_client.set(f"{_REVOCATION_PREFIX}{clean_jti}", "1", ex=max(ttl_seconds, 1))


async def is_token_revoked(
    jti: str,
    *,
    redis_client: Any | None = None,
) -> bool:
    """Check whether a token JTI has been revoked."""
    clean_jti = jti.strip()
    if not clean_jti:
        return True
    exp = _in_memory_revoked_jtis.get(clean_jti)
    if exp is not None:
        if exp > time.time():
            return True
        _in_memory_revoked_jtis.pop(clean_jti, None)
    if redis_client is not None:
        return bool(await redis_client.exists(f"{_REVOCATION_PREFIX}{clean_jti}"))
    return False


async def rotate_refresh_token(
    refresh_token: str,
    *,
    settings: Settings | None = None,
    redis_client: Any | None = None,
) -> dict[str, str]:
    """Validate a refresh token, revoke it, and issue a fresh token pair."""
    payload = decode_token(refresh_token, expected_type="refresh", settings=settings)
    if await is_token_revoked(payload.jti, redis_client=redis_client):
        raise AuthenticationError("Refresh token has been revoked")

    remaining_ttl = max(payload.exp - int(time.time()), 1)
    await revoke_token(payload.jti, ttl_seconds=remaining_ttl, redis_client=redis_client)
    return create_token_pair(
        payload.sub,
        payload.hospital_id,
        payload.role,
        session_id=payload.session_id,
        settings=settings,
    )


def clear_revoked_tokens_memory() -> None:
    """Clear in-memory revoked token registry (intended for tests)."""
    _in_memory_revoked_jtis.clear()


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),  # noqa: B008
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> AuthenticatedUser:
    """FastAPI dependency validating Bearer JWT, revocation, and hospital tenant isolation."""
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Authorization bearer token is required")

    payload = decode_token(credentials.credentials, expected_type="access", settings=settings)
    if await is_token_revoked(payload.jti):
        raise AuthenticationError("Access token has been revoked")

    is_super_admin = payload.role == Role.SUPER_ADMIN
    tenant_ctx: TenantContext = resolve_tenant_context(
        token_hospital_id=payload.hospital_id,
        header_hospital_id=request.headers.get("X-Hospital-ID"),
        is_super_admin=is_super_admin,
    )
    set_current_tenant(tenant_ctx)
    bind_log_context(hospital_id=tenant_ctx.hospital_id, user_id=payload.sub)
    request.state.hospital_id = tenant_ctx.hospital_id
    request.state.user_id = payload.sub
    request.state.is_super_admin = is_super_admin

    return AuthenticatedUser(
        user_id=payload.sub,
        hospital_id=tenant_ctx.hospital_id,
        role=payload.role,
        permissions=get_role_permissions(payload.role),
        session_id=payload.session_id,
        jti=payload.jti,
    )


def require_roles(*allowed_roles: Role) -> Callable[..., AuthenticatedUser]:
    """Return a FastAPI dependency enforcing that the caller holds one of allowed_roles."""
    allowed = frozenset(allowed_roles)

    async def _guard(
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> AuthenticatedUser:
        if user.role not in allowed:
            raise AuthorizationError(
                f"Role '{user.role.value}' is not authorized for this operation"
            )
        return user

    return _guard


def require_permissions(*required_permissions: Permission) -> Callable[..., AuthenticatedUser]:
    """Return a FastAPI dependency enforcing least-privilege permissions."""
    required = frozenset(required_permissions)

    async def _guard(
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> AuthenticatedUser:
        missing = required - user.permissions
        if missing:
            missing_names = ", ".join(sorted(perm.value for perm in missing))
            raise AuthorizationError(f"Missing required permissions: {missing_names}")
        return user

    return _guard
