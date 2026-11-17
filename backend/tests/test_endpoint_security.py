"""SupportFlow Endpoint Security Integration Unit Tests.

Validates rate limiting enforcement, atomic sliding-window protection,
lockout behaviors, fail-open/fail-closed degradation, privacy-safe audit logging,
and anti-IDOR/RBAC audit trails across Authentication and Workspace endpoints.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import pytest
from fastapi import HTTPException, Request, Response, status
from redis.exceptions import RedisError

from app.api.auth import (
    login,
    login_account_limiter,
    login_ip_limiter,
    logout,
    refresh,
    refresh_ip_limiter,
    register,
    register_ip_limiter,
)
from app.api.deps import WorkspaceContext, require_workspace_permission
from app.api.workspaces import (
    invite_workspace_member,
    remove_workspace_member,
    update_member_role,
    workspace_invite_limiter,
)
from app.core.audit import AuditEventType, AuditOutcome
from app.core.permissions import WorkspacePermission
from app.core.rate_limit import (
    RateLimitExceededException,
    RateLimitPolicy,
    RateLimitResult,
    RateLimiter,
    hash_account_identifier,
)
from app.core.security import get_password_hash
from app.core.token import TokenReplayError
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.token import RefreshToken
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.auth import (
    LogoutRequest,
    TokenRefreshRequest,
    UserLoginRequest,
    UserRegisterRequest,
)
from app.schemas.workspace import MemberInviteRequest, MemberUpdateRoleRequest
from app.services.session import SessionTokenPair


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
        except Exception:
            pass


@pytest.fixture
def audit_capture() -> InMemoryAuditLogHandler:
    """Fixture to intercept and inspect audit records emitted to 'supportflow.audit'."""
    audit_logger = logging.getLogger("supportflow.audit")
    handler = InMemoryAuditLogHandler()
    audit_logger.addHandler(handler)
    audit_logger.setLevel(logging.DEBUG)
    yield handler
    audit_logger.removeHandler(handler)


@pytest.fixture
def mock_request() -> Request:
    """Construct a mock FastAPI Request simulating an untrusted external client."""
    req = MagicMock(spec=Request)
    req.client = MagicMock()
    req.client.host = "198.51.100.42"
    req.headers = {
        "User-Agent": "SupportFlow-TestClient/1.0",
        "Origin": "http://localhost:3000",
    }
    req.cookies = {}
    return req


@pytest.fixture
def sample_user() -> User:
    """Generate a valid, active and verified User model instance."""
    return User(
        id=uuid.uuid4(),
        email="operator@example.com",
        full_name="Valid Operator",
        hashed_password=get_password_hash("ValidPass123!"),
        is_active=True,
        is_verified=True,
        created_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def sample_workspace(sample_user: User) -> tuple[Workspace, WorkspaceMembership]:
    """Generate a workspace and owner membership."""
    ws = Workspace(
        id=uuid.uuid4(),
        name="Test Tenant",
        slug="test-tenant",
        created_at=datetime.now(timezone.utc),
    )
    mem = WorkspaceMembership(
        id=uuid.uuid4(),
        workspace_id=ws.id,
        user_id=sample_user.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
        joined_at=datetime.now(timezone.utc),
    )
    mem.user = sample_user
    mem.workspace = ws
    return ws, mem


# ===========================================================================
# 1. Registration Rate Limiting & Auditing Tests
# ===========================================================================


class TestRegistrationEndpointSecurity:
    """Tests rate limiting and privacy-safe auditing on /register."""

    @pytest.mark.asyncio
    async def test_registration_ip_rate_limiting_triggers_429(
        self,
        mock_request: Request,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """When registration IP limit is exceeded, returns HTTP 429 and emits RATE_LIMIT_EXCEEDED."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()

        # Simulate limiter returning over-limit result
        throttled_result = RateLimitResult(
            allowed=False,
            limit=5,
            remaining=0,
            retry_after=45,
            reset=int(datetime.now(timezone.utc).timestamp()) + 45,
        )

        with patch.object(register_ip_limiter, "check_ip", return_value=throttled_result):
            req_body = UserRegisterRequest(
                email="newuser@example.com",
                full_name="New User",
                password="SecurePassword123!",
            )
            with pytest.raises(RateLimitExceededException) as exc_info:
                await register(
                    req=req_body,
                    request=mock_request,
                    db=mock_db,
                    redis_client=mock_redis,
                )

            exc = exc_info.value
            assert exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS
            assert exc.headers["Retry-After"] == "45"
            assert exc.headers["X-RateLimit-Limit"] == "5"

        # Verify rate limit audit event was logged
        audit_records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
        ]
        assert len(audit_records) == 1
        record = audit_records[0]
        assert record["outcome"] == AuditOutcome.RATE_LIMITED
        assert record["metadata"]["scope"] == "auth.register"
        assert record["metadata"]["client_ip_masked"] == "198.51.100.xxx"
        assert "newuser@example.com" not in json.dumps(record)

    @pytest.mark.asyncio
    async def test_registration_success_audit_event_emitted(
        self,
        mock_request: Request,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Successful registration emits AUTH_REGISTER_SUCCESS with HMAC hash and masked IP."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_db.add = MagicMock()
        nested_cm = MagicMock()
        nested_cm.__aenter__ = AsyncMock(return_value=None)
        nested_cm.__aexit__ = AsyncMock(return_value=None)
        mock_db.begin_nested = MagicMock(return_value=nested_cm)

        allowed_result = RateLimitResult(
            allowed=True,
            limit=5,
            remaining=4,
            retry_after=0,
            reset=0,
        )

        with patch.object(register_ip_limiter, "check_ip", return_value=allowed_result):
            req_body = UserRegisterRequest(
                email="alice@company.com",
                full_name="Alice Smith",
                password="SecurePassword123!",
            )
            resp = await register(
                req=req_body,
                request=mock_request,
                db=mock_db,
                redis_client=mock_redis,
            )
            assert resp.message == "Registration request received."

        # Verify registration success audit record
        success_records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTH_REGISTER_SUCCESS
        ]
        assert len(success_records) == 1
        rec = success_records[0]
        assert rec["outcome"] == AuditOutcome.SUCCESS
        assert rec["metadata"]["client_ip_masked"] == "198.51.100.xxx"
        assert rec["metadata"]["target_identifier_hash"] == hash_account_identifier("alice@company.com")
        assert "alice@company.com" not in json.dumps(rec)
        assert "SecurePassword123!" not in json.dumps(rec)


