"""PostgreSQL integration tests for SupportFlow Authentication API Endpoints.

Tests end-to-end HTTP authentication lifecycles using the real FastAPI application,
ASGITransport, and real PostgreSQL database (supportflow_test).

Covers:
- Section A: User registration, upfront Argon2id hashing, anti-enumeration, and concurrent submissions.
- Section B: Browser login, dual transport, HttpOnly refresh cookies, CSRF cookies, and Origin enforcement.
- Section C: Mobile/CLI login, JSON token delivery without cookies.
- Section D: Browser refresh token rotation, replay detection, family revocation, and CSRF validation.
- Section E: Mobile/CLI refresh token rotation and replay handling.
- Section F: Browser logout, CSRF protection, and cookie clearance.
- Section G: Mobile/CLI logout.
- Section H: Access token post-logout validity semantics.
- Section I: GET /api/v1/auth/me profile resolution, unverified user isolation, and workspace membership filtering.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import bindparam, delete, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api.auth import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    REFRESH_COOKIE_NAME,
    create_csrf_token,
)
from app.core.config import settings
from app.core.security import get_password_hash
from app.core.token import create_access_token, hash_refresh_token
from app.db.session import get_db_session
from app.main import app
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.token import RefreshToken
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.integration

ALLOWED_ORIGIN = "http://localhost:3000"
UNTRUSTED_ORIGIN = "http://evil.com"


# ---------------------------------------------------------------------------
# Fixtures and Cleanup
# ---------------------------------------------------------------------------


_active_auth_tracker: ContextVar[
    tuple[set[uuid.UUID], set[uuid.UUID], set[str]] | None
] = ContextVar("_active_auth_tracker", default=None)


@pytest_asyncio.fixture(autouse=True)
async def cleanup_database_tables(
    test_engine: AsyncEngine,
) -> AsyncGenerator[None, None]:
    """Verify supportflow_test identity and clean up only records created by the current test."""
    async with test_engine.connect() as conn:
        db_name = await conn.scalar(text("SELECT current_database();"))
        if db_name != "supportflow_test":
            raise RuntimeError(
                f"Safety violation: integration tests connected to '{db_name}'!"
            )

    user_ids: set[uuid.UUID] = set()
    workspace_ids: set[uuid.UUID] = set()
    registered_emails: set[str] = set()
    token = _active_auth_tracker.set((user_ids, workspace_ids, registered_emails))

    try:
        yield
    finally:
        _active_auth_tracker.reset(token)
        if user_ids or workspace_ids or registered_emails:
            async with test_engine.begin() as conn:
                db_name = await conn.scalar(text("SELECT current_database();"))
                if db_name != "supportflow_test":
                    raise RuntimeError(
                        f"Safety violation: refusing cleanup on '{db_name}'!"
                    )

                if registered_emails:
                    norm_emails = [e.strip().lower() for e in registered_emails]
                    rows = (
                        await conn.execute(
                            select(User.id).where(
                                func.lower(User.email).in_(norm_emails)
                            )
                        )
                    ).all()
                    user_ids.update(row[0] for row in rows)

                if user_ids:
                    uid_list = list(user_ids)
                    await conn.execute(
                        delete(RefreshToken).where(RefreshToken.user_id.in_(uid_list))
                    )
                    await conn.execute(
                        delete(WorkspaceMembership).where(
                            WorkspaceMembership.user_id.in_(uid_list)
                        )
                    )

                if workspace_ids:
                    ws_list = list(workspace_ids)
                    await conn.execute(
                        delete(WorkspaceMembership).where(
                            WorkspaceMembership.workspace_id.in_(ws_list)
                        )
                    )
                    await conn.execute(
                        delete(Workspace).where(Workspace.id.in_(ws_list))
                    )

                if user_ids:
                    delete_users_stmt = text(
                        """
                        DELETE FROM users AS u
                        WHERE u.id = ANY(:uids)
                        AND NOT EXISTS (
                            SELECT 1
                            FROM knowledge_document_upload_archive_events AS e
                            WHERE e.actor_user_id = u.id
                        )
                        AND NOT EXISTS (
                            SELECT 1
                            FROM platform_operator_audit_events AS e
                            WHERE e.actor_user_id = u.id
                            OR e.target_user_id = u.id
                        );
                        """
                    ).bindparams(bindparam("uids", type_=ARRAY(PG_UUID(as_uuid=True))))
                    await conn.execute(delete_users_stmt, {"uids": list(user_ids)})


@pytest_asyncio.fixture
async def integration_sessionmaker(
    test_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Provide an async session factory bound strictly to supportflow_test."""
    return async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest_asyncio.fixture
