"""Unit tests for SupportFlow CSRF and Origin helpers.

Tests cryptographic signing key derivation (supportflow-csrf-purpose-key-v1),
token formatting (<entropy>.<family_id>.<timestamp>.<signature_hex>),
family binding, timestamp expiration (7-day lifetime), future-date rejection,
clock skew tolerance, signature tampering detection, and universal origin validation.
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock
import uuid

import pytest
from starlette.datastructures import Headers
from starlette.requests import Request

from app.api.auth import (
    CSRF_MAX_FUTURE_SKEW_SECONDS,
    CSRF_TOKEN_LIFETIME_SECONDS,
    create_csrf_token,
    extract_origin_from_url,
    get_csrf_signing_key,
    get_request_origin,
    is_origin_allowed,
    validate_client_transport,
    verify_csrf_token,
)
from app.core.config import Settings
from fastapi import HTTPException


@pytest.fixture
def custom_settings() -> Settings:
    return Settings(
        JWT_SECRET_KEY="test-jwt-secret-key-with-sufficient-length-32chars",
        BACKEND_CORS_ORIGINS=["http://localhost:3000", "https://app.supportflow.com"],
    )


def test_csrf_signing_key_derivation(custom_settings: Settings) -> None:
    """CSRF signing key must be derived from JWT_SECRET_KEY using supportflow-csrf-purpose-key-v1."""
    key = get_csrf_signing_key(custom_settings)
    assert isinstance(key, bytes)
    assert len(key) == 32
    assert key != custom_settings.JWT_SECRET_KEY.encode("utf-8")


def test_csrf_token_structure_and_validity(custom_settings: Settings) -> None:
    """A freshly created CSRF token must verify successfully with matching family."""
    fam_id = uuid.uuid4()
    now = int(time.time())
    token = create_csrf_token(fam_id, timestamp=now, settings_obj=custom_settings)

    parts = token.split(".")
    assert len(parts) == 4
    assert len(parts[0]) > 0  # random entropy (secrets.token_urlsafe(32))
    assert parts[1] == str(fam_id)
    assert parts[2] == str(now)
    assert len(parts[3]) == 64  # Hex HMAC-SHA256 signature

    assert verify_csrf_token(
        token,
        fam_id,
        current_time=now,
        settings_obj=custom_settings,
    ) is True


def test_csrf_token_family_mismatch(custom_settings: Settings) -> None:
    """CSRF token verified against a different family_id must be rejected."""
    fam_1 = uuid.uuid4()
    fam_2 = uuid.uuid4()
    now = int(time.time())
    token = create_csrf_token(fam_1, timestamp=now, settings_obj=custom_settings)

    assert verify_csrf_token(
        token,
        fam_2,
        current_time=now,
        settings_obj=custom_settings,
    ) is False


def test_csrf_token_expiration(custom_settings: Settings) -> None:
    """CSRF token older than CSRF_TOKEN_LIFETIME_SECONDS (7 days) must be rejected."""
    assert CSRF_TOKEN_LIFETIME_SECONDS == 7 * 86400

    fam_id = uuid.uuid4()
    now = int(time.time())
    past_timestamp = now - (CSRF_TOKEN_LIFETIME_SECONDS + 10)
    token = create_csrf_token(fam_id, timestamp=past_timestamp, settings_obj=custom_settings)

    assert verify_csrf_token(
        token,
        fam_id,
        current_time=now,
        settings_obj=custom_settings,
    ) is False


def test_csrf_token_future_dated_rejected(custom_settings: Settings) -> None:
    """CSRF token timestamp too far in the future must be rejected."""
    fam_id = uuid.uuid4()
    now = int(time.time())
    future_timestamp = now + CSRF_MAX_FUTURE_SKEW_SECONDS + 10
    token = create_csrf_token(fam_id, timestamp=future_timestamp, settings_obj=custom_settings)

    assert verify_csrf_token(
        token,
        fam_id,
        current_time=now,
        settings_obj=custom_settings,
    ) is False


def test_csrf_token_tolerates_minor_clock_skew(custom_settings: Settings) -> None:
    """CSRF token slightly in the future (within tolerance) must be accepted."""
    fam_id = uuid.uuid4()
    now = int(time.time())
    slight_future_timestamp = now + (CSRF_MAX_FUTURE_SKEW_SECONDS - 5)
    token = create_csrf_token(fam_id, timestamp=slight_future_timestamp, settings_obj=custom_settings)

    assert verify_csrf_token(
        token,
        fam_id,
        current_time=now,
        settings_obj=custom_settings,
    ) is True


def test_csrf_token_tampered_signature(custom_settings: Settings) -> None:
    """CSRF token with a modified signature must be rejected."""
    fam_id = uuid.uuid4()
    now = int(time.time())
    token = create_csrf_token(fam_id, timestamp=now, settings_obj=custom_settings)
    parts = token.split(".")
    tampered_sig = ("0" if parts[3][0] != "0" else "1") + parts[3][1:]
    tampered_token = f"{parts[0]}.{parts[1]}.{parts[2]}.{tampered_sig}"

    assert verify_csrf_token(
        tampered_token,
        fam_id,
        current_time=now,
        settings_obj=custom_settings,
    ) is False


def test_csrf_token_tampered_entropy_or_payload(custom_settings: Settings) -> None:
    """CSRF token with modified entropy or payload must fail signature check."""
    fam_id = uuid.uuid4()
    now = int(time.time())
    token = create_csrf_token(fam_id, timestamp=now, settings_obj=custom_settings)
    parts = token.split(".")
    tampered_entropy_token = f"tampered_entropy.{parts[1]}.{parts[2]}.{parts[3]}"

    assert verify_csrf_token(
        tampered_entropy_token,
        fam_id,
        current_time=now,
        settings_obj=custom_settings,
    ) is False


def test_csrf_token_malformed_formats(custom_settings: Settings) -> None:
    """Malformed tokens must return False gracefully."""
    fam_id = uuid.uuid4()
    assert verify_csrf_token("", fam_id, settings_obj=custom_settings) is False
    assert verify_csrf_token("invalid", fam_id, settings_obj=custom_settings) is False
    assert verify_csrf_token("a.b", fam_id, settings_obj=custom_settings) is False
    assert verify_csrf_token("a.b.c", fam_id, settings_obj=custom_settings) is False
    assert verify_csrf_token("a.b.c.d.e", fam_id, settings_obj=custom_settings) is False
    assert verify_csrf_token(f"entropy.{fam_id}.not_an_int.signature", fam_id, settings_obj=custom_settings) is False


# ---------------------------------------------------------------------------
# Origin Extraction and Allowlist Tests
# ---------------------------------------------------------------------------


def test_extract_origin_from_url() -> None:
    """Ensure scheme://netloc is extracted cleanly and lowercased."""
    assert extract_origin_from_url("http://localhost:3000") == "http://localhost:3000"
    assert extract_origin_from_url("https://APP.SupportFlow.com/login?param=1") == "https://app.supportflow.com"
    assert extract_origin_from_url("invalid-url") is None
    assert extract_origin_from_url("") is None