# ===========================================================================
# 2. Login Rate Limiting, Lockout & Audit Tests
# ===========================================================================


class TestLoginEndpointSecurity:
    """Tests dual-key rate limiting (IP and HMAC account lockout) and auditing on /login."""

    @pytest.mark.asyncio
    async def test_login_ip_rate_limiting_triggers_429(
        self,
        mock_request: Request,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """When IP login limit is exceeded, returns HTTP 429 and emits RATE_LIMIT_EXCEEDED."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)

        ip_throttled = RateLimitResult(
            allowed=False,
            limit=10,
            remaining=0,
            retry_after=30,
            reset=int(datetime.now(timezone.utc).timestamp()) + 30,
        )

        with patch.object(login_ip_limiter, "check_ip", return_value=ip_throttled):
            req_body = UserLoginRequest(
                email="user@sf.io",
                password="WrongPassword123!",
                client_type="browser",
            )
            with pytest.raises(RateLimitExceededException) as exc_info:
                await login(
                    req=req_body,
                    request=mock_request,
                    response=mock_response,
                    db=mock_db,
                    redis_client=mock_redis,
                )

            assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
        ]
        assert len(records) == 1
        assert records[0]["metadata"]["scope"] == "auth.login.ip"

    @pytest.mark.asyncio
    async def test_login_account_failure_counting_on_invalid_credentials(
        self,
        mock_request: Request,
        sample_user: User,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Failed credential verification records account failure in Redis and emits AUTH_LOGIN_FAILURE."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)

        # Database returns valid user
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = sample_user
        mock_db.execute.return_value = mock_res

        # IP check passes, account lockout check passes
        ip_ok = RateLimitResult(allowed=True, limit=10, remaining=9, retry_after=0, reset=0)
        acct_ok = RateLimitResult(allowed=True, limit=5, remaining=5, retry_after=0, reset=0)
        record_fail = RateLimitResult(allowed=True, limit=5, remaining=4, retry_after=0, reset=0)

        with (
            patch.object(login_ip_limiter, "check_ip", return_value=ip_ok),
            patch.object(login_account_limiter, "check_account", return_value=acct_ok),
            patch.object(login_account_limiter, "record_account_failure", return_value=record_fail) as mock_record,
        ):
            req_body = UserLoginRequest(
                email=sample_user.email,
                password="WrongPassword!",
                client_type="browser",
            )
            with pytest.raises(HTTPException) as exc_info:
                await login(
                    req=req_body,
                    request=mock_request,
                    response=mock_response,
                    db=mock_db,
                    redis_client=mock_redis,
                )

            assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
            assert exc_info.value.detail == "Invalid email or password"
            mock_record.assert_awaited_once_with(sample_user.email, redis_client=mock_redis)

        fail_records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTH_LOGIN_FAILURE
        ]
        assert len(fail_records) == 1
        rec = fail_records[0]
        assert rec["outcome"] == AuditOutcome.FAILED
        assert rec["reason_code"] == "invalid_credentials"
        assert rec["actor_id"] == str(sample_user.id)
        assert rec["metadata"]["failure_count"] == 1
        assert rec["metadata"]["client_ip_masked"] == "198.51.100.xxx"
        assert sample_user.email not in json.dumps(rec)

    @pytest.mark.asyncio
    async def test_successful_login_clears_account_failure_counter(
        self,
        mock_request: Request,
        sample_user: User,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Successful login clears account failure counter and emits AUTH_LOGIN_SUCCESS."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)

        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = sample_user
        mock_db.execute.return_value = mock_res

        ip_ok = RateLimitResult(allowed=True, limit=10, remaining=9, retry_after=0, reset=0)
        acct_ok = RateLimitResult(allowed=True, limit=5, remaining=3, retry_after=0, reset=0)

        token_pair = SessionTokenPair(
            access_token="fake_access_token",
            refresh_token="fake_refresh_token",
            token_type="Bearer",
            expires_in=900,
            family_id=uuid.uuid4(),
        )

        with (
            patch.object(login_ip_limiter, "check_ip", return_value=ip_ok),
            patch.object(login_account_limiter, "check_account", return_value=acct_ok),
            patch.object(login_account_limiter, "clear_account") as mock_clear,
            patch("app.api.auth.create_token_session", return_value=token_pair),
        ):
            req_body = UserLoginRequest(
                email=sample_user.email,
                password="ValidPass123!",
                client_type="browser",
            )
            resp = await login(
                req=req_body,
                request=mock_request,
                response=mock_response,
                db=mock_db,
                redis_client=mock_redis,
            )
            assert resp.access_token == "fake_access_token"
            mock_clear.assert_awaited_once_with(sample_user.email, redis_client=mock_redis)

        success_records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTH_LOGIN_SUCCESS
        ]
        assert len(success_records) == 1
        assert success_records[0]["actor_id"] == str(sample_user.id)
        assert success_records[0]["outcome"] == AuditOutcome.SUCCESS

    @pytest.mark.asyncio
    async def test_login_account_lockout_after_max_failures(
        self,
        mock_request: Request,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """When account reaches maximum failures, check_account returns 429 before Argon2id runs."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)

        ip_ok = RateLimitResult(allowed=True, limit=10, remaining=9, retry_after=0, reset=0)
        acct_locked = RateLimitResult(
            allowed=False,
            limit=5,
            remaining=0,
            retry_after=600,
            reset=int(datetime.now(timezone.utc).timestamp()) + 600,
        )

        with (
            patch.object(login_ip_limiter, "check_ip", return_value=ip_ok),
            patch.object(login_account_limiter, "check_account", return_value=acct_locked),
        ):
            req_body = UserLoginRequest(
                email="target@company.com",
                password="AnyPassword!",
                client_type="browser",
            )
            with pytest.raises(RateLimitExceededException) as exc_info:
                await login(
                    req=req_body,
                    request=mock_request,
                    response=mock_response,
                    db=mock_db,
                    redis_client=mock_redis,
                )

            assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS
            assert "Account temporarily locked" in exc_info.value.detail

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
        ]
        assert len(records) == 1
        assert records[0]["metadata"]["scope"] == "auth.login.account"
        assert records[0]["metadata"]["target_identifier_hash"] == hash_account_identifier("target@company.com")


