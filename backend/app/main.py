from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings

_settings = get_settings()

app = FastAPI(
    title=f"{_settings.app_name} API",
    version=_settings.app_version,
    description="Multi-tenant healthcare AI platform API",
)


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