async def client(
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    """Provide an AsyncClient making HTTP requests against the real FastAPI app with isolated sessions."""

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with integration_sessionmaker() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    app.dependency_overrides[get_db_session] = override_get_db_session

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as http_client:
        yield http_client

    app.dependency_overrides.pop(get_db_session, None)


async def _create_user_in_db(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    email: str,
    password: str = "StrongP@ss123!",
    full_name: str = "Test User",
    is_active: bool = True,
    is_verified: bool = False,
    deleted_at: datetime | None = None,
) -> User:
    """Helper to persist a user directly to PostgreSQL."""
    async with sessionmaker_obj() as db:
        hashed = get_password_hash(password)
        user = User(
            email=email.strip().lower(),
            full_name=full_name.strip(),
            hashed_password=hashed,
            is_active=is_active,
            is_verified=is_verified,
            deleted_at=deleted_at,
        )
        db.add(user)
        await db.commit()
        tracker = _active_auth_tracker.get()
        if tracker is not None:
            tracker[0].add(user.id)
        await db.refresh(user)
        return user


# ---------------------------------------------------------------------------
# Section A: User Registration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registration_success(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Successful registration creates a user with is_active=True, is_verified=False, and Argon2 hash."""
    unique_suffix = uuid.uuid4().hex
    raw_email = f"NewUser-{unique_suffix}@SupportFlow.IO "
    expected_email = f"newuser-{unique_suffix}@supportflow.io"
    payload = {
        "email": raw_email,
        "password": "SecureP@ssw0rd123!",
        "full_name": " Jane Doe ",
    }
    tracker = _active_auth_tracker.get()
    if tracker is not None:
        tracker[2].add(payload["email"])
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["message"] == "Registration request received."

    # Verify database persistence
    async with integration_sessionmaker() as db:
        stmt = select(User).where(User.email == expected_email)
        user = (await db.execute(stmt)).scalar_one_or_none()
        assert user is not None
        assert user.full_name == "Jane Doe"
        assert user.is_active is True
        assert user.is_verified is False
        assert user.hashed_password.startswith("$argon2id$")
        assert user.hashed_password != payload["password"]


@pytest.mark.asyncio
async def test_registration_existing_email_anti_enumeration(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Submitting an existing email returns the exact same neutral response and creates no duplicate."""
    await _create_user_in_db(
        integration_sessionmaker,
        email="existing@supportflow.io",
        full_name="Original Name",
    )

    payload = {
        "email": "existing@supportflow.io",
        "password": "AnotherP@ssword123!",
        "full_name": "Duplicate Impostor",
    }
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 200
    assert response.json()["message"] == "Registration request received."

    # Verify only one user exists with original data unchanged
    async with integration_sessionmaker() as db:
        stmt = select(User).where(User.email == "existing@supportflow.io")
        users = (await db.execute(stmt)).scalars().all()
        assert len(users) == 1
        assert users[0].full_name == "Original Name"


@pytest.mark.asyncio
async def test_registration_concurrent_duplicate_submissions(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Concurrent duplicate registrations with separate connections result in exactly one account created."""
    shared_email = f"concurrent_race_{uuid.uuid4().hex}@supportflow.io"
    payload = {
        "email": shared_email,
        "password": "RaceConditionP@ss1!",
        "full_name": "Race User",
    }

    # Issue 5 concurrent registration requests
    tracker = _active_auth_tracker.get()
    if tracker is not None:
        tracker[2].add(payload["email"])
    tasks = [client.post("/api/v1/auth/register", json=payload) for _ in range(5)]
    responses = await asyncio.gather(*tasks)

    for resp in responses:
        assert resp.status_code == 200
        assert resp.json()["message"] == "Registration request received."

    async with integration_sessionmaker() as db:
        stmt = select(User).where(User.email == shared_email)
        records = (await db.execute(stmt)).scalars().all()
        assert len(records) == 1


@pytest.mark.asyncio
async def test_registration_weak_password_rejected(client: AsyncClient) -> None:
    """Registration requests with weak passwords fail validation with 422."""
    weak_payloads = [
        {"email": "user1@sf.io", "password": "short1!", "full_name": "Short Pass"},
        {
            "email": "user2@sf.io",
            "password": "NoDigitsOrSpecialPass",
            "full_name": "No Digits",
        },
        {
            "email": "user3@sf.io",
            "password": "1234567890!@#$",
            "full_name": "No Letters",
        },
    ]
    for p in weak_payloads:
        resp = await client.post("/api/v1/auth/register", json=p)
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == 422


# ---------------------------------------------------------------------------
# Section B: Browser Login
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_browser_login_success(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Browser login issues access token, CSRF token, and HttpOnly refresh cookie; raw refresh omitted from JSON."""
    user = await _create_user_in_db(
        integration_sessionmaker,
        email="browser_login@sf.io",
        password="ValidPassword123!",
        full_name="Browser User",
    )

    login_payload = {
        "email": "browser_login@sf.io",
        "password": "ValidPassword123!",
        "client_type": "browser",
    }
    headers = {"Origin": ALLOWED_ORIGIN}
    response = await client.post(
        "/api/v1/auth/login", json=login_payload, headers=headers
    )

    assert response.status_code == 200
    body = response.json()

    assert "access_token" in body
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 900
    assert body["refresh_token"] is None  # Raw refresh token must never appear in JSON
    assert body["csrf_token"] is not None
    assert len(body["csrf_token"].split(".")) == 4
    assert body["user"]["email"] == "browser_login@sf.io"
    assert body["user"]["id"] == str(user.id)

    # Inspect cookies
    cookies = response.cookies
    assert REFRESH_COOKIE_NAME in cookies
    assert CSRF_COOKIE_NAME in cookies

    # Check Set-Cookie headers for security attributes
    set_cookie_headers = response.headers.get_list("set-cookie")
    refresh_header = next(h for h in set_cookie_headers if REFRESH_COOKIE_NAME in h)
    csrf_header = next(h for h in set_cookie_headers if CSRF_COOKIE_NAME in h)

    assert "httponly" in refresh_header.lower()
    assert "path=/api/v1/auth" in refresh_header.lower()
    assert "samesite=lax" in refresh_header.lower()

    assert "path=/" in csrf_header.lower()
    assert "httponly" not in csrf_header.lower()
    assert "samesite=lax" in csrf_header.lower()


@pytest.mark.asyncio
async def test_browser_login_untrusted_origin_rejected(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Login with an untrusted Origin header is rejected with 403 Forbidden."""
    await _create_user_in_db(
        integration_sessionmaker,
        email="test_origin@sf.io",
        password="ValidPassword123!",
    )

    payload = {
        "email": "test_origin@sf.io",
        "password": "ValidPassword123!",
        "client_type": "browser",
    }
    resp = await client.post(
        "/api/v1/auth/login", json=payload, headers={"Origin": UNTRUSTED_ORIGIN}
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["message"] == "Untrusted origin or referer"


@pytest.mark.asyncio
async def test_browser_login_origin_with_mobile_client_type_rejected(
    client: AsyncClient,
) -> None:
    """Request carrying browser Origin but claiming client_type='mobile' is rejected with 400."""
    payload = {
        "email": "test@sf.io",
        "password": "Password123!",
        "client_type": "mobile",
    }
    resp = await client.post(
        "/api/v1/auth/login", json=payload, headers={"Origin": ALLOWED_ORIGIN}
    )
    assert resp.status_code == 400
    assert (
        "Browser requests cannot specify mobile or CLI"
        in resp.json()["error"]["message"]
    )


@pytest.mark.asyncio
async def test_browser_login_credential_failures(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Invalid password and nonexistent user return identical generic 401."""
    await _create_user_in_db(
        integration_sessionmaker,
        email="user_fail@sf.io",
        password="CorrectPassword123!",
    )

    # 1. Invalid password
    resp1 = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "user_fail@sf.io",
            "password": "WrongPassword123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert resp1.status_code == 401
    assert resp1.json()["error"]["message"] == "Invalid email or password"

    # 2. Nonexistent user
    resp2 = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "nonexistent@sf.io",
            "password": "AnyPassword123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert resp2.status_code == 401
    assert resp2.json()["error"]["message"] == "Invalid email or password"


@pytest.mark.asyncio
async def test_browser_login_inactive_user_returns_403(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Correct credentials for an inactive account return 403 Forbidden."""
    await _create_user_in_db(
        integration_sessionmaker,
        email="inactive@sf.io",
        password="CorrectPassword123!",
        is_active=False,
    )

    resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "inactive@sf.io",
            "password": "CorrectPassword123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["message"] == "Inactive user account"


@pytest.mark.asyncio
async def test_browser_login_soft_deleted_user_returns_401(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Soft-deleted users cannot log in and receive generic 401."""
    await _create_user_in_db(
        integration_sessionmaker,
        email="deleted@sf.io",
        password="CorrectPassword123!",
        deleted_at=datetime.now(UTC),
    )

    resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "deleted@sf.io",
            "password": "CorrectPassword123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["message"] == "Invalid email or password"


# ---------------------------------------------------------------------------
# Section C: Mobile / CLI Login
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mobile_cli_login_success(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Mobile/CLI login without Origin delivers raw refresh token in JSON without cookies."""
    for client_type in ("mobile", "cli"):
        email = f"{client_type}_user@sf.io"
        await _create_user_in_db(
            integration_sessionmaker, email=email, password="ValidPassword123!"
        )

        resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": email,
                "password": "ValidPassword123!",
                "client_type": client_type,
            },
        )
        assert resp.status_code == 200
        data = resp.json()

        assert "access_token" in data
        assert data["refresh_token"] is not None
        assert len(data["refresh_token"]) >= 42
        assert data["csrf_token"] is None
        assert REFRESH_COOKIE_NAME not in resp.cookies
        assert CSRF_COOKIE_NAME not in resp.cookies


# ---------------------------------------------------------------------------
# Section D: Browser Refresh Token Rotation & CSRF
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_browser_refresh_success(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Valid cookie refresh rotates single-use refresh token and renews CSRF token."""
    await _create_user_in_db(
        integration_sessionmaker, email="refresh_user@sf.io", password="Password123!"
    )

    # 1. Login
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "refresh_user@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    initial_csrf = login_resp.json()["csrf_token"]
    initial_refresh_cookie = login_resp.cookies[REFRESH_COOKIE_NAME]

    # 2. Refresh
    client.cookies.set(REFRESH_COOKIE_NAME, initial_refresh_cookie)
    client.cookies.set(CSRF_COOKIE_NAME, initial_csrf)

    refresh_headers = {
        "Origin": ALLOWED_ORIGIN,
        CSRF_HEADER_NAME: initial_csrf,
    }

    refresh_resp = await client.post("/api/v1/auth/refresh", headers=refresh_headers)

    assert refresh_resp.status_code == 200
    data = refresh_resp.json()
    assert "access_token" in data
    assert data["refresh_token"] is None
    assert data["csrf_token"] is not None
    assert data["csrf_token"] != initial_csrf

    new_refresh_cookie = refresh_resp.cookies[REFRESH_COOKIE_NAME]
    assert new_refresh_cookie != initial_refresh_cookie


@pytest.mark.asyncio
async def test_browser_refresh_origin_validation(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Cookie refresh without Origin or with untrusted Origin returns 403."""
    await _create_user_in_db(
        integration_sessionmaker, email="orig_chk@sf.io", password="Password123!"
    )
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "orig_chk@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    csrf_tok = login_resp.json()["csrf_token"]
    client.cookies.set(REFRESH_COOKIE_NAME, login_resp.cookies[REFRESH_COOKIE_NAME])
    client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)

    # Missing Origin
    resp1 = await client.post(
        "/api/v1/auth/refresh", headers={CSRF_HEADER_NAME: csrf_tok}
    )
    assert resp1.status_code == 403

    # Untrusted Origin
    resp2 = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": UNTRUSTED_ORIGIN, CSRF_HEADER_NAME: csrf_tok},
    )
    assert resp2.status_code == 403


@pytest.mark.asyncio
async def test_browser_refresh_csrf_token_validations(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """CSRF header missing, mismatched, tampered, expired, or future-dated returns 403."""
    await _create_user_in_db(
        integration_sessionmaker, email="csrf_fail@sf.io", password="Password123!"
    )
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "csrf_fail@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    valid_csrf = login_resp.json()["csrf_token"]
    raw_refresh = login_resp.cookies[REFRESH_COOKIE_NAME]

    # 1. Missing header
    client.cookies.set(REFRESH_COOKIE_NAME, raw_refresh)
    client.cookies.set(CSRF_COOKIE_NAME, valid_csrf)
    r1 = await client.post("/api/v1/auth/refresh", headers={"Origin": ALLOWED_ORIGIN})
    assert r1.status_code == 403

    # 2. Header and cookie mismatch
    r2 = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: "different_csrf_token"},
    )
    assert r2.status_code == 403

    # 3. Tampered signature
    parts = valid_csrf.split(".")
    tampered_sig = ("1" if parts[3][0] != "1" else "0") + parts[3][1:]
    tampered_csrf = f"{parts[0]}.{parts[1]}.{parts[2]}.{tampered_sig}"
    client.cookies.set(CSRF_COOKIE_NAME, tampered_csrf)
    r3 = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: tampered_csrf},
    )
    assert r3.status_code == 403

    # 4. Expired timestamp (> 7 days)
    old_ts = int(time.time() - 8 * 86400)
    fam_id = uuid.UUID(parts[1])
    expired_csrf = create_csrf_token(fam_id, timestamp=old_ts)
    client.cookies.set(CSRF_COOKIE_NAME, expired_csrf)
    r4 = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: expired_csrf},
    )
    assert r4.status_code == 403

    # 5. Future-dated timestamp (> 60s)
    future_ts = int(time.time() + 1000)
    future_csrf = create_csrf_token(fam_id, timestamp=future_ts)
    client.cookies.set(CSRF_COOKIE_NAME, future_csrf)
    r5 = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: future_csrf},
    )
    assert r5.status_code == 403

    # 6. Family mismatch
    other_fam = uuid.uuid4()
    mismatched_fam_csrf = create_csrf_token(other_fam)
    client.cookies.set(CSRF_COOKIE_NAME, mismatched_fam_csrf)
    r6 = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: mismatched_fam_csrf},
    )
    assert r6.status_code == 403