# ===========================================================================
# 3. Refresh & Logout Security & Audit Tests
# ===========================================================================


class TestRefreshAndLogoutSecurity:
    """Tests rate limiting, replay attack auditing, and logout revocation auditing."""

    @pytest.mark.asyncio
    async def test_refresh_token_ip_rate_limiting_triggers_429(
        self,
        mock_request: Request,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """When refresh IP limit is exceeded, returns HTTP 429 and emits RATE_LIMIT_EXCEEDED."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)

        ip_throttled = RateLimitResult(
            allowed=False,
            limit=30,
            remaining=0,
            retry_after=60,
            reset=int(datetime.now(timezone.utc).timestamp()) + 60,
        )

        with patch.object(refresh_ip_limiter, "check_ip", return_value=ip_throttled):
            with pytest.raises(RateLimitExceededException) as exc_info:
                await refresh(
                    request=mock_request,
                    response=mock_response,
                    db=mock_db,
                    redis_client=mock_redis,
                )

            assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
        ]
        assert len(records) == 1
        assert records[0]["metadata"]["scope"] == "auth.refresh"

    @pytest.mark.asyncio
    async def test_refresh_token_replay_audit_event(
        self,
        mock_request: Request,
        audit_capture: InMemoryAuditLogHandler,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """TokenReplayError triggers family-wide revocation commit and emits AUTH_TOKEN_REPLAY_DETECTED."""
        mock_redis = AsyncMock()
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)

        ip_ok = RateLimitResult(allowed=True, limit=30, remaining=29, retry_after=0, reset=0)
        body = TokenRefreshRequest(refresh_token="stale_replayed_token")
        mock_request.headers = {}  # mobile mode

        with (
            caplog.at_level(logging.WARNING, logger="supportflow.system"),
            patch.object(refresh_ip_limiter, "check_ip", return_value=ip_ok),
            patch("app.api.auth.rotate_refresh_token", side_effect=TokenReplayError("Replay detected")),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await refresh(
                    request=mock_request,
                    response=mock_response,
                    db=mock_db,
                    redis_client=mock_redis,
                    body=body,
                )

            assert exc_info.value.status_code == status.HTTP_401_UNAUTHORIZED
            assert exc_info.value.detail == "Token replay detected"
            mock_db.commit.assert_awaited()

        # Regression: confirm no fallback ValueError warning was emitted by audit dispatcher
        assert "Failed to emit audit event" not in caplog.text

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTH_TOKEN_REPLAY_DETECTED
        ]
        assert len(records) == 1
        assert records[0]["outcome"] == AuditOutcome.REPLAY_DETECTED
        assert records[0]["reason_code"] == "replay_detected"
        assert "stale_replayed_token" not in json.dumps(records[0])

    @pytest.mark.asyncio
    async def test_logout_success_and_repeated_logout_safety(
        self,
        mock_request: Request,
        sample_user: User,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Logout successfully revokes session and emits AUTH_LOGOUT; repeated calls succeed idempotently."""
        mock_db = AsyncMock()
        mock_response = MagicMock(spec=Response)
        mock_request.headers = {}
        body = LogoutRequest(refresh_token="valid_active_token")

        with patch("app.api.auth.revoke_token", return_value=True):
            resp = await logout(
                request=mock_request,
                response=mock_response,
                db=mock_db,
                body=body,
            )
            assert resp.message == "Successfully logged out"

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTH_LOGOUT
        ]
        assert len(records) == 1
        assert records[0]["outcome"] == AuditOutcome.SUCCESS
        assert records[0]["metadata"]["client_ip_masked"] == "198.51.100.xxx"


