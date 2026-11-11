"""Integration tests for destructive Alembic migration lifecycle in supportflow_migration_test."""

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Final
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.db_utils import get_validated_test_database_url

pytestmark = pytest.mark.migration

BACKEND_DIR: Final[Path] = Path(__file__).resolve().parent.parent.parent
ALEMBIC_INI_PATH: Final[Path] = BACKEND_DIR / "alembic.ini"
EXPECTED_HEAD_REVISION: Final[str] = "a6a859a6737c"
EXPECTED_DATABASE_NAME: Final[str] = "supportflow_migration_test"

EXPECTED_TABLES: Final[frozenset[str]] = frozenset({
    "alembic_version",
    "workspaces",
    "users",
    "workspace_memberships",
})

EXPECTED_INDEXES: Final[frozenset[str]] = frozenset({
    "uq_users_lower_email",
    "uq_workspaces_lower_slug",
    "ix_workspace_memberships_user_id",
    "ix_workspace_memberships_workspace_id",
    "ix_workspace_memberships_workspace_id_status",
    "uq_workspace_memberships_single_active_owner",
    "uq_workspace_memberships_workspace_id_user_id",
})

EXPECTED_CONSTRAINTS: Final[frozenset[str]] = frozenset({
    "pk_users",
    "pk_workspaces",
    "pk_workspace_memberships",
    "ck_users_email_not_empty",
    "ck_users_full_name_not_empty",
    "ck_workspaces_slug_format",
    "ck_workspaces_slug_length",
    "ck_workspaces_name_not_empty",
    "ck_workspace_memberships_role",
    "ck_workspace_memberships_status",
    "fk_workspace_memberships_workspace_id_workspaces",
    "fk_workspace_memberships_user_id_users",
    "uq_workspace_memberships_workspace_id_user_id",
})


async def assert_migration_database(conn) -> None:
    """Strictly assert connected database is supportflow_migration_test before executing any DDL."""
    db_res = await conn.execute(text("SELECT current_database();"))
    current_db = db_res.scalar()
    if current_db != EXPECTED_DATABASE_NAME:
        raise RuntimeError(
            f"CRITICAL SAFETY VIOLATION: Migration command aborted! "
            f"Connected to '{current_db}' instead of '{EXPECTED_DATABASE_NAME}'."
        )


async def run_alembic_command(engine: AsyncEngine, action: str, target: str) -> None:
    """Execute an Alembic upgrade or downgrade command safely via sync connection routing."""
    async with engine.connect() as conn:
        await assert_migration_database(conn)

        def _do_action(sync_conn):
            # Strict safety verification on the synchronous connection before Alembic DDL execution
            current_db = sync_conn.execute(text("SELECT current_database();")).scalar()
            if current_db != EXPECTED_DATABASE_NAME:
                raise RuntimeError(
                    f"CRITICAL SAFETY VIOLATION: Migration command aborted! "
                    f"Synchronous connection bound to '{current_db}' instead of '{EXPECTED_DATABASE_NAME}'."
                )
            cfg = Config(str(ALEMBIC_INI_PATH))
            cfg.attributes["connection"] = sync_conn
            if action == "upgrade":
                command.upgrade(cfg, target)
            elif action == "downgrade":
                command.downgrade(cfg, target)
            else:
                raise ValueError(f"Unsupported migration action: {action}")

        await conn.run_sync(_do_action)
        await conn.commit()


async def get_current_revision(conn) -> str | None:
    """Query current Alembic revision from alembic_version table."""
    table_check = await conn.execute(text("SELECT to_regclass('public.alembic_version');"))
    if table_check.scalar() is None:
        return None
    res = await conn.execute(text("SELECT version_num FROM alembic_version;"))
    return res.scalar()


async def get_public_tables(conn) -> set[str]:
    """Retrieve all table names currently present in the public schema."""
    res = await conn.execute(text("""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public';
    """))
    return {row[0] for row in res.fetchall()}


async def get_public_indexes(conn) -> set[str]:
    """Retrieve all index names currently present in the public schema."""
    res = await conn.execute(text("""
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public';
    """))
    return {row[0] for row in res.fetchall()}


async def get_public_constraints(conn) -> set[str]:
    """Retrieve all constraint names currently defined in the public schema."""
    res = await conn.execute(text("""
        SELECT conname
        FROM pg_constraint
        WHERE connamespace = 'public'::regnamespace;
    """))
    return {row[0] for row in res.fetchall()}


@pytest_asyncio.fixture(scope="function")
async def migration_engine() -> AsyncGenerator[AsyncEngine, None]:
    """Provide an AsyncEngine connected strictly to supportflow_migration_test with NullPool.

    Guarantees that on fixture teardown, supportflow_migration_test is restored to head
    revision so that the database remains in a consistent state even on test failures.
    """
    url = get_validated_test_database_url(
        "SUPPORTFLOW_MIGRATION_DATABASE_URL",
        expected_db=EXPECTED_DATABASE_NAME,
    )
    engine = create_async_engine(
        url,
        poolclass=NullPool,
        echo=False,
    )

    async with engine.connect() as conn:
        await assert_migration_database(conn)

    try:
        yield engine
    finally:
        # Failure recovery: restore supportflow_migration_test to head
        try:
            await run_alembic_command(engine, "upgrade", "head")
        except Exception:
            pass
        await engine.dispose()


