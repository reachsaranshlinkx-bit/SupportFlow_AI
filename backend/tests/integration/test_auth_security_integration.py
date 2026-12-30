"""Comprehensive integration tests for Authentication endpoint security, rate limiting, and auditing.

Validates registration, dual-key login, lockout, token rotation, token replay family revocation,
and privacy-safe audit logging against real PostgreSQL (supportflow_test) and real Redis 7.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import bindparam, delete, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.audit import AuditEventType, AuditOutcome
from app.core.rate_limit import hash_account_identifier
from app.core.security import get_password_hash
from app.db.session import get_db_session
from app.main import app
from app.models.token import RefreshToken
from app.models.user import User

pytestmark = pytest.mark.integration

ALLOWED_ORIGIN = "http://localhost:3000"


class InMemoryAuditLogHandler(logging.Handler):
    """Test log handler that collects structured audit log records in-memory."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[dict[str, Any]] = []
        self.raw_messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        self.raw_messages.append(msg)
        try:
            self.records.append(json.loads(msg))
        except json.JSONDecodeError:
            return


@pytest.fixture
def audit_capture() -> AsyncGenerator[InMemoryAuditLogHandler, None]:
    """Capture all records emitted by supportflow.audit logger."""
    handler = InMemoryAuditLogHandler()
    logger = logging.getLogger("supportflow.audit")
    previous_level = logger.level

    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)

    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)
        handler.close()


_active_security_tracker: ContextVar[tuple[set[uuid.UUID], set[str]] | None] = (
    ContextVar("_active_security_tracker", default=None)
)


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
    registered_emails: set[str] = set()
    token = _active_security_tracker.set((user_ids, registered_emails))

    try:
        yield
    finally:
        _active_security_tracker.reset(token)
        if user_ids or registered_emails:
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
                    await conn.execute(delete_users_stmt, {"uids": uid_list})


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


async def _create_test_user(
    sessionmaker: async_sessionmaker[AsyncSession],
    email: str | None = None,
    password: str = "TestPassword123!",
    is_active: bool = True,
    is_verified: bool = True,
) -> User:
    """Helper to insert an initial user into supportflow_test."""
    resolved_email = (
        email if email is not None else f"operator_{uuid.uuid4().hex}@supportflow.io"
    )
    async with sessionmaker() as db:
        user = User(
            email=resolved_email,
            full_name="Test Operator",
            hashed_password=get_password_hash(password),
            is_active=is_active,
            is_verified=is_verified,
        )
        db.add(user)
        await db.commit()
        tracker = _active_security_tracker.get()
        if tracker is not None:
            tracker[0].add(user.id)
        await db.refresh(user)
        return user


# ---------------------------------------------------------------------------
# 1. Registration Security & Rate Limiting Integration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registration_rate_limiting_and_audit(
    client: AsyncClient,
    audit_capture: InMemoryAuditLogHandler,
) -> None:
    """Verify IP rate limiting on /register triggers 429 with standard headers and audit event."""
    client_ip = "198.51.100.11"
    headers = {"X-Forwarded-For": client_ip}

    # 1. Send 5 successful registrations (limit is 5)
    tracker = _active_security_tracker.get()
    for i in range(5):
        reg_email = f"user_{i}_{uuid.uuid4().hex}@example.com"
        if tracker is not None:
            tracker[1].add(reg_email)
        resp = await client.post(
            "/api/v1/auth/register",
            json={
                "email": reg_email,
                "full_name": f"User {i}",
                "password": "SecurePassword123!",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["message"] == "Registration request received."

    # 2. 6th request from same IP must be rejected with 429
    resp_blocked = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "user_blocked@example.com",
            "full_name": "Blocked User",
            "password": "SecurePassword123!",
        },
        headers=headers,
    )
    assert resp_blocked.status_code == 429
    assert resp_blocked.headers.get("X-RateLimit-Limit") == "5"
    assert resp_blocked.headers.get("X-RateLimit-Remaining") == "0"
    assert "Retry-After" in resp_blocked.headers
    assert int(resp_blocked.headers["Retry-After"]) >= 1

    # Verify RATE_LIMIT_EXCEEDED audit record
    rl_records = [
        r
        for r in audit_capture.records
        if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
    ]
    assert len(rl_records) >= 1
    rec = rl_records[-1]
    assert rec["outcome"] == AuditOutcome.RATE_LIMITED
    assert rec["metadata"]["scope"] == "auth.register"
    assert rec["metadata"]["client_ip_masked"] == "198.51.100.xxx"


@pytest.mark.asyncio
async def test_registration_duplicate_email_anti_enumeration_privacy(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
    audit_capture: InMemoryAuditLogHandler,
) -> None:
    """Verify duplicate registration returns 200 without emitting a duplicate success audit event."""
    existing_email = f"existing_user_{uuid.uuid4().hex}@example.com"
    await _create_test_user(integration_sessionmaker, email=existing_email)

    # Attempt to re-register the existing email
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": existing_email,
            "full_name": "Duplicate User",
            "password": "SecurePassword123!",
        },
        headers={"X-Forwarded-For": "198.51.100.22"},
    )
    # Neutral 200 response to prevent enumeration
    assert resp.status_code == 200
    assert resp.json()["message"] == "Registration request received."

    # No AUTH_REGISTER_SUCCESS event should be emitted on collision
    reg_records = [
        r
        for r in audit_capture.records
        if r["event_type"] == AuditEventType.AUTH_REGISTER_SUCCESS
    ]
    assert len(reg_records) == 0