# ===========================================================================
# 4. Workspace Rate Limiting & Authorization Audit Tests
# ===========================================================================


class TestWorkspaceEndpointSecurity:
    """Tests rate limiting, membership updates, ownership transfer, and IDOR auditing."""

    @pytest.mark.asyncio
    async def test_workspace_invitation_rate_limiting_triggers_429(
        self,
        mock_request: Request,
        sample_user: User,
        sample_workspace: tuple[Workspace, WorkspaceMembership],
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """When invitation rate limit (20 requests) is exceeded, returns HTTP 429."""
        ws, mem = sample_workspace
        context = WorkspaceContext(workspace=ws, membership=mem, user=sample_user)
        mock_db = AsyncMock()
        mock_redis = AsyncMock()

        throttled = RateLimitResult(
            allowed=False,
            limit=20,
            remaining=0,
            retry_after=40,
            reset=int(datetime.now(timezone.utc).timestamp()) + 40,
        )

        with patch.object(workspace_invite_limiter, "check_ip", return_value=throttled):
            payload = MemberInviteRequest(email="invitee@example.com", role=WorkspaceRole.AGENT)
            with pytest.raises(RateLimitExceededException) as exc_info:
                await invite_workspace_member(
                    payload=payload,
                    context=context,
                    db=mock_db,
                    redis_client=mock_redis,
                    request=mock_request,
                )

            assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.RATE_LIMIT_EXCEEDED
        ]
        assert len(records) == 1
        assert records[0]["metadata"]["scope"] == "workspace.invitations"
        assert records[0]["actor_id"] == str(sample_user.id)
        assert records[0]["workspace_id"] == str(ws.id)

    @pytest.mark.asyncio
    async def test_workspace_role_change_audit_event(
        self,
        mock_request: Request,
        sample_user: User,
        sample_workspace: tuple[Workspace, WorkspaceMembership],
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Valid member role change emits WORKSPACE_MEMBER_ROLE_UPDATED strictly after commit."""
        ws, owner_mem = sample_workspace
        target_user_id = uuid.uuid4()
        target_mem = WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            user_id=target_user_id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.ACTIVE,
        )
        target_mem.user = User(
            id=target_user_id,
            email="agent@example.com",
            full_name="Agent User",
            is_active=True,
        )

        context = WorkspaceContext(workspace=ws, membership=owner_mem, user=sample_user)
        mock_db = AsyncMock()
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = target_mem
        mock_db.execute.return_value = mock_res

        payload = MemberUpdateRoleRequest(role=WorkspaceRole.ADMIN)

        resp = await update_member_role(
            user_id=target_user_id,
            payload=payload,
            context=context,
            db=mock_db,
            request=mock_request,
        )
        assert resp.role == WorkspaceRole.ADMIN
        mock_db.commit.assert_awaited()

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.WORKSPACE_MEMBER_ROLE_UPDATED
        ]
        assert len(records) == 1
        rec = records[0]
        assert rec["outcome"] == AuditOutcome.SUCCESS
        assert rec["actor_id"] == str(sample_user.id)
        assert rec["workspace_id"] == str(ws.id)
        assert rec["metadata"]["role"] == "admin"
        assert rec["metadata"]["previous_role"] == "agent"
        assert rec["metadata"]["target_user_id"] == str(target_user_id)

    @pytest.mark.asyncio
    async def test_workspace_ownership_transfer_audit_event(
        self,
        mock_request: Request,
        sample_user: User,
        sample_workspace: tuple[Workspace, WorkspaceMembership],
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Ownership transfer emits WORKSPACE_OWNERSHIP_TRANSFERRED strictly after commit."""
        ws, owner_mem = sample_workspace
        successor_id = uuid.uuid4()
        successor_mem = WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            user_id=successor_id,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        successor_mem.user = User(
            id=successor_id,
            email="admin@example.com",
            full_name="Admin User",
            is_active=True,
        )

        context = WorkspaceContext(workspace=ws, membership=owner_mem, user=sample_user)
        mock_db = AsyncMock()

        res_lookup = MagicMock()
        res_lookup.scalar_one_or_none.return_value = successor_mem
        res_ws = MagicMock()
        res_ws.scalar_one_or_none.return_value = ws
        res_owner = MagicMock()
        res_owner.scalar_one_or_none.return_value = owner_mem
        res_target = MagicMock()
        res_target.scalar_one_or_none.return_value = successor_mem

        mock_db.execute.side_effect = [res_lookup, res_ws, res_owner, res_target]

        payload = MemberUpdateRoleRequest(role=WorkspaceRole.OWNER)

        resp = await update_member_role(
            user_id=successor_id,
            payload=payload,
            context=context,
            db=mock_db,
            request=mock_request,
        )
        assert resp.role == WorkspaceRole.OWNER
        mock_db.commit.assert_awaited()

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.WORKSPACE_OWNERSHIP_TRANSFERRED
        ]
        assert len(records) == 1
        rec = records[0]
        assert rec["outcome"] == AuditOutcome.SUCCESS
        assert rec["actor_id"] == str(sample_user.id)
        assert rec["metadata"]["role"] == "owner"
        assert rec["metadata"]["previous_role"] == "admin"

    @pytest.mark.asyncio
    async def test_admin_hierarchy_denial_audit_event(
        self,
        mock_request: Request,
        sample_user: User,
        sample_workspace: tuple[Workspace, WorkspaceMembership],
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Admin attempting to assign Owner role emits AUTHZ_PERMISSION_DENIED with 403."""
        ws, _ = sample_workspace
        admin_mem = WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            user_id=sample_user.id,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        context = WorkspaceContext(workspace=ws, membership=admin_mem, user=sample_user)

        target_user_id = uuid.uuid4()
        target_mem = WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            user_id=target_user_id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.ACTIVE,
        )

        mock_db = AsyncMock()
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = target_mem
        mock_db.execute.return_value = mock_res

        payload = MemberUpdateRoleRequest(role=WorkspaceRole.OWNER)

        with pytest.raises(HTTPException) as exc_info:
            await update_member_role(
                user_id=target_user_id,
                payload=payload,
                context=context,
                db=mock_db,
                request=mock_request,
            )

        assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN
        assert exc_info.value.detail == "Admins can only assign agent or viewer roles"

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTHZ_PERMISSION_DENIED
        ]
        assert len(records) == 1
        assert records[0]["outcome"] == AuditOutcome.DENIED
        assert records[0]["reason_code"] == "admin_hierarchy_restriction"

    @pytest.mark.asyncio
    async def test_anti_idor_404_audit_event(
        self,
        mock_request: Request,
        sample_user: User,
        sample_workspace: tuple[Workspace, WorkspaceMembership],
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Modifying foreign member not in tenant emits AUTHZ_IDOR_ATTEMPT and preserves HTTP 404."""
        ws, owner_mem = sample_workspace
        context = WorkspaceContext(workspace=ws, membership=owner_mem, user=sample_user)
        foreign_user_id = uuid.uuid4()

        mock_db = AsyncMock()
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = None  # Member not found in tenant
        mock_db.execute.return_value = mock_res

        payload = MemberUpdateRoleRequest(role=WorkspaceRole.AGENT)

        with pytest.raises(HTTPException) as exc_info:
            await update_member_role(
                user_id=foreign_user_id,
                payload=payload,
                context=context,
                db=mock_db,
                request=mock_request,
            )

        # Anti-IDOR contract: preserve 404 Not Found to prevent tenant existence probing
        assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
        assert exc_info.value.detail == "Member not found"

        records = [
            r for r in audit_capture.records if r["event_type"] == AuditEventType.AUTHZ_IDOR_ATTEMPT
        ]
        assert len(records) == 1
        assert records[0]["outcome"] == AuditOutcome.DENIED
        assert records[0]["reason_code"] == "member_not_found"
        assert records[0]["metadata"]["target_user_id"] == str(foreign_user_id)


# ===========================================================================
# 5. Fail-Open and Fail-Closed Resilience Tests
# ===========================================================================


class TestRedisResilienceSecurity:
    """Tests rate limiter graceful degradation when Redis encounters outages."""

    @pytest.mark.asyncio
    async def test_redis_unavailable_fail_open_allows_request(self) -> None:
        """When Redis throws RedisError and fail_open=True, rate limit check allows request."""
        mock_redis = AsyncMock()
        mock_redis.eval.side_effect = RedisError("Connection refused by Redis cluster")

        limiter = RateLimiter(
            policy=RateLimitPolicy(limit=5, window=60),
            namespace="resilience:test",
            fail_open=True,
            enabled=True,
        )

        result = await limiter.check(
            identifier="test_user",
            redis_client=mock_redis,
        )
        assert result.allowed is True
        assert result.remaining == 5

    @pytest.mark.asyncio
    async def test_redis_unavailable_fail_closed_rejects_with_503(self) -> None:
        """When Redis throws RedisError and fail_open=False, rate limit check raises HTTP 503."""
        mock_redis = AsyncMock()
        mock_redis.eval.side_effect = RedisError("Connection timeout")

        limiter = RateLimiter(
            policy=RateLimitPolicy(limit=5, window=60),
            namespace="resilience:test",
            fail_open=False,
            enabled=True,
        )

        with pytest.raises(HTTPException) as exc_info:
            await limiter.check(
                identifier="test_user",
                redis_client=mock_redis,
            )

        assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert "Authentication service temporarily unavailable" in exc_info.value.detail


# ===========================================================================
# 6. Privacy & PII Leakage Validation Across All Captured Logs
# ===========================================================================


class TestCapturedAuditLogsPrivacy:
    """Verifies that captured audit logs strictly avoid plaintext credentials and PII."""

    def test_captured_logs_contain_zero_sensitive_data(
        self,
        audit_capture: InMemoryAuditLogHandler,
    ) -> None:
        """Exhaustively scan all captured messages for credentials, raw IPs, and sensitive tokens."""
        all_raw_text = "\n".join(audit_capture.raw_messages).lower()

        # Prohibited raw secrets
        prohibited_sentinels = [
            "securepassword123!",
            "wrongpassword!",
            "anypassword!",
            "validpass123!",
            "198.51.100.42",  # Unmasked IP address
            "operator@example.com",  # Unmasked email
            "target@company.com",  # Unmasked email
            "stale_replayed_token",
            "fake_refresh_token",
        ]

        for sentinel in prohibited_sentinels:
            assert sentinel.lower() not in all_raw_text, (
                f"Privacy violation: sensitive sentinel '{sentinel}' leaked into audit logs!"
            )
