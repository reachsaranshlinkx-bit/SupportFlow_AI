"""Tests for service health (liveness), database readiness, and application lifecycle."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.db.session import engine
from app.main import app, lifespan

pytestmark = pytest.mark.unit

client = TestClient(app)


def _create_mock_engine(
    should_fail: bool = False,
    should_timeout: bool = False,
    exception: Exception | None = None,
) -> MagicMock:
    """Helper to construct a mocked AsyncEngine for deterministic readiness testing."""
    mock_engine = MagicMock()
    mock_cm = AsyncMock()

    if should_timeout:

        async def slow_enter(*args, **kwargs):
            await asyncio.sleep(5.0)

        mock_cm.__aenter__.side_effect = slow_enter
    elif should_fail:
        mock_cm.__aenter__.side_effect = exception or ConnectionRefusedError(
            "Database connection refused"
        )
    else:
        mock_conn = AsyncMock()
        mock_cm.__aenter__.return_value = mock_conn

    mock_cm.__aexit__.return_value = None
    mock_engine.connect.return_value = mock_cm
    return mock_engine


# -----------------------------------------------------------------------------
# Existing Liveness Endpoint Tests (Must remain unchanged)
# -----------------------------------------------------------------------------


def test_health_endpoint_sync():
    """Verify GET /api/v1/health using synchronous TestClient."""
    response = client.get(f"{settings.API_V1_STR}/health")

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data == {
        "status": "ok",
        "service": "supportflow-api",
        "version": "0.1.0",
    }


@pytest.mark.asyncio
async def test_health_endpoint_httpx_async():
    """Verify GET /api/v1/health using httpx.AsyncClient with ASGITransport."""
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as async_client:
        response = await async_client.get(f"{settings.API_V1_STR}/health")

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "supportflow-api"
    assert data["version"] == "0.1.0"


def test_api_version_prefix():
    """Verify endpoint is mounted at the configured API v1 prefix."""
    # Correct prefixed route succeeds
    response = client.get("/api/v1/health")
    assert response.status_code == status.HTTP_200_OK

    # Unprefixed route returns 404 Not Found
    unprefixed = client.get("/health")
    assert unprefixed.status_code == status.HTTP_404_NOT_FOUND


def test_openapi_docs_endpoint():
    """Verify OpenAPI specification is accessible and includes health and ready endpoints."""
    response = client.get(f"{settings.API_V1_STR}/openapi.json")
    assert response.status_code == status.HTTP_200_OK

    schema = response.json()
    assert schema["info"]["title"] == settings.PROJECT_NAME
    assert schema["info"]["version"] == settings.VERSION
    assert f"{settings.API_V1_STR}/health" in schema["paths"]
    assert f"{settings.API_V1_STR}/health/ready" in schema["paths"]


def test_consistent_error_handling():
    """Verify global error handling returns predictable JSON envelope."""
    response = client.get(f"{settings.API_V1_STR}/nonexistent-route")
    assert response.status_code == status.HTTP_404_NOT_FOUND

    payload = response.json()
    assert "error" in payload
    assert payload["error"]["code"] == 404
    assert "message" in payload["error"]


# -----------------------------------------------------------------------------
# Database Readiness Endpoint Tests (GET /api/v1/health/ready)
# -----------------------------------------------------------------------------


def test_readiness_endpoint_success():
    """Verify GET /api/v1/health/ready returns 200 OK when database is accessible."""
    mock_engine = _create_mock_engine()
    with patch("app.api.health.engine", mock_engine):
        response = client.get(f"{settings.API_V1_STR}/health/ready")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "status": "ready",
        "database": "connected",
    }


@pytest.mark.asyncio
async def test_readiness_endpoint_async():
    """Verify GET /api/v1/health/ready using async client."""
    mock_engine = _create_mock_engine()
    with patch("app.api.health.engine", mock_engine):
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as async_client:
            response = await async_client.get(f"{settings.API_V1_STR}/health/ready")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "status": "ready",
        "database": "connected",
    }


def test_readiness_endpoint_database_connection_failure():
    """Verify GET /api/v1/health/ready returns 503 Service Unavailable when DB is unreachable."""
    mock_engine = _create_mock_engine(should_fail=True)
    with patch("app.api.health.engine", mock_engine):
        response = client.get(f"{settings.API_V1_STR}/health/ready")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    data = response.json()
    assert data == {
        "status": "not_ready",
        "database": "unavailable",
    }
    # Sensitive details must not leak
    assert "Connection refused" not in response.text
    assert "localhost" not in response.text
    assert "password" not in response.text


def test_readiness_endpoint_database_timeout():
    """Verify GET /api/v1/health/ready returns 503 when the database check times out."""
    mock_engine = _create_mock_engine(should_timeout=True)
    with (
        patch("app.api.health.engine", mock_engine),
        patch("app.api.health.READINESS_TIMEOUT_SECONDS", 0.05),
    ):
        response = client.get(f"{settings.API_V1_STR}/health/ready")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json() == {
        "status": "not_ready",
        "database": "unavailable",
    }


def test_readiness_endpoint_prefix_and_routing():
    """Verify readiness endpoint routing and 404 for unprefixed route."""
    mock_engine = _create_mock_engine()
    with patch("app.api.health.engine", mock_engine):
        response = client.get(f"{settings.API_V1_STR}/health/ready")
        assert response.status_code == status.HTTP_200_OK

    # Unprefixed route returns 404 with error envelope
    unprefixed = client.get("/health/ready")
    assert unprefixed.status_code == status.HTTP_404_NOT_FOUND
    payload = unprefixed.json()
    assert "error" in payload
    assert payload["error"]["code"] == 404


def test_liveness_endpoint_independent_of_database():
    """Verify GET /api/v1/health (liveness) returns 200 OK even when database is down."""
    mock_engine = _create_mock_engine(should_fail=True)
    with patch("app.api.health.engine", mock_engine):
        # Liveness check must remain 200 OK
        liveness_response = client.get(f"{settings.API_V1_STR}/health")
        assert liveness_response.status_code == status.HTTP_200_OK
        assert liveness_response.json()["status"] == "ok"

        # Readiness check reports 503
        readiness_response = client.get(f"{settings.API_V1_STR}/health/ready")
        assert readiness_response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert readiness_response.json()["status"] == "not_ready"


# -----------------------------------------------------------------------------
# Application Lifecycle & Engine Disposal Tests
# -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_engine_disposal_during_normal_shutdown():
    """Verify that engine.dispose() is called during application lifespan shutdown."""
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_storage = MagicMock()
    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.engine", mock_engine),
    ):
        async with lifespan(app):
            # During application runtime, dispose has not been called
            mock_engine.dispose.assert_not_called()

        # After lifespan exits, dispose must have been awaited
        mock_engine.dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_engine_disposal_on_shutdown_exception():
    """Verify that engine.dispose() is called even if an exception occurs during shutdown."""
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_storage = MagicMock()
    with (
        patch("app.main.create_storage_backend", return_value=mock_storage),
        patch("app.main.engine", mock_engine),
    ):
        with pytest.raises(RuntimeError, match="Simulated application crash"):
            async with lifespan(app):
                raise RuntimeError("Simulated application crash")

        # Dispose must still be called in the finally block
        mock_engine.dispose.assert_awaited_once()


def test_no_database_connection_on_module_import():
    """Verify that no connections are checked out or opened by default upon module import."""
    assert engine.pool.checkedout() == 0