@pytest.mark.asyncio
async def test_migration_downgrade_to_base(migration_engine: AsyncEngine):
    """Test 1: Verify downgrading to base removes all application tables, indexes, and constraints."""
    # Ensure starting at head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        rev_before = await get_current_revision(conn)
        assert rev_before == EXPECTED_HEAD_REVISION

    # Execute downgrade to base
    await run_alembic_command(migration_engine, "downgrade", "base")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)

        # Revision must be at base (alembic_version empty or table dropped)
        rev_after = await get_current_revision(conn)
        assert rev_after is None

        # Verify application tables are completely removed
        tables = await get_public_tables(conn)
        assert "workspaces" not in tables
        assert "users" not in tables
        assert "workspace_memberships" not in tables

        # Verify custom indexes are removed
        indexes = await get_public_indexes(conn)
        for expected_idx in EXPECTED_INDEXES:
            assert expected_idx not in indexes

        # Verify constraints are removed
        constraints = await get_public_constraints(conn)
        for expected_con in EXPECTED_CONSTRAINTS:
            assert expected_con not in constraints


@pytest.mark.asyncio
async def test_migration_upgrade_from_base_to_head(migration_engine: AsyncEngine):
    """Test 2: Verify upgrading from base to head creates all tables, indexes, constraints, and revision."""
    # Ensure starting at base
    await run_alembic_command(migration_engine, "downgrade", "base")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        assert await get_current_revision(conn) is None

    # Execute upgrade to head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)

        # Verify revision equals expected head
        rev = await get_current_revision(conn)
        assert rev == EXPECTED_HEAD_REVISION

        # Verify all tables exist
        tables = await get_public_tables(conn)
        assert EXPECTED_TABLES.issubset(tables)

        # Verify all indexes exist (including functional and partial indexes)
        indexes = await get_public_indexes(conn)
        assert EXPECTED_INDEXES.issubset(indexes)

        # Verify all constraints exist (PK, FK, unique, check constraints)
        constraints = await get_public_constraints(conn)
        assert EXPECTED_CONSTRAINTS.issubset(constraints)


@pytest.mark.asyncio
async def test_migration_idempotent_upgrade(migration_engine: AsyncEngine):
    """Test 3: Verify running upgrade head on an already up-to-date database is a safe no-op."""
    # Ensure database is already at head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        initial_rev = await get_current_revision(conn)
        initial_tables = await get_public_tables(conn)
        initial_indexes = await get_public_indexes(conn)
        initial_constraints = await get_public_constraints(conn)

    assert initial_rev == EXPECTED_HEAD_REVISION

    # Re-run upgrade head (idempotent run)
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        post_rev = await get_current_revision(conn)
        post_tables = await get_public_tables(conn)
        post_indexes = await get_public_indexes(conn)
        post_constraints = await get_public_constraints(conn)

    assert post_rev == initial_rev
    assert post_tables == initial_tables
    assert post_indexes == initial_indexes
    assert post_constraints == initial_constraints


@pytest.mark.asyncio
async def test_migration_full_lifecycle(migration_engine: AsyncEngine):
    """Test 4: Exercise the complete downgrade-to-base and upgrade-to-head lifecycle."""
    # Step 1: Ensure initial head state
    await run_alembic_command(migration_engine, "upgrade", "head")

    # Step 2: Full downgrade to base
    await run_alembic_command(migration_engine, "downgrade", "base")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        assert await get_current_revision(conn) is None
        tables_at_base = await get_public_tables(conn)
        assert "workspaces" not in tables_at_base

    # Step 3: Full upgrade back to head
    await run_alembic_command(migration_engine, "upgrade", "head")

    async with migration_engine.connect() as conn:
        await assert_migration_database(conn)
        final_rev = await get_current_revision(conn)
        assert final_rev == EXPECTED_HEAD_REVISION

        final_tables = await get_public_tables(conn)
        assert EXPECTED_TABLES.issubset(final_tables)

        final_indexes = await get_public_indexes(conn)
        assert EXPECTED_INDEXES.issubset(final_indexes)

        final_constraints = await get_public_constraints(conn)
        assert EXPECTED_CONSTRAINTS.issubset(final_constraints)

        # Verify newly restored schema is fully writable and operational
        insert_res = await conn.execute(text("""
            INSERT INTO workspaces (name, slug)
            VALUES ('Lifecycle Corp', 'lifecycle-corp')
            RETURNING id;
        """))
        ws_id = insert_res.scalar_one()
        assert ws_id is not None

        # Clean up inserted record
        await conn.execute(text("DELETE FROM workspaces WHERE id = :id;"), {"id": ws_id})
        await conn.commit()
