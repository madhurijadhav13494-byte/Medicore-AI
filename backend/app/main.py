from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from app.core.audit import get_audit_service
from app.core.config import Settings, get_settings
from app.core.logging import RequestLoggingMiddleware, configure_logging, get_metrics_snapshot
from app.core.security import Role
from app.db.base import Base
from app.db.redis import check_redis_health, dispose_redis
from app.db.session import check_database_health, check_migration_status, dispose_engine
from app.db.storage import check_storage_health
from app.modules.auth import models as auth_models  # noqa: F401

_settings = get_settings()
configure_logging(
    level=_settings.log_level,
    environment=_settings.environment,
    json_logs=_settings.log_json,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful resource disposal."""
    yield
    await dispose_redis()
    await dispose_engine()


app = FastAPI(
    title=f"{_settings.app_name} API",
    version=_settings.app_version,
    description="Multi-tenant healthcare AI platform API",
    lifespan=lifespan,
)
app.add_middleware(RequestLoggingMiddleware)


@app.api_route("/health", methods=["GET", "HEAD"])
@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health_check(settings: Settings = Depends(get_settings)) -> JSONResponse:  # noqa: B008
    """Return service health status."""
    return JSONResponse(
        status_code=200,
        content={
            "status": "ok",
            "service": "medicore-backend",
            "environment": settings.environment,
        },
    )


@app.get("/api/v1/info")
async def service_info(settings: Settings = Depends(get_settings)) -> dict[str, object]:  # noqa: B008
    """Return basic API metadata without exposing credentials."""
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "llm_provider": settings.llm_provider,
        "ai_configured": settings.has_ai_credentials(),
    }


@app.get("/api/v1/status")
async def system_status(settings: Settings = Depends(get_settings)) -> JSONResponse:  # noqa: B008
    """Return real-time backend, PostgreSQL/pgvector, migrations, Redis, and S3 status."""
    db_status = await check_database_health()
    migration_status = await check_migration_status()
    cache_status = await check_redis_health()
    storage_status = await check_storage_health(settings=settings)
    overall_ok = (
        db_status["status"] == "ok"
        and migration_status["status"] == "ok"
        and cache_status["status"] == "ok"
        and storage_status["status"] == "ok"
    )
    return JSONResponse(
        status_code=200 if overall_ok else 503,
        content={
            "status": "ok" if overall_ok else "degraded",
            "service": "medicore-backend",
            "version": settings.app_version,
            "environment": settings.environment,
            "database": db_status,
            "migrations": migration_status,
            "cache": cache_status,
            "storage": storage_status,
            "foundation": {
                "logging": "json" if settings.log_json else "text",
                "tenancy": "rls+prefix",
                "rbac_roles": len(Role),
                "audit": "append-only",
                "audit_events": get_audit_service().count_events(),
                "registered_models": sorted(Base.metadata.tables.keys()),
                "metrics": get_metrics_snapshot(),
            },
        },
    )
