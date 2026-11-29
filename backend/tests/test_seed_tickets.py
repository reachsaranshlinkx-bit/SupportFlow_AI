"""Offline Unit Tests for SupportFlow Development Ticket Data Seeding CLI.

Validates environment security guards, database catalog restrictions, workspace
and owner validation, dry-run safety, transactional persistence, idempotence,
and rollback behavior completely offline without connecting to any real database.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace, TracebackType
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.cli.seed_tickets import (
    ALLOWED_DEV_DATABASE,
    SeedError,
    SeedResult,
    build_parser,
    resolve_target_workspace_and_owner,
    run_seed,
    validate_development_settings,
    verify_active_database,
)
from app.core.config import Settings
from app.models.customer import Customer
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import Order, OrderItem
from app.models.ticket import Ticket, TicketMessage
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers & Offline Fake AsyncSession
# ---------------------------------------------------------------------------


class _ScalarResult:
    """Minimal SQLAlchemy Result stand-in for scalar_one_or_none / scalars().all()."""

    def __init__(self, scalar: Any = None, items: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._items = items if items is not None else []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalar(self) -> Any:
        return self._scalar

    def scalars(self) -> _ScalarResult:
        return self

    def all(self) -> list[Any]:
        return list(self._items)

    def first(self) -> Any:
        return self._items[0] if self._items else None


class FakeAsyncSession:
    """Offline transactional AsyncSession stand-in for testing seed logic."""

    def __init__(
        self,
        *,
        current_database: str | None = ALLOWED_DEV_DATABASE,
        workspaces: list[Workspace] | None = None,
        memberships: list[WorkspaceMembership] | None = None,
        users: list[User] | None = None,
        customers: list[Customer] | None = None,
        orders: list[Order] | None = None,
        tickets: list[Ticket] | None = None,
        fail_on_flush: Exception | None = None,
        fail_on_commit: Exception | None = None,
    ) -> None:
        self.current_database = current_database
        self.workspaces: list[Workspace] = list(workspaces or [])
        self.memberships: list[WorkspaceMembership] = list(memberships or [])
        self.users: list[User] = list(users or [])
        self.customers: list[Customer] = list(customers or [])
        self.orders: list[Order] = list(orders or [])
        self.tickets: list[Ticket] = list(tickets or [])
        self.messages: list[TicketMessage] = []
        self.order_items: list[OrderItem] = []

        self.pending_added: list[Any] = []
        self.committed_count = 0
        self.rollback_count = 0
        self.flush_count = 0
        self.fail_on_flush = fail_on_flush
        self.fail_on_commit = fail_on_commit

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self.pending_added.append(obj)

    async def flush(self) -> None:
        self.flush_count += 1
        if self.fail_on_flush is not None:
            raise self.fail_on_flush

        for obj in self.pending_added:
            if isinstance(obj, Customer) and obj not in self.customers:
                self.customers.append(obj)
            elif isinstance(obj, Order) and obj not in self.orders:
                self.orders.append(obj)
            elif isinstance(obj, OrderItem) and obj not in self.order_items:
                self.order_items.append(obj)
            elif isinstance(obj, Ticket) and obj not in self.tickets:
                self.tickets.append(obj)
            elif isinstance(obj, TicketMessage) and obj not in self.messages:
                self.messages.append(obj)

        self.pending_added.clear()

    async def commit(self) -> None:
        if self.fail_on_commit is not None:
            raise self.fail_on_commit
        await self.flush()
        self.committed_count += 1

    async def rollback(self) -> None:
        self.rollback_count += 1
        self.pending_added.clear()

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> _ScalarResult:
        sql = str(statement)

        # 1. SELECT current_database()
        if "current_database" in sql:
            return _ScalarResult(scalar=self.current_database)

        # 2. SELECT Workspace by slug
        if "FROM workspaces" in sql:
            slug = statement.compile().params.get("slug_1")
            for w in self.workspaces:
                if w.slug == slug and w.deleted_at is None:
                    return _ScalarResult(scalar=w, items=[w])
            return _ScalarResult(scalar=None, items=[])

        # 3. SELECT Membership and User
        if "FROM workspace_memberships" in sql:
            ws_id = statement.compile().params.get("workspace_id_1")
            items = []
            for m in self.memberships:
                if (
                    m.workspace_id == ws_id
                    and m.role == WorkspaceRole.OWNER
                    and m.status == MembershipStatus.ACTIVE
                ):
                    for u in self.users:
                        if u.id == m.user_id and u.is_active and u.deleted_at is None:
                            items.append((m, u))
            return _ScalarResult(items=items)

        # 4. SELECT Customer
        if "FROM customers" in sql:
            params = statement.compile().params
            email = params.get("lower_1") or params.get("param_1")
            ws_id = params.get("workspace_id_1")
            for c in self.customers:
                if (
                    c.workspace_id == ws_id
                    and c.email.lower() == str(email).lower()
                    and c.deleted_at is None
                ):
                    return _ScalarResult(scalar=c, items=[c])
            return _ScalarResult(scalar=None, items=[])

        # 5. SELECT Order
        if "FROM orders" in sql:
            params = statement.compile().params
            order_num = params.get("order_number_1") or params.get("param_1")
            ws_id = params.get("workspace_id_1")
            for o in self.orders:
                if o.workspace_id == ws_id and o.order_number == order_num:
                    return _ScalarResult(scalar=o, items=[o])
            return _ScalarResult(scalar=None, items=[])

        # 6. SELECT Ticket
        if "FROM tickets" in sql:
            params = statement.compile().params
            display_id = params.get("display_id_1") or params.get("param_1")
            ws_id = params.get("workspace_id_1")
            for t in self.tickets:
                if (
                    t.workspace_id == ws_id
                    and t.display_id == display_id
                    and t.deleted_at is None
                ):
                    return _ScalarResult(scalar=t, items=[t])
            return _ScalarResult(scalar=None, items=[])

        return _ScalarResult(scalar=None, items=[])


class FakeSessionFactory:
    """Async context-manager factory returning a pre-configured FakeAsyncSession."""

    def __init__(self, session: FakeAsyncSession) -> None:
        self.session = session

    def __call__(self) -> FakeSessionFactory:
        return self

    async def __aenter__(self) -> FakeAsyncSession:
        return self.session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        pass


def _make_dev_settings(**overrides: Any) -> Settings:
    """Construct valid development Settings with selective test overrides."""
    kwargs: dict[str, Any] = {
        "_env_file": None,
        "ENVIRONMENT": "development",
        "POSTGRES_SERVER": "localhost",
        "POSTGRES_PORT": 5433,
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": "postgres",
        "POSTGRES_DB": "supportflow_dev",
        "DATABASE_URL": None,
        "JWT_SECRET_KEY": "x" * 64,
        "REDIS_URL": "redis://127.0.0.1:6379/0",
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


# ---------------------------------------------------------------------------
# Test Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def target_workspace() -> Workspace:
    ws = Workspace(name="SupportFlow Dev", slug="supportflow-dev")
    ws.id = uuid.uuid4()
    ws.deleted_at = None
    return ws


@pytest.fixture
def owner_user() -> User:
    u = User(
        email="owner@supportflow.dev",
        full_name="Alex Rivera",
        is_active=True,
        is_verified=True,
    )
    u.id = uuid.uuid4()
    u.deleted_at = None
    return u


@pytest.fixture
def owner_membership(
    target_workspace: Workspace, owner_user: User
) -> WorkspaceMembership:
    m = WorkspaceMembership(
        workspace_id=target_workspace.id,
        user_id=owner_user.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )
    m.id = uuid.uuid4()
    return m


# ---------------------------------------------------------------------------
# 1. Environment & Database Security Guard Tests
# ---------------------------------------------------------------------------


class TestSeedSecurityGuards:
    """Tests strict fail-closed rejection of non-dev environments and invalid databases."""

    def test_production_environment_rejected(self) -> None:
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
        with pytest.raises(SeedError, match="is_production"):
            validate_development_settings(prod_settings)

    def test_is_production_flag_rejected(self) -> None:
        fake_settings = SimpleNamespace(
            is_production=True,
            ENVIRONMENT="development",
            get_database_url=lambda: MagicMock(database="supportflow_dev"),
        )
        with pytest.raises(SeedError, match="is_production"):
            validate_development_settings(fake_settings)  # type: ignore[arg-type]

    @pytest.mark.parametrize("env_name", ["test", "qa", "local", ""])
    def test_non_development_environment_rejected(self, env_name: str) -> None:
        cfg = _make_dev_settings(ENVIRONMENT=env_name)
        with pytest.raises(SeedError, match="ENVIRONMENT"):
            validate_development_settings(cfg)

    def test_staging_environment_rejected(self) -> None:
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
        with pytest.raises(SeedError, match="is_production"):
            validate_development_settings(staging_settings)

    def test_wrong_configured_database_rejected(self) -> None:
        # Discrete database name override rejected
        cfg = _make_dev_settings(POSTGRES_DB="supportflow_prod_test")
        with pytest.raises(SeedError, match="not permitted"):
            validate_development_settings(cfg)

        # Direct DATABASE_URL override rejected
        cfg_url = _make_dev_settings(
            DATABASE_URL="postgresql+asyncpg://postgres:postgres@localhost:5433/supportflow_prod_test"
        )
        with pytest.raises(SeedError, match="not permitted"):
            validate_development_settings(cfg_url)


# ---------------------------------------------------------------------------
# 2. Live Database Connection & Catalog Tests
# ---------------------------------------------------------------------------


class TestLiveDatabaseCatalogVerification:
    """Tests verify_active_database enforcement against connection spoofing."""

    @pytest.mark.asyncio
    async def test_verify_active_database_success(self) -> None:
        session = FakeAsyncSession(current_database="supportflow_dev")
        result = await verify_active_database(session)  # type: ignore[arg-type]
        assert result == "supportflow_dev"

    @pytest.mark.asyncio
    async def test_verify_active_database_wrong_db_rejected(self) -> None:
        session = FakeAsyncSession(current_database="supportflow_prod")
        with pytest.raises(SeedError, match="forbidden"):
            await verify_active_database(session)  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_verify_active_database_empty_rejected(self) -> None:
        session = FakeAsyncSession(current_database="")
        with pytest.raises(SeedError, match="could not determine active database"):
            await verify_active_database(session)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Workspace and Owner Resolution Tests
# ---------------------------------------------------------------------------


class TestWorkspaceAndOwnerResolution:
    """Tests resolve_target_workspace_and_owner validation."""

    @pytest.mark.asyncio
    async def test_target_workspace_missing(self) -> None:
        session = FakeAsyncSession(workspaces=[])
        with pytest.raises(SeedError, match="does not exist"):
            await resolve_target_workspace_and_owner(session, "supportflow-dev")  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_target_workspace_soft_deleted(
        self, target_workspace: Workspace
    ) -> None:
        target_workspace.deleted_at = datetime.now(UTC)
        session = FakeAsyncSession(workspaces=[target_workspace])
        with pytest.raises(SeedError, match="does not exist or is soft-deleted"):
            await resolve_target_workspace_and_owner(session, "supportflow-dev")  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_target_workspace_no_active_owner(
        self, target_workspace: Workspace, owner_user: User
    ) -> None:
        # Owner membership is suspended
        suspended_m = WorkspaceMembership(
            workspace_id=target_workspace.id,
            user_id=owner_user.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.SUSPENDED,
        )
        session = FakeAsyncSession(
            workspaces=[target_workspace],
            memberships=[suspended_m],
            users=[owner_user],
        )
        with pytest.raises(
            SeedError, match="does not have an active, non-deleted owner"
        ):
            await resolve_target_workspace_and_owner(session, "supportflow-dev")  # type: ignore[arg-type]

    @pytest.mark.asyncio
    async def test_target_workspace_success(
        self,
        target_workspace: Workspace,
        owner_user: User,
        owner_membership: WorkspaceMembership,
    ) -> None:
        session = FakeAsyncSession(
            workspaces=[target_workspace],
            memberships=[owner_membership],
            users=[owner_user],
        )
        ws, owner = await resolve_target_workspace_and_owner(session, "supportflow-dev")  # type: ignore[arg-type]
        assert ws.id == target_workspace.id
        assert owner.id == owner_user.id


# ---------------------------------------------------------------------------
# 4. Dry-Run & Seed Execution Tests
# ---------------------------------------------------------------------------


class TestSeedExecutionAndIdempotency:
    """Tests run_seed dry-run, apply mode, rollback, and idempotent execution."""

    @pytest.mark.asyncio
    async def test_dry_run_does_not_write_to_db(
        self,
        target_workspace: Workspace,
        owner_user: User,
        owner_membership: WorkspaceMembership,
    ) -> None:
        session = FakeAsyncSession(
            workspaces=[target_workspace],
            memberships=[owner_membership],
            users=[owner_user],
        )
        cfg = _make_dev_settings()

        result = await run_seed(
            settings_obj=cfg,
            session_factory=FakeSessionFactory(session),
            apply=False,
            slug="supportflow-dev",
        )

        assert isinstance(result, SeedResult)
        assert result.is_dry_run is True
        assert result.customers_created == 6
        assert result.orders_created == 6
        assert result.order_items_created == 6
        assert result.tickets_created == 6
        assert result.messages_created == 13
        assert session.committed_count == 0
        assert len(session.customers) == 0
        assert len(session.orders) == 0
        assert len(session.tickets) == 0

    @pytest.mark.asyncio
    async def test_apply_mode_commits_records(
        self,
        target_workspace: Workspace,
        owner_user: User,
        owner_membership: WorkspaceMembership,
    ) -> None:
        session = FakeAsyncSession(
            workspaces=[target_workspace],
            memberships=[owner_membership],
            users=[owner_user],
        )
        cfg = _make_dev_settings()

        result = await run_seed(
            settings_obj=cfg,
            session_factory=FakeSessionFactory(session),
            apply=True,
            slug="supportflow-dev",
        )

        assert result.is_dry_run is False
        assert result.customers_created == 6
        assert result.orders_created == 6
        assert result.order_items_created == 6
        assert result.tickets_created == 6
        assert result.messages_created == 13
        assert session.committed_count == 1
        assert len(session.customers) == 6
        assert len(session.orders) == 6
        assert len(session.tickets) == 6
        assert len(session.messages) == 13

        # Verify foreign keys on seeded tickets
        for t in session.tickets:
            assert t.workspace_id == target_workspace.id
            assert t.customer_id is not None
            assert t.order_id is not None
            assert t.assigned_agent_id == owner_user.id

    @pytest.mark.asyncio
    async def test_idempotent_repeated_run(
        self,
        target_workspace: Workspace,
        owner_user: User,
        owner_membership: WorkspaceMembership,
    ) -> None:
        session = FakeAsyncSession(
            workspaces=[target_workspace],
            memberships=[owner_membership],
            users=[owner_user],
        )
        cfg = _make_dev_settings()

        # First run: creates records
        r1 = await run_seed(
            settings_obj=cfg,
            session_factory=FakeSessionFactory(session),
            apply=True,
            slug="supportflow-dev",
        )
        assert r1.customers_created == 6
        assert r1.tickets_created == 6

        # Second run: reuses all records without creating duplicates
        r2 = await run_seed(
            settings_obj=cfg,
            session_factory=FakeSessionFactory(session),
            apply=True,
            slug="supportflow-dev",
        )
        assert r2.customers_created == 0
        assert r2.customers_reused == 6
        assert r2.orders_created == 0
        assert r2.orders_reused == 6
        assert r2.tickets_created == 0
        assert r2.tickets_reused == 6
        assert len(session.customers) == 6
        assert len(session.orders) == 6
        assert len(session.tickets) == 6

    @pytest.mark.asyncio
    async def test_rollback_on_failure(
        self,
        target_workspace: Workspace,
        owner_user: User,
        owner_membership: WorkspaceMembership,
    ) -> None:
        session = FakeAsyncSession(
            workspaces=[target_workspace],
            memberships=[owner_membership],
            users=[owner_user],
            fail_on_commit=RuntimeError("Database disk full"),
        )
        cfg = _make_dev_settings()

        with pytest.raises(RuntimeError, match="Database disk full"):
            await run_seed(
                settings_obj=cfg,
                session_factory=FakeSessionFactory(session),
                apply=True,
                slug="supportflow-dev",
            )

        assert session.rollback_count == 1
        assert session.committed_count == 0


# ---------------------------------------------------------------------------
# 5. CLI Parser Tests
# ---------------------------------------------------------------------------


class TestSeedCliParser:
    """Tests CLI argument parsing defaults and overrides."""

    def test_parser_defaults(self) -> None:
        parser = build_parser()
        args = parser.parse_args([])
        assert args.apply is False
        assert args.slug == "supportflow-dev"

    def test_parser_apply_and_custom_slug(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--apply", "--slug", "custom-workspace"])
        assert args.apply is True
        assert args.slug == "custom-workspace"
