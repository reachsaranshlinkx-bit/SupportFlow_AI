"""Offline Unit Tests for FastAPI Authentication & Authorization Dependencies.

Tests:
- Missing Bearer credentials (None, empty, whitespace)
- Invalid JWT (malformed, bad signature, wrong scheme)
- Expired JWT (RFC-compliant expiration failure)
- Malformed UUID subject (fails gracefully with 401)
- Missing subject (fails gracefully with 401)
- Valid JWT for existing active/verified users
- Nonexistent user (401 with WWW-Authenticate header)
- Soft-deleted user (401 with WWW-Authenticate header)
- Inactive user rejected by get_current_active_user (403 Forbidden)
- Active user accepted by get_current_active_user
- Unverified user rejected by get_current_verified_user (403 Forbidden)
- Verified user accepted by get_current_verified_user
- FastAPI TestClient integration over HTTP pipeline verifying status codes and WWW-Authenticate headers
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_active_user,
    get_current_user,
    get_current_verified_user,
    http_bearer,
)
from app.core.config import settings
from app.core.token import create_access_token, get_jwt_signing_key
from app.db.session import get_db_session
from app.models.user import User

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _create_expired_jwt(user_id: uuid.UUID) -> str:
    """Create a signed JWT that has already expired."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "iat": now - timedelta(minutes=30),
        "exp": now - timedelta(minutes=15),
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "type": "access",
    }
    return jwt.encode(payload, get_jwt_signing_key(), algorithm=settings.JWT_ALGORITHM)


def _create_jwt_with_custom_claims(claims: dict) -> str:
    """Create a signed JWT with arbitrary custom claims for error testing."""
    now = datetime.now(timezone.utc)
    payload = {
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=15),
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "type": "access",
    }
    payload.update(claims)
    return jwt.encode(payload, get_jwt_signing_key(), algorithm=settings.JWT_ALGORITHM)


def _mock_db_with_user(user: User | None) -> AsyncMock:
    """Create a mock AsyncSession returning the specified user or None."""
    mock_db = AsyncMock(spec=AsyncSession)
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = user
    mock_db.execute.return_value = mock_result
    return mock_db


@pytest.fixture
def active_verified_user() -> User:
    """Fixture providing an active and verified user in memory."""
    return User(
        id=uuid.uuid4(),
        email="verified@example.com",
        full_name="Verified User",
        is_active=True,
        is_verified=True,
    )


@pytest.fixture
def inactive_user() -> User:
    """Fixture providing an inactive user in memory."""
    return User(
        id=uuid.uuid4(),
        email="inactive@example.com",
        full_name="Inactive User",
        is_active=False,
        is_verified=True,
    )


@pytest.fixture
def unverified_user() -> User:
    """Fixture providing an active but email-unverified user in memory."""
    return User(
        id=uuid.uuid4(),
        email="unverified@example.com",
        full_name="Unverified User",
        is_active=True,
        is_verified=False,
    )


@pytest.fixture
def soft_deleted_user() -> User:
    """Fixture providing a soft-deleted user in memory."""
    user = User(
        id=uuid.uuid4(),
        email="deleted@example.com",
        full_name="Deleted User",
        is_active=True,
        is_verified=True,
    )
    user.deleted_at = datetime.now(timezone.utc)
    return user


# ---------------------------------------------------------------------------
# Direct Unit Tests: get_current_user
# ---------------------------------------------------------------------------


