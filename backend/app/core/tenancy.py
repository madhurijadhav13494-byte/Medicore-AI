import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.core.logging import bind_log_context, reset_log_context
from app.db.session import set_tenant_context

TenantSource = Literal["jwt", "header", "explicit", "system"]

_HOSPITAL_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
HOSPITAL_HEADER_NAME = "X-Hospital-ID"


class TenantContextError(HTTPException):
    """Raised when a required hospital tenant context is missing or malformed."""

    def __init__(self, detail: str = "Missing or invalid hospital tenant context") -> None:
        super().__init__(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


class TenantIsolationError(HTTPException):
    """Raised when a cross-tenant access or spoofing attempt is detected."""

    def __init__(self, detail: str = "Cross-tenant access denied") -> None:
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


@dataclass(frozen=True)
class TenantContext:
    """Resolved multi-tenant hospital context for the current execution scope."""

    hospital_id: str
    source: TenantSource = "explicit"
    is_super_admin: bool = False


_tenant_context_var: ContextVar[TenantContext | None] = ContextVar("tenant_context", default=None)


def validate_hospital_id(hospital_id: str) -> str:
    """Validate and normalize a hospital tenant identifier."""
    if not isinstance(hospital_id, str):
        raise TenantContextError("hospital_id must be a string")
    normalized = hospital_id.strip()
    if not normalized or ".." in normalized or not _HOSPITAL_ID_PATTERN.match(normalized):
        raise TenantContextError("Invalid hospital_id format")
    return normalized


def get_current_tenant() -> TenantContext | None:
    """Return the active TenantContext if set, otherwise None."""
    return _tenant_context_var.get()


def require_current_tenant() -> TenantContext:
    """Return the active TenantContext or raise TenantContextError if unset."""
    ctx = _tenant_context_var.get()
    if ctx is None:
        raise TenantContextError("Hospital tenant context is required")
    return ctx


def set_current_tenant(ctx: TenantContext) -> Token[TenantContext | None]:
    """Bind a validated TenantContext into the current async/thread context."""
    validate_hospital_id(ctx.hospital_id)
    return _tenant_context_var.set(ctx)


def reset_current_tenant(token: Token[TenantContext | None]) -> None:
    """Restore the previous TenantContext using its ContextVar token."""
    _tenant_context_var.reset(token)


@contextmanager
def tenant_scope(
    hospital_id: str,
    *,
    source: TenantSource = "explicit",
    is_super_admin: bool = False,
) -> Iterator[TenantContext]:
    """Context manager that binds a hospital tenant scope and log context cleanly."""
    normalized = validate_hospital_id(hospital_id)
    ctx = TenantContext(
        hospital_id=normalized,
        source=source,
        is_super_admin=is_super_admin,
    )
    tenant_token = set_current_tenant(ctx)
    log_tokens = bind_log_context(hospital_id=normalized)
    try:
        yield ctx
    finally:
        reset_log_context(log_tokens)
        reset_current_tenant(tenant_token)


def resolve_tenant_context(
    *,
    token_hospital_id: str | None = None,
    header_hospital_id: str | None = None,
    is_super_admin: bool = False,
) -> TenantContext:
    """Resolve hospital tenant context from JWT claim and/or request header safely."""
    clean_token = validate_hospital_id(token_hospital_id) if token_hospital_id else None
    clean_header = validate_hospital_id(header_hospital_id) if header_hospital_id else None

    if clean_token and clean_header and clean_token != clean_header:
        if not is_super_admin:
            raise TenantIsolationError(
                "X-Hospital-ID header does not match authenticated tenant"
            )
        return TenantContext(
            hospital_id=clean_header,
            source="header",
            is_super_admin=True,
        )

    if clean_token:
        return TenantContext(
            hospital_id=clean_token,
            source="jwt",
            is_super_admin=is_super_admin,
        )

    if clean_header:
        return TenantContext(
            hospital_id=clean_header,
            source="header",
            is_super_admin=is_super_admin,
        )

    raise TenantContextError("Hospital tenant context could not be resolved")


async def bind_session_tenant(session: AsyncSession, hospital_id: str | None = None) -> str:
    """Apply PostgreSQL RLS tenant context (`app.current_hospital_id`) on a DB session."""
    resolved = (
        validate_hospital_id(hospital_id)
        if hospital_id is not None
        else require_current_tenant().hospital_id
    )
    await set_tenant_context(session, resolved)
    return resolved


def scope_query_to_tenant(
    stmt: Select[Any],
    model: type[Any],
    hospital_id: str | None = None,
) -> Select[Any]:
    """Filter a SQLAlchemy SELECT statement to the active or specified hospital tenant."""
    if not hasattr(model, "hospital_id"):
        raise TenantIsolationError(
            f"Model {getattr(model, '__name__', repr(model))} does not define hospital_id"
        )
    resolved = (
        validate_hospital_id(hospital_id)
        if hospital_id is not None
        else require_current_tenant().hospital_id
    )
    return stmt.where(model.hospital_id == resolved)


def assert_resource_tenant(
    resource_hospital_id: str,
    expected_hospital_id: str | None = None,
    *,
    allow_super_admin: bool = False,
) -> None:
    """Verify a fetched resource belongs to the expected hospital tenant."""
    ctx = get_current_tenant()
    if allow_super_admin and ctx is not None and ctx.is_super_admin:
        return

    expected = (
        validate_hospital_id(expected_hospital_id)
        if expected_hospital_id is not None
        else require_current_tenant().hospital_id
    )
    actual = validate_hospital_id(resource_hospital_id)
    if actual != expected:
        raise TenantIsolationError("Resource belongs to a different hospital tenant")


async def get_tenant_context(request: Request) -> TenantContext:
    """FastAPI dependency that resolves and binds tenant context from request headers/state."""
    header_hospital_id = request.headers.get(HOSPITAL_HEADER_NAME)
    token_hospital_id = getattr(request.state, "hospital_id", None)
    is_super_admin = bool(getattr(request.state, "is_super_admin", False))
    ctx = resolve_tenant_context(
        token_hospital_id=token_hospital_id,
        header_hospital_id=header_hospital_id,
        is_super_admin=is_super_admin,
    )
    set_current_tenant(ctx)
    bind_log_context(hospital_id=ctx.hospital_id)
    return ctx
