import pytest
from fastapi import status
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app

pytestmark = pytest.mark.unit

client = TestClient(app)


def test_cors_allowed_origin_simple_request():
    """Verify configured local origin is granted access and credentials header."""
    origin = "http://localhost:3000"
    response = client.get(
        f"{settings.API_V1_STR}/health",
        headers={"Origin": origin},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.headers.get("access-control-allow-origin") == origin
    assert response.headers.get("access-control-allow-credentials") == "true"


def test_cors_unconfigured_origin_rejected_simple_request():
    """Verify unconfigured origin is not granted Access-Control-Allow-Origin."""
    untrusted_origin = "http://untrusted-origin.com"
    response = client.get(
        f"{settings.API_V1_STR}/health",
        headers={"Origin": untrusted_origin},
    )

    assert response.status_code == status.HTTP_200_OK
    # In CORS, omitting Access-Control-Allow-Origin instructs the browser to block the response
    assert "access-control-allow-origin" not in response.headers


def test_cors_preflight_allowed_origin():
    """Verify CORS preflight (OPTIONS) returns explicit origin, methods, headers, and credentials."""
    origin = "http://localhost:3000"
    response = client.options(
        f"{settings.API_V1_STR}/health",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type, X-CSRF-Token",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.headers.get("access-control-allow-origin") == origin
    assert response.headers.get("access-control-allow-origin") != "*"
    assert response.headers.get("access-control-allow-credentials") == "true"

    allowed_methods = response.headers.get("access-control-allow-methods", "")
    for method in ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]:
        assert method in allowed_methods

    allowed_headers = response.headers.get("access-control-allow-headers", "").lower()
    assert "authorization" in allowed_headers
    assert "content-type" in allowed_headers
    assert "x-csrf-token" in allowed_headers


def test_cors_preflight_unconfigured_origin_rejected():
    """Verify preflight request for untrusted origin is rejected with 400 and no allow-origin header."""
    untrusted_origin = "http://untrusted-origin.com"
    response = client.options(
        f"{settings.API_V1_STR}/health",
        headers={
            "Origin": untrusted_origin,
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Disallowed CORS origin" in response.text
    assert "access-control-allow-origin" not in response.headers


def test_cors_preflight_auth_refresh_with_csrf_token():
    """Verify CORS preflight (OPTIONS) from http://localhost:3000 for POST /api/v1/auth/refresh with content-type,x-csrf-token."""
    origin = "http://localhost:3000"
    response = client.options(
        f"{settings.API_V1_STR}/auth/refresh",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-csrf-token",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.headers.get("access-control-allow-origin") == origin
    assert response.headers.get("access-control-allow-origin") != "*"
    assert response.headers.get("access-control-allow-credentials") == "true"

    allowed_headers = response.headers.get("access-control-allow-headers", "").lower()
    assert "x-csrf-token" in allowed_headers
    assert "content-type" in allowed_headers


def test_cors_preflight_auth_logout_with_csrf_token():
    """Verify CORS preflight (OPTIONS) from http://localhost:3000 for POST /api/v1/auth/logout with content-type,x-csrf-token."""
    origin = "http://localhost:3000"
    response = client.options(
        f"{settings.API_V1_STR}/auth/logout",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-csrf-token",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.headers.get("access-control-allow-origin") == origin
    assert response.headers.get("access-control-allow-origin") != "*"
    assert response.headers.get("access-control-allow-credentials") == "true"

    allowed_headers = response.headers.get("access-control-allow-headers", "").lower()
    assert "x-csrf-token" in allowed_headers
    assert "content-type" in allowed_headers


def test_cors_preflight_auth_refresh_untrusted_origin_rejected():
    """Verify preflight for untrusted origin on /auth/refresh is rejected with 400 and no allow-origin header."""
    untrusted_origin = "http://attacker-controlled.site"
    response = client.options(
        f"{settings.API_V1_STR}/auth/refresh",
        headers={
            "Origin": untrusted_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-csrf-token",
        },
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Disallowed CORS origin" in response.text
    assert "access-control-allow-origin" not in response.headers