def test_is_origin_allowed(custom_settings: Settings) -> None:
    """Ensure allowed origins match and untrusted origins are rejected."""
    assert is_origin_allowed("http://localhost:3000", custom_settings) is True
    assert is_origin_allowed("http://localhost:3000/auth/login", custom_settings) is True
    assert is_origin_allowed("https://app.supportflow.com", custom_settings) is True
    assert is_origin_allowed("http://evil.com", custom_settings) is False
    assert is_origin_allowed("https://attacker.localhost:3000", custom_settings) is False


def make_mock_request(headers: dict[str, str]) -> Request:
    """Create a minimal Starlette request mock with headers."""
    req = MagicMock(spec=Request)
    req.headers = Headers(headers)
    return req


def test_get_request_origin_prefers_origin_header() -> None:
    """Origin header takes precedence over Referer header."""
    req = make_mock_request({
        "Origin": "http://localhost:3000",
        "Referer": "https://app.supportflow.com/page",
    })
    assert get_request_origin(req) == "http://localhost:3000"


def test_get_request_origin_falls_back_to_referer() -> None:
    """Referer header is used when Origin header is absent."""
    req = make_mock_request({
        "Referer": "https://app.supportflow.com/page",
    })
    assert get_request_origin(req) == "https://app.supportflow.com"


# ---------------------------------------------------------------------------
# Client Transport Validation Tests
# ---------------------------------------------------------------------------


def test_validate_client_transport_browser_allowed(custom_settings: Settings) -> None:
    """Browser request with allowlisted Origin succeeds."""
    req = make_mock_request({"Origin": "http://localhost:3000"})
    is_browser = validate_client_transport(req, "browser", custom_settings)
    assert is_browser is True


def test_validate_client_transport_untrusted_origin_rejected(custom_settings: Settings) -> None:
    """Request with untrusted Origin returns 403 Forbidden regardless of client_type."""
    req = make_mock_request({"Origin": "http://attacker.com"})
    with pytest.raises(HTTPException) as exc_info:
        validate_client_transport(req, "browser", custom_settings)
    assert exc_info.value.status_code == 403

    with pytest.raises(HTTPException) as exc_info:
        validate_client_transport(req, "mobile", custom_settings)
    assert exc_info.value.status_code == 403


def test_validate_client_transport_browser_origin_with_mobile_rejected(custom_settings: Settings) -> None:
    """Request with valid browser Origin but client_type=mobile must be rejected with 400."""
    req = make_mock_request({"Origin": "http://localhost:3000"})
    with pytest.raises(HTTPException) as exc_info:
        validate_client_transport(req, "mobile", custom_settings)
    assert exc_info.value.status_code == 400
    assert "Browser requests cannot specify mobile or CLI" in exc_info.value.detail


def test_validate_client_transport_mobile_without_origin_allowed(custom_settings: Settings) -> None:
    """Mobile/CLI request without Origin headers succeeds in non-browser JSON mode."""
    req = make_mock_request({})
    is_browser = validate_client_transport(req, "mobile", custom_settings)
    assert is_browser is False

    is_cli = validate_client_transport(req, "cli", custom_settings)
    assert is_cli is False


def test_validate_client_transport_browser_without_origin_rejected(custom_settings: Settings) -> None:
    """Browser request without Origin header must be rejected with 400."""
    req = make_mock_request({})
    with pytest.raises(HTTPException) as exc_info:
        validate_client_transport(req, "browser", custom_settings)
    assert exc_info.value.status_code == 400
    assert "Browser client type requires Origin header" in exc_info.value.detail
