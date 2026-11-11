"""Fixtures and configuration for PostgreSQL integration tests."""

from collections.abc import AsyncGenerator
from pathlib import Path
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine

from tests.db_utils import get_validated_test_database_url

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


@pytest.fixture(scope="session")
def test_database_url():
    """Retrieve and strictly validate the SUPPORTFLOW_TEST_DATABASE_URL."""
    return get_validated_test_database_url(
        "SUPPORTFLOW_TEST_DATABASE_URL",
        expected_db="supportflow_test",
    )


@pytest_asyncio.fixture(scope="function")
async def test_engine(test_database_url) -> AsyncGenerator[AsyncEngine, None]:
    """Provide a validated AsyncEngine connected strictly to supportflow_test.

    Ensures the initial schema is present on supportflow_test via Alembic upgrade
    without touching supportflow_dev or performing destructive drops.
    """
    engine = create_async_engine(
        test_database_url,
        echo=False,
        pool_pre_ping=True,
    )

    # Verify connection and ensure schema is present
    try:
        async with engine.connect() as conn:
            # Check current database name directly in PostgreSQL
            db_res = await conn.execute(text("SELECT current_database();"))
            current_db = db_res.scalar()
            if current_db != "supportflow_test":
                raise RuntimeError(
                    f"CRITICAL SAFETY VIOLATION: Integration engine connected to '{current_db}' "
                    "instead of 'supportflow_test'!"
                )

            # Check if alembic_version exists; if not, apply initial migration
            table_check = await conn.execute(
                text("SELECT to_regclass('public.alembic_version');")
            )
            if table_check.scalar() is None:
                def _apply_initial_migration(sync_conn):
                    cfg = Config(str(ALEMBIC_INI_PATH))
                    cfg.attributes["connection"] = sync_conn
                    command.upgrade(cfg, "head")

                await conn.run_sync(_apply_initial_migration)
                await conn.commit()
    except (ConnectionRefusedError, OSError) as exc:
        await engine.dispose()
        raise RuntimeError(
            f"PostgreSQL test database 'supportflow_test' is unreachable: {exc}. "
            "Please ensure the Docker container 'supportflow-postgres' is running."
        ) from exc

    yield engine

    await engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def db_session(test_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Provide a transactional AsyncSession bound to supportflow_test.

    Runs each test inside an outer transaction that is rolled back on teardown.
    Configured with join_transaction_mode='create_savepoint', so calls to
    session.commit() release inner savepoints without persisting to PostgreSQL.
    Guarantees isolation and leaves zero persistent records in supportflow_test.
    """
    connection = await test_engine.connect()
    trans = await connection.begin()

    session = AsyncSession(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
        autoflush=False,
    )

    try:
        yield session
    finally:
        await session.close()
        if trans.is_active:
            await trans.rollback()
        await connection.close()
