import pytest
from fastapi import status
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app

client = TestClient(app)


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
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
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
    """Verify OpenAPI specification is accessible and includes health endpoint."""
    response = client.get(f"{settings.API_V1_STR}/openapi.json")
    assert response.status_code == status.HTTP_200_OK

    schema = response.json()
    assert schema["info"]["title"] == settings.PROJECT_NAME
    assert schema["info"]["version"] == settings.VERSION
    assert f"{settings.API_V1_STR}/health" in schema["paths"]


def test_consistent_error_handling():
    """Verify global error handling returns predictable JSON envelope."""
    response = client.get(f"{settings.API_V1_STR}/nonexistent-route")
    assert response.status_code == status.HTTP_404_NOT_FOUND

    payload = response.json()
    assert "error" in payload
    assert payload["error"]["code"] == 404
    assert "message" in payload["error"]