class TestGetCurrentUserDirect:
    """Direct unit tests for the get_current_user dependency."""

    @pytest.mark.asyncio
    async def test_missing_credentials_none(self) -> None:
        """Missing credentials (auth_credentials=None) must raise 401 with WWW-Authenticate."""
        mock_db = AsyncMock(spec=AsyncSession)
        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=None, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "Not authenticated"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("empty_token", ["", "   "])
    async def test_empty_credentials_string(self, empty_token: str) -> None:
        """Empty or whitespace credentials must raise 401 with WWW-Authenticate."""
        mock_db = AsyncMock(spec=AsyncSession)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=empty_token)
        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_invalid_jwt_format(self) -> None:
        """Malformed JWT string must raise 401 with WWW-Authenticate."""
        mock_db = AsyncMock(spec=AsyncSession)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="invalid.token.here")
        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "Could not validate credentials"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_expired_jwt(self, active_verified_user: User) -> None:
        """Expired JWT must raise 401 with 'Token has expired' and WWW-Authenticate."""
        mock_db = _mock_db_with_user(active_verified_user)
        expired_token = _create_expired_jwt(active_verified_user.id)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=expired_token)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "Token has expired"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_malformed_uuid_subject(self) -> None:
        """Token with non-UUID subject claim must return 401 without raising 500."""
        mock_db = AsyncMock(spec=AsyncSession)
        token = _create_jwt_with_custom_claims({"sub": "not-a-valid-uuid-format"})
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "Could not validate credentials"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_missing_subject_claim(self) -> None:
        """Token lacking a subject claim must return 401 without raising 500."""
        mock_db = AsyncMock(spec=AsyncSession)
        # Construct JWT without sub claim
        now = datetime.now(timezone.utc)
        payload = {
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + timedelta(minutes=15),
            "iss": settings.JWT_ISSUER,
            "aud": settings.JWT_AUDIENCE,
            "type": "access",
        }
        token = jwt.encode(payload, get_jwt_signing_key(), algorithm=settings.JWT_ALGORITHM)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "Could not validate credentials"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_valid_jwt_existing_user_returns_user(self, active_verified_user: User) -> None:
        """Valid access token for an existing user must return the User instance."""
        mock_db = _mock_db_with_user(active_verified_user)
        token = create_access_token(active_verified_user.id)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

        result_user = await get_current_user(auth_credentials=credentials, db=mock_db)
        assert result_user == active_verified_user
        assert result_user.id == active_verified_user.id
        assert result_user.email == active_verified_user.email

    @pytest.mark.asyncio
    async def test_nonexistent_user_raises_401(self) -> None:
        """Valid token for an ID not found in database must return 401 with WWW-Authenticate."""
        nonexistent_id = uuid.uuid4()
        mock_db = _mock_db_with_user(None)
        token = create_access_token(nonexistent_id)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "User not found"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"

    @pytest.mark.asyncio
    async def test_soft_deleted_user_raises_401(self, soft_deleted_user: User) -> None:
        """Valid token for a soft-deleted user must return 401 with WWW-Authenticate."""
        # Query filter excludes deleted_at is not null
        mock_db = _mock_db_with_user(None)
        token = create_access_token(soft_deleted_user.id)
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_user(auth_credentials=credentials, db=mock_db)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_401_UNAUTHORIZED
        assert exc.detail == "User not found"
        assert exc.headers.get("WWW-Authenticate") == "Bearer"


# ---------------------------------------------------------------------------
# Direct Unit Tests: get_current_active_user & get_current_verified_user
# ---------------------------------------------------------------------------


class TestUserStatusDependenciesDirect:
    """Direct unit tests for account status and verification dependencies."""

    @pytest.mark.asyncio
    async def test_inactive_user_rejected(self, inactive_user: User) -> None:
        """Inactive user account must be rejected with 403 Forbidden."""
        with pytest.raises(HTTPException) as exc_info:
            await get_current_active_user(current_user=inactive_user)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_403_FORBIDDEN
        assert exc.detail == "Inactive user account"

    @pytest.mark.asyncio
    async def test_active_user_accepted(self, active_verified_user: User) -> None:
        """Active user account must be accepted by get_current_active_user."""
        user = await get_current_active_user(current_user=active_verified_user)
        assert user == active_verified_user
        assert user.is_active is True

    @pytest.mark.asyncio
    async def test_unverified_user_rejected(self, unverified_user: User) -> None:
        """Active but unverified user must be rejected with 403 Forbidden."""
        with pytest.raises(HTTPException) as exc_info:
            await get_current_verified_user(current_user=unverified_user)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_403_FORBIDDEN
        assert exc.detail == "Email verification required"

    @pytest.mark.asyncio
    async def test_verified_user_accepted(self, active_verified_user: User) -> None:
        """Active and email-verified user must be accepted by get_current_verified_user."""
        user = await get_current_verified_user(current_user=active_verified_user)
        assert user == active_verified_user
        assert user.is_verified is True


