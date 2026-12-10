import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(
    title="MediCore AI API",
    version="0.1.0",
    description="Multi-tenant healthcare AI platform API",
)


@app.get("/health")
@app.get("/api/health")
async def health_check() -> JSONResponse:
    """Return service health status."""
    return JSONResponse(
        status_code=200,
        content={
            "status": "ok",
            "service": "medicore-backend",
            "environment": os.getenv("ENVIRONMENT", "development"),
        },
    )


@app.get("/api/v1/info")
async def service_info() -> dict[str, str]:
    """Return basic API metadata."""
    return {
        "name": "MediCore AI",
        "version": "0.1.0",
    }