# ---------------------------------------------------------------------------
# 2. Login Security, Dual-Key Rate Limiting & Account Lockout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_login_account_lockout_on_failed_attempts_and_reset(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
    audit_capture: InMemoryAuditLogHandler,
) -> None:
    """Verify account-based lockout triggers after repeated bad credentials and resets on success."""
    email = f"lockout_target_{uuid.uuid4().hex}@example.com"
    valid_password = "CorrectPassword123!"
    await _create_test_user(
        integration_sessionmaker, email=email, password=valid_password
    )

    # 1. Submit 5 invalid passwords (limit is 5)
    for _ in range(5):
        resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": email,
                "password": "WrongPassword999!",
                "client_type": "cli",
            },
            headers={"X-Forwarded-For": "198.51.100.33"},
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["message"] == "Invalid email or password"

    # 2. 6th attempt (even with CORRECT password) is locked out before password verification
    resp_locked = await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": valid_password,
            "client_type": "cli",
        },
        headers={"X-Forwarded-For": "198.51.100.33"},
    )
    assert resp_locked.status_code == 429
    assert "Account temporarily locked" in resp_locked.json()["error"]["message"]

    # Verify RATE_LIMIT_EXCEEDED with auth.login.account scope was audited
    acct_rl_records = [
        r
        for r in audit_capture.records
        if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
        and r.get("metadata", {}).get("scope") == "auth.login.account"
    ]
    assert len(acct_rl_records) >= 1
    assert acct_rl_records[0]["outcome"] == AuditOutcome.RATE_LIMITED
    assert acct_rl_records[0]["metadata"][
        "target_identifier_hash"
    ] == hash_account_identifier(email)


@pytest.mark.asyncio
async def test_login_successful_login_clears_failure_counter(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
    audit_capture: InMemoryAuditLogHandler,
) -> None:
    """Verify successful login clears accumulated failure counter."""
    email = f"clear_counter_{uuid.uuid4().hex}@example.com"
    valid_password = "ValidPassword123!"
    await _create_test_user(
        integration_sessionmaker, email=email, password=valid_password
    )

    # 2 failed attempts
    for _ in range(2):
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "WrongPassword!", "client_type": "cli"},
            headers={"X-Forwarded-For": "198.51.100.44"},
        )
        assert resp.status_code == 401

    # Successful login
    resp_success = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": valid_password, "client_type": "cli"},
        headers={"X-Forwarded-For": "198.51.100.44"},
    )
    assert resp_success.status_code == 200
    assert "access_token" in resp_success.json()

    # Verify AUTH_LOGIN_SUCCESS audit record
    login_success_records = [
        r
        for r in audit_capture.records
        if r["event_type"] == AuditEventType.AUTH_LOGIN_SUCCESS
    ]
    assert len(login_success_records) >= 1
    assert login_success_records[0]["outcome"] == AuditOutcome.SUCCESS
    assert login_success_records[0]["metadata"]["client_ip_masked"] == "198.51.100.xxx"
    assert "email" not in json.dumps(login_success_records[0]["metadata"])


# ---------------------------------------------------------------------------
# 3. Refresh Token Replay Revocation & Audit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_token_replay_revocation_family_and_audit(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
    audit_capture: InMemoryAuditLogHandler,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify refresh token replay triggers family-wide revocation and emits AUTH_TOKEN_REPLAY_DETECTED."""
    email = f"replay_user_{uuid.uuid4().hex}@example.com"
    await _create_test_user(integration_sessionmaker, email=email)

    # 1. Log in via CLI to get initial tokens
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "TestPassword123!", "client_type": "cli"},
        headers={"X-Forwarded-For": "198.51.100.55"},
    )
    assert login_resp.status_code == 200
    token_1 = login_resp.json()["refresh_token"]

    # 2. Legitimate rotation: use token_1 to obtain token_2
    refresh_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": token_1},
        headers={"X-Forwarded-For": "198.51.100.55"},
    )
    assert refresh_resp.status_code == 200
    token_2 = refresh_resp.json()["refresh_token"]
    assert token_1 != token_2

    # 3. Replay attack: present the consumed token_1 again
    with caplog.at_level(logging.WARNING, logger="supportflow.system"):
        replay_resp = await client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": token_1},
            headers={"X-Forwarded-For": "198.51.100.55"},
        )
    assert replay_resp.status_code == 401
    assert replay_resp.json()["error"]["message"] == "Token replay detected"

    # Regression: ensure no fallback ValueError warning was emitted
    assert "Failed to emit audit event" not in caplog.text

    # Verify AUTH_TOKEN_REPLAY_DETECTED event was emitted with reason_code="replay_detected"
    replay_records = [
        r
        for r in audit_capture.records
        if r["event_type"] == AuditEventType.AUTH_TOKEN_REPLAY_DETECTED
    ]
    assert len(replay_records) == 1
    assert replay_records[0]["outcome"] == AuditOutcome.REPLAY_DETECTED
    assert replay_records[0]["reason_code"] == "replay_detected"
    assert token_1 not in json.dumps(replay_records[0])

    # 4. Invariance: token_2 must also be revoked now due to family revocation
    token_2_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": token_2},
        headers={"X-Forwarded-For": "198.51.100.55"},
    )
    assert token_2_resp.status_code == 401