# ---------------------------------------------------------------------------
# FastAPI Route Pipeline Integration Tests via TestClient
# ---------------------------------------------------------------------------


class TestFastAPIPipelineIntegration:
    """FastAPI HTTP pipeline integration tests validating status codes and headers."""

    @pytest.fixture
    def test_app(self) -> FastAPI:
        """Construct an isolated ephemeral FastAPI app configured with dependency routes."""
        app = FastAPI(title="DependencyTestApp")

        @app.get("/test/identity")
        async def identity_route(user: User = Depends(get_current_user)) -> dict:
            return {"id": str(user.id), "email": user.email}

        @app.get("/test/me")
        async def me_route(user: User = Depends(get_current_active_user)) -> dict:
            return {"id": str(user.id), "email": user.email, "is_active": user.is_active}

        @app.get("/test/verified")
        async def verified_route(user: User = Depends(get_current_verified_user)) -> dict:
            return {"id": str(user.id), "is_verified": user.is_verified}

        return app

    def test_pipeline_missing_auth_header(self, test_app: FastAPI) -> None:
        """Request without Authorization header returns 401 with WWW-Authenticate: Bearer."""
        client = TestClient(test_app)
        res = client.get("/test/identity")

        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json()["detail"] == "Not authenticated"

    def test_pipeline_invalid_scheme(self, test_app: FastAPI) -> None:
        """Request with non-Bearer scheme returns 401 with WWW-Authenticate: Bearer."""
        client = TestClient(test_app)
        res = client.get("/test/identity", headers={"Authorization": "Basic dXNlcjpwYXNz"})

        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"

    def test_pipeline_invalid_token_signature(self, test_app: FastAPI) -> None:
        """Request with corrupted or tampered token returns 401 with WWW-Authenticate: Bearer."""
        client = TestClient(test_app)
        res = client.get("/test/identity", headers={"Authorization": "Bearer corrupted.token.value"})

        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json()["detail"] == "Could not validate credentials"

    def test_pipeline_expired_token(self, test_app: FastAPI, active_verified_user: User) -> None:
        """Request with expired token returns 401 with WWW-Authenticate: Bearer."""
        expired_jwt = _create_expired_jwt(active_verified_user.id)

        # Override DB session dependency
        mock_db = _mock_db_with_user(active_verified_user)
        test_app.dependency_overrides[get_db_session] = lambda: mock_db

        client = TestClient(test_app)
        res = client.get("/test/identity", headers={"Authorization": f"Bearer {expired_jwt}"})

        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json()["detail"] == "Token has expired"

        test_app.dependency_overrides.clear()

    def test_pipeline_nonexistent_user(self, test_app: FastAPI) -> None:
        """Request with valid token for nonexistent user returns 401."""
        nonexistent_id = uuid.uuid4()
        token = create_access_token(nonexistent_id)

        mock_db = _mock_db_with_user(None)
        test_app.dependency_overrides[get_db_session] = lambda: mock_db

        client = TestClient(test_app)
        res = client.get("/test/identity", headers={"Authorization": f"Bearer {token}"})

        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json()["detail"] == "User not found"

        test_app.dependency_overrides.clear()

    def test_pipeline_active_verified_user_accesses_all_levels(
        self,
        test_app: FastAPI,
        active_verified_user: User,
    ) -> None:
        """Active verified user successfully accesses identity, me, and verified endpoints."""
        token = create_access_token(active_verified_user.id)
        mock_db = _mock_db_with_user(active_verified_user)
        test_app.dependency_overrides[get_db_session] = lambda: mock_db

        client = TestClient(test_app)
        headers = {"Authorization": f"Bearer {token}"}

        # 1. /test/identity (get_current_user)
        res_identity = client.get("/test/identity", headers=headers)
        assert res_identity.status_code == status.HTTP_200_OK
        assert res_identity.json() == {"id": str(active_verified_user.id), "email": active_verified_user.email}

        # 2. /test/me (get_current_active_user)
        res_me = client.get("/test/me", headers=headers)
        assert res_me.status_code == status.HTTP_200_OK
        assert res_me.json() == {
            "id": str(active_verified_user.id),
            "email": active_verified_user.email,
            "is_active": True,
        }

        # 3. /test/verified (get_current_verified_user)
        res_verified = client.get("/test/verified", headers=headers)
        assert res_verified.status_code == status.HTTP_200_OK
        assert res_verified.json() == {"id": str(active_verified_user.id), "is_verified": True}

        test_app.dependency_overrides.clear()

    def test_pipeline_inactive_user_rejected_from_me_with_403(
        self,
        test_app: FastAPI,
        inactive_user: User,
    ) -> None:
        """Inactive user requesting /test/me (using get_current_active_user) must receive HTTP 403."""
        token = create_access_token(inactive_user.id)
        mock_db = _mock_db_with_user(inactive_user)
        test_app.dependency_overrides[get_db_session] = lambda: mock_db

        client = TestClient(test_app)
        headers = {"Authorization": f"Bearer {token}"}

        res_me = client.get("/test/me", headers=headers)
        assert res_me.status_code == status.HTTP_403_FORBIDDEN
        assert res_me.json()["detail"] == "Inactive user account"

        test_app.dependency_overrides.clear()

    def test_pipeline_inactive_user_accesses_identity_but_blocked_from_me_and_verified(
        self,
        test_app: FastAPI,
        inactive_user: User,
    ) -> None:
        """Inactive user resolves via get_current_user (/test/identity), but 403 on /test/me and /test/verified."""
        token = create_access_token(inactive_user.id)
        mock_db = _mock_db_with_user(inactive_user)
        test_app.dependency_overrides[get_db_session] = lambda: mock_db

        client = TestClient(test_app)
        headers = {"Authorization": f"Bearer {token}"}

        # /test/identity -> 200 (authenticated via get_current_user)
        res_identity = client.get("/test/identity", headers=headers)
        assert res_identity.status_code == status.HTTP_200_OK

        # /test/me -> 403 Forbidden (get_current_active_user rejects inactive account)
        res_me = client.get("/test/me", headers=headers)
        assert res_me.status_code == status.HTTP_403_FORBIDDEN
        assert res_me.json()["detail"] == "Inactive user account"

        # /test/verified -> 403 Forbidden (get_current_verified_user rejects inactive account)
        res_verified = client.get("/test/verified", headers=headers)
        assert res_verified.status_code == status.HTTP_403_FORBIDDEN
        assert res_verified.json()["detail"] == "Inactive user account"

        test_app.dependency_overrides.clear()

    def test_pipeline_unverified_user_accesses_me_but_blocked_from_verified(
        self,
        test_app: FastAPI,
        unverified_user: User,
    ) -> None:
        """Unverified active user succeeds on /test/me, but 403 Forbidden on /test/verified."""
        token = create_access_token(unverified_user.id)
        mock_db = _mock_db_with_user(unverified_user)
        test_app.dependency_overrides[get_db_session] = lambda: mock_db

        client = TestClient(test_app)
        headers = {"Authorization": f"Bearer {token}"}

        # /test/identity -> 200 (authenticated)
        res_identity = client.get("/test/identity", headers=headers)
        assert res_identity.status_code == status.HTTP_200_OK

        # /test/me -> 200 (active user allowed on /me even if email unverified)
        res_me = client.get("/test/me", headers=headers)
        assert res_me.status_code == status.HTTP_200_OK

        # /test/verified -> 403 Forbidden (requires email verification)
        res_verified = client.get("/test/verified", headers=headers)
        assert res_verified.status_code == status.HTTP_403_FORBIDDEN
        assert res_verified.json()["detail"] == "Email verification required"

        test_app.dependency_overrides.clear()
