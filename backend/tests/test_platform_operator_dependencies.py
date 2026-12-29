"""Offline tests for platform operator authentication and authorization."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import (
    PlatformOperatorContext,
    get_current_platform_operator,
    require_platform_permission,
)
from app.models.platform_operator import PlatformOperatorPermission
from app.security.oidc import OIDCConfigurationError, OIDCDiscoveryError
from app.security.oidc_tokens import OIDCTokenError

pytestmark = pytest.mark.unit


ISSUER = "https://issuer.example/"
SUBJECT = "auth0|operator-123"
CLAIMS = {
    "iss": ISSUER,
    "sub": SUBJECT,
    "scope": "platform:access",
}


def make_credentials():
    return HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="test-token",
    )


def make_request(verifier=None):
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                platform_oidc_verifier=verifier,
            )
        )
    )


def make_db(row=None, grant=None):
    result = SimpleNamespace(
        one_or_none=lambda: row,
        scalar_one_or_none=lambda: grant,
    )
    return SimpleNamespace(
        execute=AsyncMock(return_value=result),
    )


def make_verifier(claims=None, error=None):
    verifier = SimpleNamespace(
        verify_access_token_profile=AsyncMock(
            return_value=claims if claims is not None else CLAIMS,
            side_effect=error,
        )
    )
    return verifier


def make_operator_row(
    *,
    disabled_at=None,
    deleted_at=None,
    is_active=True,
):
    identity = SimpleNamespace(disabled_at=disabled_at)
    user = SimpleNamespace(
        id="operator-user-id",
        deleted_at=deleted_at,
        is_active=is_active,
    )
    return identity, user


@pytest.mark.asyncio
async def test_missing_bearer_credentials_returns_401():
    db = make_db()

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(make_verifier()),
            None,
            db,
        )

    assert exc.value.status_code == 401
    db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_missing_oidc_verifier_returns_503():
    db = make_db()

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(),
            make_credentials(),
            db,
        )

    assert exc.value.status_code == 503
    db.execute.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (OIDCTokenError("Invalid token"), 401),
        (OIDCConfigurationError("Invalid configuration"), 503),
        (OIDCDiscoveryError("JWKS unavailable"), 503),
    ],
)
async def test_oidc_errors_are_mapped_to_http_errors(
    error,
    expected_status,
):
    verifier = make_verifier(error=error)

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(verifier),
            make_credentials(),
            make_db(),
        )

    assert exc.value.status_code == expected_status


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_claims",
    [
        {"iss": "", "sub": SUBJECT},
        {"iss": ISSUER, "sub": ""},
        {"iss": " " + ISSUER, "sub": SUBJECT},
        {"iss": ISSUER, "sub": " " + SUBJECT},
        {"iss": "x" * 513, "sub": SUBJECT},
        {"iss": ISSUER, "sub": "x" * 256},
        {"iss": None, "sub": SUBJECT},
        {"iss": ISSUER, "sub": None},
    ],
)
async def test_invalid_identity_claims_return_401(invalid_claims):
    verifier = make_verifier(claims=invalid_claims)
    db = make_db()

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(verifier),
            make_credentials(),
            db,
        )

    assert exc.value.status_code == 401
    db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_unprovisioned_identity_returns_403():
    verifier = make_verifier()

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(verifier),
            make_credentials(),
            make_db(row=None),
        )

    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_disabled_operator_identity_returns_403():
    identity, user = make_operator_row(disabled_at=datetime.now(UTC))
    verifier = make_verifier()

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(verifier),
            make_credentials(),
            make_db(row=(identity, user)),
        )

    assert exc.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("deleted_at", "is_active"),
    [
        (None, False),
        (datetime.now(UTC), True),
    ],
)
async def test_unavailable_user_returns_403(deleted_at, is_active):
    identity, user = make_operator_row(
        deleted_at=deleted_at,
        is_active=is_active,
    )

    with pytest.raises(HTTPException) as exc:
        await get_current_platform_operator(
            make_request(make_verifier()),
            make_credentials(),
            make_db(row=(identity, user)),
        )

    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_valid_operator_returns_platform_context():
    identity, user = make_operator_row()
    verifier = make_verifier()

    context = await get_current_platform_operator(
        make_request(verifier),
        make_credentials(),
        make_db(row=(identity, user)),
    )

    assert isinstance(context, PlatformOperatorContext)
    assert context.identity is identity
    assert context.user is user
    assert context.claims == CLAIMS

    verifier.verify_access_token_profile.assert_awaited_once_with("test-token")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "grant",
    [
        None,
        SimpleNamespace(
            granted_at=datetime.now(UTC) - timedelta(days=1),
            expires_at=datetime.now(UTC) + timedelta(days=1),
            revoked_at=datetime.now(UTC),
        ),
        SimpleNamespace(
            granted_at=datetime.now(UTC) - timedelta(days=2),
            expires_at=datetime.now(UTC) - timedelta(days=1),
            revoked_at=None,
        ),
        SimpleNamespace(
            granted_at=datetime.now(UTC) + timedelta(days=1),
            expires_at=datetime.now(UTC) + timedelta(days=2),
            revoked_at=None,
        ),
    ],
)
async def test_invalid_or_missing_permission_grant_returns_403(grant):
    context = SimpleNamespace(user=SimpleNamespace(id="operator-user-id"))

    checker = require_platform_permission(PlatformOperatorPermission.PURGE_PREVIEW)

    with pytest.raises(HTTPException) as exc:
        await checker(context, make_db(grant=grant))

    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_active_permission_grant_is_accepted():
    now = datetime.now(UTC)

    grant = SimpleNamespace(
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=1),
        revoked_at=None,
    )
    context = SimpleNamespace(user=SimpleNamespace(id="operator-user-id"))

    checker = require_platform_permission(PlatformOperatorPermission.PURGE_PREVIEW)

    result = await checker(context, make_db(grant=grant))

    assert result is context