@pytest.mark.asyncio
async def test_browser_refresh_cookie_takes_precedence_over_json_body(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Cookie transport takes precedence; any conflicting refresh token in JSON body is ignored."""
    await _create_user_in_db(
        integration_sessionmaker, email="precedence@sf.io", password="Password123!"
    )
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "precedence@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    csrf_tok = login_resp.json()["csrf_token"]
    client.cookies.set(REFRESH_COOKIE_NAME, login_resp.cookies[REFRESH_COOKIE_NAME])
    client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)

    resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": "conflicting_dummy_json_token"},
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: csrf_tok},
    )
    assert resp.status_code == 200
    assert resp.json()["refresh_token"] is None


@pytest.mark.asyncio
async def test_browser_refresh_replay_attack_invalidates_family_and_commits(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Replaying a revoked refresh token returns 401 and persists family-wide revocation to database."""
    await _create_user_in_db(
        integration_sessionmaker, email="replay_test@sf.io", password="Password123!"
    )

    # 1. Login
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "replay_test@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    token1_raw = login_resp.cookies[REFRESH_COOKIE_NAME]
    csrf1 = login_resp.json()["csrf_token"]

    # 2. Legitimate rotation (token1 -> token2)
    client.cookies.set(REFRESH_COOKIE_NAME, token1_raw)
    client.cookies.set(CSRF_COOKIE_NAME, csrf1)
    rot_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: csrf1},
    )
    assert rot_resp.status_code == 200
    token2_raw = rot_resp.cookies[REFRESH_COOKIE_NAME]

    # Verify token1 is revoked and token2 is active in DB
    async with integration_sessionmaker() as db:
        h1 = hash_refresh_token(token1_raw)
        h2 = hash_refresh_token(token2_raw)
        r1 = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_hash == h1))
        ).scalar_one()
        r2 = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_hash == h2))
        ).scalar_one()
        assert r1.is_revoked is True
        assert r2.is_revoked is False
        family_id = r1.family_id

    # 3. Attacker replays stale token1
    client.cookies.set(REFRESH_COOKIE_NAME, token1_raw)
    client.cookies.set(CSRF_COOKIE_NAME, csrf1)
    replay_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: csrf1},
    )
    assert replay_resp.status_code == 401
    assert replay_resp.json()["error"]["message"] == "Token replay detected"

    # 4. Verify in an independent database session that entire family is revoked
    async with integration_sessionmaker() as db:
        family_tokens = (
            (
                await db.execute(
                    select(RefreshToken).where(RefreshToken.family_id == family_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(family_tokens) == 2
        for t in family_tokens:
            assert t.is_revoked is True


@pytest.mark.asyncio
async def test_browser_refresh_expired_and_unknown_tokens(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Expired tokens and unknown tokens return 401."""
    await _create_user_in_db(
        integration_sessionmaker, email="expired_tok@sf.io", password="Password123!"
    )

    # 1. Login and artificially expire token in DB
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "expired_tok@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    raw_tok = login_resp.cookies[REFRESH_COOKIE_NAME]
    csrf = login_resp.json()["csrf_token"]

    async with integration_sessionmaker() as db:
        tok_hash = hash_refresh_token(raw_tok)
        rec = (
            await db.execute(
                select(RefreshToken).where(RefreshToken.token_hash == tok_hash)
            )
        ).scalar_one()
        rec.expires_at = datetime.now(UTC) - timedelta(hours=1)
        await db.commit()

    # Attempt refresh on expired token
    client.cookies.set(REFRESH_COOKIE_NAME, raw_tok)
    client.cookies.set(CSRF_COOKIE_NAME, csrf)
    exp_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: csrf},
    )
    assert exp_resp.status_code == 401
    assert exp_resp.json()["error"]["message"] == "Refresh token has expired"

    # Unknown token
    unknown_csrf = create_csrf_token(uuid.uuid4())
    client.cookies.set(REFRESH_COOKIE_NAME, "unknown_opaque_token_string")
    client.cookies.set(CSRF_COOKIE_NAME, unknown_csrf)
    unk_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: unknown_csrf},
    )
    assert unk_resp.status_code == 401


# ---------------------------------------------------------------------------
# Section E: Mobile / CLI Refresh
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mobile_refresh_success_and_replay(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Mobile JSON refresh rotates successfully; replaying revoked token revokes family."""
    await _create_user_in_db(
        integration_sessionmaker, email="mobile_ref@sf.io", password="Password123!"
    )

    # 1. Mobile login
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "mobile_ref@sf.io",
            "password": "Password123!",
            "client_type": "mobile",
        },
    )
    raw_tok1 = login_resp.json()["refresh_token"]

    # 2. Rotate via JSON body
    ref_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": raw_tok1},
    )
    assert ref_resp.status_code == 200
    raw_tok2 = ref_resp.json()["refresh_token"]
    assert raw_tok2 != raw_tok1
    assert REFRESH_COOKIE_NAME not in ref_resp.cookies

    # 3. Replay raw_tok1
    replay_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": raw_tok1},
    )
    assert replay_resp.status_code == 401
    assert replay_resp.json()["error"]["message"] == "Token replay detected"


# ---------------------------------------------------------------------------
# Section F: Browser Logout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_browser_logout_success(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Browser logout revokes refresh token in database and clears session cookies."""
    await _create_user_in_db(
        integration_sessionmaker, email="logout_user@sf.io", password="Password123!"
    )

    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "logout_user@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    raw_refresh = login_resp.cookies[REFRESH_COOKIE_NAME]
    csrf = login_resp.json()["csrf_token"]

    client.cookies.set(REFRESH_COOKIE_NAME, raw_refresh)
    client.cookies.set(CSRF_COOKIE_NAME, csrf)

    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: csrf},
    )
    assert logout_resp.status_code == 200
    assert logout_resp.json()["message"] == "Successfully logged out"

    # Verify cookies deleted
    del_headers = logout_resp.headers.get_list("set-cookie")
    assert any(
        "max-age=0" in h.lower() and REFRESH_COOKIE_NAME in h for h in del_headers
    )
    assert any("max-age=0" in h.lower() and CSRF_COOKIE_NAME in h for h in del_headers)

    # Verify token revoked in DB
    async with integration_sessionmaker() as db:
        tok_hash = hash_refresh_token(raw_refresh)
        rec = (
            await db.execute(
                select(RefreshToken).where(RefreshToken.token_hash == tok_hash)
            )
        ).scalar_one()
        assert rec.is_revoked is True


