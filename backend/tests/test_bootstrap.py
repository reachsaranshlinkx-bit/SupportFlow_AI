"""Offline Unit Tests for SupportFlow Development Bootstrap CLI.

Tests all mandatory security guards, account verification, transactional
workspace provisioning, idempotency, conflict rejection, rollback safety,
and interactive password rotation without connecting to any real database.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import Update

from app.cli.bootstrap import (
    ALLOWED_DEV_DATABASE,
    BootstrapError,
    bootstrap_development_account,
    build_arg_parser,
    main,
    prompt_new_password,
    validate_development_settings,
    validate_password_policy,
    verify_active_database,
)
from app.core.config import Settings
from app.core.security import get_password_hash, verify_password
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.token import RefreshToken
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers & Fake AsyncSession
# ---------------------------------------------------------------------------


class _ScalarResult:
    """Minimal SQLAlchemy Result stand-in for scalar_one_or_none / scalars().all()."""

    def __init__(self, scalar: Any = None, items: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._items = items if items is not None else []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> _ScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)


class FakeAsyncSession:
    """Offline transactional AsyncSession stand-in for testing bootstrap logic."""

    def __init__(
        self,
        *,
        current_database: str | None = ALLOWED_DEV_DATABASE,
        users: list[User] | None = None,
        workspaces: list[Workspace] | None = None,
        memberships: list[WorkspaceMembership] | None = None,
        refresh_tokens: list[RefreshToken] | None = None,
        fail_on_flush: Exception | None = None,
        fail_on_commit: Exception | None = None,
    ) -> None:
        self.current_database = current_database
        self.users: list[User] = list(users or [])
        self.workspaces: list[Workspace] = list(workspaces or [])
        self.memberships: list[WorkspaceMembership] = list(memberships or [])
        self.refresh_tokens: list[RefreshToken] = list(refresh_tokens or [])
        self.pending_added: list[Any] = []
        self.committed_count = 0
        self.rollback_count = 0
        self.flush_count = 0
        self.fail_on_flush = fail_on_flush
        self.fail_on_commit = fail_on_commit
        self._user_snapshot: list[tuple[User, bool, str]] = [
            (u, u.is_verified, u.hashed_password) for u in self.users
        ]

    def add(self, obj: Any) -> None:
        self.pending_added.append(obj)

    async def flush(self) -> None:
        self.flush_count += 1
        if self.fail_on_flush is not None:
            raise self.fail_on_flush
        for obj in self.pending_added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    async def commit(self) -> None:
        if self.fail_on_commit is not None:
            raise self.fail_on_commit
        self.committed_count += 1
        for obj in self.pending_added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            if isinstance(obj, Workspace) and obj not in self.workspaces:
                self.workspaces.append(obj)
            elif isinstance(obj, WorkspaceMembership) and obj not in self.memberships:
                self.memberships.append(obj)
        self.pending_added.clear()
        self._user_snapshot = [
            (u, u.is_verified, u.hashed_password) for u in self.users
        ]

    async def rollback(self) -> None:
        self.rollback_count += 1
        self.pending_added.clear()
        # Restore committed state of existing user objects
        for u, orig_verified, orig_hash in self._user_snapshot:
            u.is_verified = orig_verified
            u.hashed_password = orig_hash

    async def execute(self, statement: Any) -> _ScalarResult:
        sql_str = str(statement)

        if "current_database()" in sql_str:
            return _ScalarResult(scalar=self.current_database)

        if isinstance(statement, Update):
            # Simulate revoking active RefreshTokens
            for tok in self.refresh_tokens:
                if not tok.is_revoked:
                    tok.is_revoked = True
            return _ScalarResult()

        compiled = statement.compile()
        params = compiled.params

        if "FROM users" in sql_str:
            target_email = next(iter(params.values()), None)
            matched = next(
                (u for u in self.users if u.email.lower() == str(target_email).lower()),
                None,
            )
            return _ScalarResult(scalar=matched)

        if "FROM workspaces" in sql_str:
            target_slug = next(iter(params.values()), None)
            matched = next(
                (
                    w
                    for w in self.workspaces
                    if w.slug.lower() == str(target_slug).lower()
                ),
                None,
            )
            return _ScalarResult(scalar=matched)

        if "FROM workspace_memberships" in sql_str:
            target_ws_id = next(iter(params.values()), None)
            matched_list = [
                m for m in self.memberships if m.workspace_id == target_ws_id
            ]
            return _ScalarResult(items=matched_list)

        raise AssertionError(f"Unexpected SQL statement in FakeAsyncSession: {sql_str}")


def _make_dev_settings(**overrides: Any) -> Settings:
    """Create a development Settings instance strictly targeting supportflow_dev."""
    defaults = {
        "_env_file": None,
        "ENVIRONMENT": "development",
        "POSTGRES_DB": "supportflow_dev",
        "DATABASE_URL": None,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_user(
    *,
    email: str = "dev.founder@example.com",
    full_name: str = "Dev Founder",
    is_active: bool = True,
    is_verified: bool = False,
    deleted_at: datetime | None = None,
    hashed_password: str | None = None,
) -> User:
    return User(
        id=uuid.uuid4(),
        email=email,
        full_name=full_name,
        hashed_password=hashed_password or get_password_hash("InitialS3cure!Pass"),
        is_active=is_active,
        is_verified=is_verified,
        deleted_at=deleted_at,
    )


# ---------------------------------------------------------------------------
# 1-4. Environment & Database Security Guard Tests
# ---------------------------------------------------------------------------


class TestBootstrapSecurityGuards:
    """Tests strict fail-closed rejection of non-dev environments and wrong databases."""

    def test_production_environment_rejected(self) -> None:
        """1. Production environment rejection (is_production=True)."""
        prod_settings = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.internal.supportflow.io",
            POSTGRES_PORT=5432,
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD="StrongProdPassword987!@#",
            POSTGRES_DB="supportflow_prod",
            JWT_SECRET_KEY="x" * 64,
            POSTGRES_SSL_MODE="require",
        )
        with pytest.raises(BootstrapError, match="is_production"):
            validate_development_settings(prod_settings)

    def test_is_production_property_flag_rejected(self) -> None:
        """1b. Even if ENVIRONMENT were spoofed, is_production=True triggers rejection."""
        fake_settings = SimpleNamespace(
            is_production=True,
            ENVIRONMENT="development",
            get_database_url=lambda: MagicMock(database="supportflow_dev"),
        )
        with pytest.raises(BootstrapError, match="is_production"):
            validate_development_settings(fake_settings)  # type: ignore[arg-type]

    @pytest.mark.parametrize("env_name", ["test", "qa", "local", ""])
    def test_non_development_environment_rejected(self, env_name: str) -> None:
        """2. Non-development ENVIRONMENT values are strictly rejected."""
        cfg = _make_dev_settings(ENVIRONMENT=env_name)
        with pytest.raises(BootstrapError, match="ENVIRONMENT"):
            validate_development_settings(cfg)

    def test_staging_environment_rejected(self) -> None:
        """2b. Staging environment is rejected by production/environment guard."""
        staging_settings = Settings(
            _env_file=None,
            ENVIRONMENT="staging",
            POSTGRES_SERVER="db.staging.supportflow.io",
            POSTGRES_PORT=5432,
            POSTGRES_USER="sf_staging_user",
            POSTGRES_PASSWORD="StrongStagingPassword987!@#",
            POSTGRES_DB="supportflow_staging",
            JWT_SECRET_KEY="y" * 64,
            POSTGRES_SSL_MODE="require",
        )
        with pytest.raises(BootstrapError, match="is_production"):
            validate_development_settings(staging_settings)

    def test_wrong_configured_database_rejected(self) -> None:
        """3. Wrong database name in settings configuration is rejected."""
        cfg = _make_dev_settings(POSTGRES_DB="supportflow_custom")
        with pytest.raises(BootstrapError, match="not permitted"):
            validate_development_settings(cfg)

    @pytest.mark.parametrize(
        "protected_db",
        [
            "supportflow_test",
            "supportflow_migration_test",
            "postgres",
            "template0",
            "template1",
            "supportflow_prod",
            "supportflow_staging",
        ],
    )
    def test_protected_configured_database_rejected(self, protected_db: str) -> None:
        """4. Protected databases in settings are rejected before connecting."""
        cfg = _make_dev_settings(POSTGRES_DB=protected_db)
        with pytest.raises(BootstrapError, match="not permitted"):
            validate_development_settings(cfg)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "active_db",
        [
            "supportflow_test",
            "supportflow_migration_test",
            "postgres",
            "template1",
            "other_database",
            None,
            "",
        ],
    )
    async def test_wrong_or_protected_active_database_rejected(
        self, active_db: str | None
    ) -> None:
        """3 & 4b. SELECT current_database() mismatch fails closed."""
        session = FakeAsyncSession(current_database=active_db)
        with pytest.raises(BootstrapError, match="active|current_database"):
            await verify_active_database(session)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 5-6. User Eligibility Guard Tests
# ---------------------------------------------------------------------------


class TestUserEligibility:
    """Tests lookup, active status, and soft-delete checks."""

    @pytest.mark.asyncio
    async def test_unknown_user_rejected(self) -> None:
        """5. Unknown user rejection aborts safely and rolls back."""
        session = FakeAsyncSession(users=[])
        cfg = _make_dev_settings()

        with pytest.raises(BootstrapError, match="does not exist"):
            await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email="nobody@example.com",
                settings_obj=cfg,
            )

        assert session.committed_count == 0
        assert session.rollback_count == 1

    @pytest.mark.asyncio
    async def test_inactive_user_rejected(self) -> None:
        """6a. Inactive user (is_active=False) is rejected."""
        user = _make_user(is_active=False, is_verified=False)
        session = FakeAsyncSession(users=[user])
        cfg = _make_dev_settings()

        with pytest.raises(BootstrapError, match="inactive"):
            await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email=user.email,
                settings_obj=cfg,
            )

        assert user.is_verified is False
        assert session.committed_count == 0
        assert session.rollback_count == 1

    @pytest.mark.asyncio
    async def test_soft_deleted_user_rejected(self) -> None:
        """6b. Soft-deleted user (deleted_at != None) is rejected."""
        user = _make_user(
            is_active=True,
            is_verified=False,
            deleted_at=datetime.now(UTC),
        )
        session = FakeAsyncSession(users=[user])
        cfg = _make_dev_settings()

        with pytest.raises(BootstrapError, match="soft-deleted"):
            await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email=user.email,
                settings_obj=cfg,
            )

        assert user.is_verified is False
        assert session.committed_count == 0
        assert session.rollback_count == 1


# ---------------------------------------------------------------------------
# 7-10. Verification, Workspace Provisioning & Idempotency Tests
# ---------------------------------------------------------------------------


class TestAccountAndWorkspaceProvisioning:
    """Tests verification, atomic workspace/owner creation, and idempotency."""

    @pytest.mark.asyncio
    async def test_successful_verification_and_workspace_creation(self) -> None:
        """7, 8, 9. Verifies user, creates SupportFlow Dev workspace and active OWNER membership."""
        original_hash = get_password_hash("InitialS3cure!Pass")
        user = _make_user(
            email="Founder@Example.com",
            full_name="Jane Founder",
            is_active=True,
            is_verified=False,
            hashed_password=original_hash,
        )
        session = FakeAsyncSession(users=[user])
        cfg = _make_dev_settings()

        # Case-insensitive email lookup with surrounding whitespace
        result = await bootstrap_development_account(
            session,  # type: ignore[arg-type]
            email="  founder@example.com ",
            settings_obj=cfg,
        )

        # Account verification updated while preserving identity and active state
        assert user.is_verified is True
        assert user.is_active is True
        assert user.full_name == "Jane Founder"
        assert user.hashed_password == original_hash

        # Result summary checks
        assert result.user_id == user.id
        assert result.verified_changed is True
        assert result.password_rotated is False
        assert result.workspace_slug == "supportflow-dev"
        assert result.workspace_created is True
        assert result.membership_created is True

        # Workspace persistence
        assert len(session.workspaces) == 1
        ws = session.workspaces[0]
        assert ws.name == "SupportFlow Dev"
        assert ws.slug == "supportflow-dev"
        assert ws.id == result.workspace_id

        # Active OWNER membership persistence
        assert len(session.memberships) == 1
        mem = session.memberships[0]
        assert mem.workspace_id == ws.id
        assert mem.user_id == user.id
        assert mem.role == WorkspaceRole.OWNER
        assert mem.status == MembershipStatus.ACTIVE
        assert mem.joined_at is not None
        assert mem.joined_at.tzinfo == UTC

        assert session.committed_count == 1
        assert session.rollback_count == 0

    @pytest.mark.asyncio
    async def test_idempotent_repeated_execution(self) -> None:
        """10. Repeated execution succeeds cleanly without duplicate workspaces or memberships."""
        user = _make_user(email="founder@example.com", is_verified=False)
        session = FakeAsyncSession(users=[user])
        cfg = _make_dev_settings()

        first = await bootstrap_development_account(
            session,  # type: ignore[arg-type]
            email="founder@example.com",
            settings_obj=cfg,
        )
        assert first.verified_changed is True
        assert first.workspace_created is True
        assert first.membership_created is True

        second = await bootstrap_development_account(
            session,  # type: ignore[arg-type]
            email="founder@example.com",
            settings_obj=cfg,
        )
        assert second.user_id == first.user_id
        assert second.workspace_id == first.workspace_id
        assert second.verified_changed is False
        assert second.workspace_created is False
        assert second.membership_created is False
        assert len(session.workspaces) == 1
        assert len(session.memberships) == 1


# ---------------------------------------------------------------------------
# 11-13. Conflict Detection & Rollback Safety Tests
# ---------------------------------------------------------------------------


class TestConflictsAndRollback:
    """Tests safe failure on ownership/membership conflicts and transaction rollback."""

    @pytest.mark.asyncio
    async def test_workspace_slug_conflict_with_another_owner_aborts(self) -> None:
        """11. Workspace slug owned by another user causes safe abort and rollback."""
        target_user = _make_user(email="founder@example.com", is_verified=False)
        other_owner = _make_user(email="other@example.com", is_verified=True)

        existing_ws = Workspace(
            id=uuid.uuid4(),
            name="SupportFlow Dev",
            slug="supportflow-dev",
        )
        other_membership = WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=existing_ws.id,
            user_id=other_owner.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
            joined_at=datetime.now(UTC),
        )

        session = FakeAsyncSession(
            users=[target_user, other_owner],
            workspaces=[existing_ws],
            memberships=[other_membership],
        )
        cfg = _make_dev_settings()

        with pytest.raises(BootstrapError, match="owned by another user"):
            await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email="founder@example.com",
                settings_obj=cfg,
            )

        # Ensure target user verification change was rolled back
        assert target_user.is_verified is False
        assert len(session.memberships) == 1
        assert session.committed_count == 0
        assert session.rollback_count == 1

    @pytest.mark.asyncio
    async def test_existing_conflicting_membership_aborts_without_altering_role(
        self,
    ) -> None:
        """12. Conflicting non-owner or non-active membership aborts without silent escalation."""
        target_user = _make_user(email="agent@example.com", is_verified=False)
        existing_ws = Workspace(
            id=uuid.uuid4(),
            name="SupportFlow Dev",
            slug="supportflow-dev",
        )
        conflicting_membership = WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=existing_ws.id,
            user_id=target_user.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.ACTIVE,
            joined_at=datetime.now(UTC),
        )

        session = FakeAsyncSession(
            users=[target_user],
            workspaces=[existing_ws],
            memberships=[conflicting_membership],
        )
        cfg = _make_dev_settings()

        with pytest.raises(BootstrapError, match="conflicting membership"):
            await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email="agent@example.com",
                settings_obj=cfg,
            )

        assert conflicting_membership.role == WorkspaceRole.AGENT
        assert target_user.is_verified is False
        assert session.committed_count == 0
        assert session.rollback_count == 1

    @pytest.mark.asyncio
    async def test_transaction_rollback_on_commit_failure(self) -> None:
        """13. Database error during commit rolls back verification, password, and workspace."""
        user = _make_user(email="founder@example.com", is_verified=False)
        original_hash = user.hashed_password
        session = FakeAsyncSession(
            users=[user],
            fail_on_commit=IntegrityError("INSERT", {}, Exception("unique violation")),
        )
        cfg = _make_dev_settings()

        with pytest.raises(IntegrityError):
            await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email="founder@example.com",
                settings_obj=cfg,
                password_provider=lambda: "NewStr0ng!Pass123",
            )

        assert user.is_verified is False
        assert user.hashed_password == original_hash
        assert len(session.workspaces) == 0
        assert len(session.memberships) == 0
        assert session.committed_count == 0
        assert session.rollback_count == 1


# ---------------------------------------------------------------------------
# 14. Password Rotation & Secret Hygiene Tests
# ---------------------------------------------------------------------------


class TestPasswordRotationSecurity:
    """Tests password policy enforcement, getpass prompt safety, and secret hygiene."""

    def test_cli_does_not_accept_password_argument(self) -> None:
        """14a. CLI parser must reject --password command-line arguments."""
        parser = build_arg_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(
                ["--email", "user@example.com", "--password", "Secret123!"]
            )

    def test_prompt_new_password_rejects_mismatch(self) -> None:
        """14b. Interactive prompt rejects mismatched confirmation passwords."""
        answers = iter(["ValidPass123!", "DifferentPass123!"])
        with pytest.raises(BootstrapError, match="does not match"):
            prompt_new_password(prompt_fn=lambda _prompt: next(answers))

    @pytest.mark.parametrize(
        "weak_password",
        [
            "",
            "Short1!",
            "alllowercase123!",
            "ALLUPPERCASE123!",
            "NoDigitsHere!@#",
            "NoSpecialChar1234",
        ],
    )
    def test_validate_password_policy_rejects_weak_passwords(
        self, weak_password: str
    ) -> None:
        """14c. Enforces the canonical UserRegisterRequest password complexity policy."""
        with pytest.raises(BootstrapError):
            validate_password_policy(weak_password)

    @pytest.mark.asyncio
    async def test_password_rotation_hashes_argon2_revokes_tokens_and_hides_secrets(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """14d. Rotates password via Argon2id, revokes active refresh tokens, never logs PII/secrets."""
        old_pass = "OldExposedPass123!"
        new_pass = "BrandNew$ecurePass99"
        user = _make_user(
            email="secret-founder@example.com",
            is_verified=False,
            hashed_password=get_password_hash(old_pass),
        )
        active_token = RefreshToken(
            id=uuid.uuid4(),
            user_id=user.id,
            token_hash="a" * 64,
            family_id=uuid.uuid4(),
            is_revoked=False,
            expires_at=datetime.now(UTC),
        )
        session = FakeAsyncSession(users=[user], refresh_tokens=[active_token])
        cfg = _make_dev_settings()

        answers = iter([new_pass, new_pass])
        with caplog.at_level(logging.INFO):
            result = await bootstrap_development_account(
                session,  # type: ignore[arg-type]
                email="secret-founder@example.com",
                settings_obj=cfg,
                password_provider=lambda: prompt_new_password(
                    prompt_fn=lambda _p: next(answers)
                ),
            )

        assert result.password_rotated is True
        assert user.hashed_password.startswith("$argon2id$")
        assert user.hashed_password != new_pass
        assert verify_password(new_pass, user.hashed_password) is True
        assert verify_password(old_pass, user.hashed_password) is False
        assert active_token.is_revoked is True

        # Ensure logs contain neither email nor plaintext password nor hash
        combined_logs = caplog.text
        assert "secret-founder@example.com" not in combined_logs
        assert new_pass not in combined_logs
        assert old_pass not in combined_logs
        assert "$argon2id$" not in combined_logs

    def test_cli_main_success_and_output_hygiene(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """14e. CLI main() formats sanitized stdout without leaking email or secrets."""
        fake_result_id = uuid.uuid4()
        fake_ws_id = uuid.uuid4()
        fake_res = SimpleNamespace(
            user_id=fake_result_id,
            verified_changed=True,
            password_rotated=False,
            workspace_id=fake_ws_id,
            workspace_slug="supportflow-dev",
            workspace_created=True,
            membership_created=True,
        )

        with patch(
            "app.cli.bootstrap._run_from_args", new=AsyncMock(return_value=fake_res)
        ):
            exit_code = main(["--email", "private.user@example.com"])

        assert exit_code == 0
        captured = capsys.readouterr()
        assert str(fake_result_id) in captured.out
        assert str(fake_ws_id) in captured.out
        assert "private.user@example.com" not in captured.out
