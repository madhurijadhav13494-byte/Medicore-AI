from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.db.session import check_database_health, check_migration_status, dispose_engine

_settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful resource disposal."""
    yield
    await dispose_engine()


app = FastAPI(
    title=f"{_settings.app_name} API",
    version=_settings.app_version,
    description="Multi-tenant healthcare AI platform API",
    lifespan=lifespan,
)


async def _check_redis_health(settings: Settings) -> dict[str, Any]:
    """Verify Redis connectivity via PING."""
    client = aioredis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        pong = await client.ping()
        return {"status": "ok" if pong else "error"}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}
    finally:
        await client.aclose()


@app.get("/health")
@app.get("/api/health")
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
    """Return real-time backend, PostgreSQL/pgvector, migrations, and Redis connectivity status."""
    db_status = await check_database_health()
    migration_status = await check_migration_status()
    cache_status = await _check_redis_health(settings)
    overall_ok = (
        db_status["status"] == "ok"
        and migration_status["status"] == "ok"
        and cache_status["status"] == "ok"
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
        },
    )
