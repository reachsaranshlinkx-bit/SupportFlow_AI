"""Health and readiness check endpoints."""

import asyncio
import logging

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import settings
from app.db.session import engine

logger = logging.getLogger("supportflow.health")

router = APIRouter()

READINESS_TIMEOUT_SECONDS = 3.0


class HealthResponse(BaseModel):
    """Pydantic response schema for service liveness check."""

    status: str
    service: str
    version: str


class ReadinessResponse(BaseModel):
    """Pydantic response schema for database readiness check."""

    status: str
    database: str


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Service Health Check",
    description="Returns the operational status, service identifier, and version of the API.",
)
async def health_check() -> HealthResponse:
    """Return current service health and version metadata (process liveness)."""
    return HealthResponse(
        status="ok",
        service=settings.SERVICE_NAME,
        version=settings.VERSION,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {
            "model": ReadinessResponse,
            "description": "Application and database are ready to accept traffic.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "Database is unavailable or connectivity timed out.",
        },
    },
    summary="Database Readiness Check",
    description="Performs a lightweight PostgreSQL connectivity check to verify traffic readiness.",
)
async def readiness_check(response: Response) -> ReadinessResponse:
    """Perform a lightweight PostgreSQL connectivity check with a bounded timeout."""
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return ReadinessResponse(status="ready", database="connected")
    except Exception as exc:
        logger.warning(
            "Database readiness check failed: %s (%s)",
            type(exc).__name__,
            exc.__class__.__module__,
        )
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="not_ready", database="unavailable")
