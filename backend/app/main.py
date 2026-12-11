import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.audit import get_audit_service
from app.core.config import Settings, get_settings
from app.core.logging import (
    RequestLoggingMiddleware,
    configure_logging,
    get_log_context,
    get_metrics_snapshot,
)
from app.core.security import Role
from app.db.base import Base
from app.db.redis import check_redis_health, dispose_redis
from app.db.session import (
    AsyncSessionLocal,
    check_database_health,
    check_migration_status,
    dispose_engine,
)
from app.db.storage import check_storage_health
from app.modules.appointments import models as appointments_models  # noqa: F401
from app.modules.appointments.router import router as appointments_router
from app.modules.auth import models as auth_models  # noqa: F401
from app.modules.auth.router import router as auth_router
from app.modules.auth.service import SqlAlchemyAuthStore, ensure_dev_seed_data
from app.modules.emr import models as emr_models  # noqa: F401
from app.modules.emr.router import router as emr_router
from app.modules.patients import models as patients_models  # noqa: F401
from app.modules.patients.router import router as patients_router
from app.modules.staff import models as staff_models  # noqa: F401
from app.modules.staff.router import router as staff_router
from app.modules.staff.service import ensure_staff_seed_data
from app.workers.worker import check_worker_health

logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {
        "name": "Health",
        "description": "Liveness and readiness probes for load balancers and reverse proxies.",
    },
    {
        "name": "System",
        "description": "Service metadata and live infrastructure dependency status.",
    },
]


def _build_error_payload(
    *,
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
) -> dict[str, Any]:
    """Build a consistent JSON error envelope including correlation request_id."""
    request_id = (
        get_log_context().get("request_id")
        or getattr(request.state, "request_id", None)
        or request.headers.get("X-Request-ID")
    )
    error_body: dict[str, Any] = {
        "code": code,
        "message": message,
        "status_code": status_code,
        "request_id": request_id,
    }
    if details is not None:
        error_body["details"] = details
    return {
        "detail": message,
        "error": error_body,
    }


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful resource disposal."""
    settings = get_settings()
    if settings.environment != "production":
        try:
            async with AsyncSessionLocal() as session:
                await ensure_dev_seed_data(SqlAlchemyAuthStore(session), settings)
                await ensure_staff_seed_data(session)
        except Exception as exc:
            logger.debug("Skipping dev seed data initialization: %s", exc)
    yield
    await dispose_redis()
    await dispose_engine()


def register_exception_handlers(application: FastAPI) -> None:
    """Register global HTTP, validation, and unhandled exception handlers."""

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "HTTP request error"
        details = None if isinstance(exc.detail, str) else exc.detail
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_payload(
                request=request,
                status_code=exc.status_code,
                code=f"http_{exc.status_code}",
                message=message,
                details=details,
            ),
            headers=getattr(exc, "headers", None),
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        sanitized_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=_build_error_payload(
                request=request,
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="validation_error",
                message="Request validation failed",
                details=sanitized_errors,
            ),
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception(
            "Unhandled application error on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_build_error_payload(
                request=request,
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                code="internal_server_error",
                message="An unexpected internal error occurred",
            ),
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the MediCore AI FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(
        level=resolved_settings.log_level,
        environment=resolved_settings.environment,
        json_logs=resolved_settings.log_json,
    )

    application = FastAPI(
        title=f"{resolved_settings.app_name} API",
        version=resolved_settings.app_version,
        description=(
            "Multi-tenant healthcare AI platform API with hospital-level data isolation, "
            "RBAC, and immutable audit logging."
        ),
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_tags=OPENAPI_TAGS,
        lifespan=lifespan,
    )
    application.add_middleware(RequestLoggingMiddleware)
    register_exception_handlers(application)

    def _health_response(active_settings: Settings) -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "service": "medicore-backend",
                "environment": active_settings.environment,
                "version": "1.0",
            },
        )

    @application.api_route(
        "/health",
        methods=["GET", "HEAD"],
        tags=["Health"],
        summary="Service liveness check",
    )
    async def health_check(
        active_settings: Settings = Depends(get_settings),  # noqa: B008
    ) -> JSONResponse:
        """Return service health status."""
        return _health_response(active_settings)

    @application.api_route(
        "/api/health",
        methods=["GET", "HEAD"],
        tags=["Health"],
        summary="API liveness check",
    )
    async def api_health_check(
        active_settings: Settings = Depends(get_settings),  # noqa: B008
    ) -> JSONResponse:
        """Return service health status under /api prefix."""
        return _health_response(active_settings)

    @application.get(
        "/api/v1/info",
        tags=["System"],
        summary="Service metadata",
    )
    async def service_info(
        active_settings: Settings = Depends(get_settings),  # noqa: B008
    ) -> dict[str, object]:
        """Return basic API metadata without exposing credentials."""
        return {
            "name": active_settings.app_name,
            "version": active_settings.app_version,
            "environment": active_settings.environment,
            "llm_provider": active_settings.llm_provider,
            "ai_configured": active_settings.has_ai_credentials(),
        }

    @application.get(
        "/api/v1/status",
        tags=["System"],
        summary="Infrastructure and foundation status",
    )
    async def system_status(
        active_settings: Settings = Depends(get_settings),  # noqa: B008
    ) -> JSONResponse:
        """Return real-time backend, DB/pgvector, migrations, Redis, S3, and worker status."""
        db_status = await check_database_health()
        migration_status = await check_migration_status()
        cache_status = await check_redis_health()
        storage_status = await check_storage_health(settings=active_settings)
        worker_status = await check_worker_health(settings=active_settings)
        overall_ok = (
            db_status["status"] == "ok"
            and migration_status["status"] == "ok"
            and cache_status["status"] == "ok"
            and storage_status["status"] == "ok"
            and worker_status["status"] == "ok"
        )
        return JSONResponse(
            status_code=200 if overall_ok else 503,
            content={
                "status": "ok" if overall_ok else "degraded",
                "service": "medicore-backend",
                "version": active_settings.app_version,
                "environment": active_settings.environment,
                "database": db_status,
                "migrations": migration_status,
                "cache": cache_status,
                "storage": storage_status,
                "worker": worker_status,
                "foundation": {
                    "logging": "json" if active_settings.log_json else "text",
                    "tenancy": "rls+prefix",
                    "rbac_roles": len(Role),
                    "audit": "append-only",
                    "audit_events": get_audit_service().count_events(),
                    "registered_models": sorted(Base.metadata.tables.keys()),
                    "metrics": get_metrics_snapshot(),
                },
            },
        )

    application.include_router(auth_router, prefix=resolved_settings.api_v1_prefix)
    application.include_router(patients_router, prefix=resolved_settings.api_v1_prefix)
    application.include_router(emr_router, prefix=resolved_settings.api_v1_prefix)
    application.include_router(staff_router, prefix=resolved_settings.api_v1_prefix)
    application.include_router(appointments_router, prefix=resolved_settings.api_v1_prefix)

    return application


app = create_app()