@pytest.mark.asyncio
async def test_browser_logout_security_checks(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Browser logout validates Origin, missing CSRF, tampered signature, and unknown tokens."""
    await _create_user_in_db(
        integration_sessionmaker, email="logout_sec@sf.io", password="Password123!"
    )
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "logout_sec@sf.io",
            "password": "Password123!",
            "client_type": "browser",
        },
        headers={"Origin": ALLOWED_ORIGIN},
    )
    raw_refresh = login_resp.cookies[REFRESH_COOKIE_NAME]
    csrf = login_resp.json()["csrf_token"]

    client.cookies.set(REFRESH_COOKIE_NAME, raw_refresh)
    client.cookies.set(CSRF_COOKIE_NAME, csrf)

    # Missing Origin -> 403
    r1 = await client.post("/api/v1/auth/logout", headers={CSRF_HEADER_NAME: csrf})
    assert r1.status_code == 403

    # Untrusted Origin -> 403
    r2 = await client.post(
        "/api/v1/auth/logout",
        headers={"Origin": UNTRUSTED_ORIGIN, CSRF_HEADER_NAME: csrf},
    )
    assert r2.status_code == 403

    # Missing CSRF header -> 403
    r3 = await client.post("/api/v1/auth/logout", headers={"Origin": ALLOWED_ORIGIN})
    assert r3.status_code == 403

    # Tampered signature -> 403
    parts = csrf.split(".")
    tampered_sig = ("0" if parts[3][0] != "0" else "1") + parts[3][1:]
    tampered_csrf = f"{parts[0]}.{parts[1]}.{parts[2]}.{tampered_sig}"
    client.cookies.set(CSRF_COOKIE_NAME, tampered_csrf)
    r4 = await client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ALLOWED_ORIGIN, CSRF_HEADER_NAME: tampered_csrf},
    )
    assert r4.status_code == 403


# ---------------------------------------------------------------------------
# Section G: Mobile / CLI Logout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mobile_logout_success(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Mobile logout revokes refresh token via JSON body without cookies."""
    await _create_user_in_db(
        integration_sessionmaker, email="mob_logout@sf.io", password="Password123!"
    )

    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "mob_logout@sf.io",
            "password": "Password123!",
            "client_type": "mobile",
        },
    )
    raw_refresh = login_resp.json()["refresh_token"]

    client.cookies.clear()
    resp = await client.post("/api/v1/auth/logout", json={"refresh_token": raw_refresh})
    assert resp.status_code == 200
    assert resp.json()["message"] == "Successfully logged out"

    async with integration_sessionmaker() as db:
        tok_hash = hash_refresh_token(raw_refresh)
        rec = (
            await db.execute(
                select(RefreshToken).where(RefreshToken.token_hash == tok_hash)
            )
        ).scalar_one()
        assert rec.is_revoked is True


# ---------------------------------------------------------------------------
# Section H: Access Token Logout Semantics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_access_token_remains_valid_until_expiry_following_logout(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Already-issued access JWT remains valid following logout, while revoked refresh cannot be rotated."""
    user = await _create_user_in_db(
        integration_sessionmaker,
        email="jwt_semantics@sf.io",
        password="Password123!",
        is_active=True,
    )

    login_resp = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "jwt_semantics@sf.io",
            "password": "Password123!",
            "client_type": "mobile",
        },
    )
    access_token = login_resp.json()["access_token"]
    refresh_token = login_resp.json()["refresh_token"]

    # Logout
    client.cookies.clear()
    logout_resp = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": refresh_token}
    )
    assert logout_resp.status_code == 200

    # 1. Access token still accesses GET /me successfully
    me_resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["id"] == str(user.id)

    # 2. But refresh token is revoked and cannot be rotated
    ref_resp = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refresh_token}
    )
    assert ref_resp.status_code == 401


# ---------------------------------------------------------------------------
# Section I: Current User Profile (GET /me)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_me_verified_user_with_active_workspaces(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Verified user retrieves profile and active memberships; suspended and deleted workspaces are filtered."""
    async with integration_sessionmaker() as db:
        user = User(
            email="verified_me@sf.io",
            full_name="Verified Me",
            hashed_password=get_password_hash("Password123!"),
            is_active=True,
            is_verified=True,
        )
        ws_active = Workspace(name="Active Workspace", slug="active-ws")
        ws_suspended = Workspace(name="Suspended Workspace", slug="suspended-ws")
        ws_deleted = Workspace(
            name="Deleted Workspace",
            slug="deleted-ws",
            deleted_at=datetime.now(UTC),
        )

        db.add_all([user, ws_active, ws_suspended, ws_deleted])
        await db.flush()

        m_active = WorkspaceMembership(
            workspace_id=ws_active.id,
            user_id=user.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        m_suspended = WorkspaceMembership(
            workspace_id=ws_suspended.id,
            user_id=user.id,
            role=WorkspaceRole.VIEWER,
            status=MembershipStatus.SUSPENDED,
        )
        m_deleted = WorkspaceMembership(
            workspace_id=ws_deleted.id,
            user_id=user.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.ACTIVE,
        )
        db.add_all([m_active, m_suspended, m_deleted])
        await db.commit()
        user_id = user.id
        tracker = _active_auth_tracker.get()
        if tracker is not None:
            tracker[0].add(user_id)
            tracker[1].update({ws_active.id, ws_suspended.id, ws_deleted.id})

    token = create_access_token(user_id=user_id, settings_obj=settings)

    resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200
    data = resp.json()

    assert data["id"] == str(user_id)
    assert data["email"] == "verified_me@sf.io"
    assert data["full_name"] == "Verified Me"
    assert data["is_active"] is True
    assert data["is_verified"] is True
    assert "hashed_password" not in data  # Never expose hashed password

    workspaces = data["workspaces"]
    assert len(workspaces) == 1
    assert workspaces[0]["workspace_slug"] == "active-ws"
    assert workspaces[0]["role"] == "owner"
    assert workspaces[0]["status"] == "active"


@pytest.mark.asyncio
async def test_get_me_unverified_active_user_returns_empty_workspaces(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Unverified active user receives workspaces=[] without querying memberships."""
    async with integration_sessionmaker() as db:
        user = User(
            email="unverified_me@sf.io",
            full_name="Unverified Me",
            hashed_password=get_password_hash("Password123!"),
            is_active=True,
            is_verified=False,
        )
        ws = Workspace(name="Some Workspace", slug="some-ws")
        db.add_all([user, ws])
        await db.flush()

        m = WorkspaceMembership(
            workspace_id=ws.id,
            user_id=user.id,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        db.add(m)
        await db.commit()
        user_id = user.id
        tracker = _active_auth_tracker.get()
        if tracker is not None:
            tracker[0].add(user_id)
            tracker[1].add(ws.id)

    token = create_access_token(user_id=user_id, settings_obj=settings)

    resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_verified"] is False
    assert data["workspaces"] == []


@pytest.mark.asyncio
async def test_get_me_inactive_and_auth_failure_cases(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """GET /me rejects inactive accounts (403), missing tokens (401), invalid tokens (401), and soft-deleted users (401)."""
    # 1. Inactive user -> 403
    inactive_user = await _create_user_in_db(
        integration_sessionmaker,
        email="me_inactive@sf.io",
        is_active=False,
        is_verified=True,
    )
    inact_token = create_access_token(user_id=inactive_user.id, settings_obj=settings)
    r1 = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {inact_token}"}
    )
    assert r1.status_code == 403
    assert r1.json()["error"]["message"] == "Inactive user account"

    # 2. Missing token -> 401
    r2 = await client.get("/api/v1/auth/me")
    assert r2.status_code == 401
    assert "Bearer" in r2.headers.get("WWW-Authenticate", "")

    # 3. Invalid token signature -> 401
    r3 = await client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"}
    )
    assert r3.status_code == 401
    assert "Bearer" in r3.headers.get("WWW-Authenticate", "")

    # 4. Soft-deleted user -> 401
    del_user = await _create_user_in_db(
        integration_sessionmaker,
        email="me_del@sf.io",
        is_active=True,
        is_verified=True,
        deleted_at=datetime.now(UTC),
    )
    del_token = create_access_token(user_id=del_user.id, settings_obj=settings)
    r4 = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {del_token}"}
    )
    assert r4.status_code == 401
    assert "Bearer" in r4.headers.get("WWW-Authenticate", "")
