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

            # Ensure schema is up-to-date with head revision
            def _ensure_head_migration(sync_conn):
                cfg = Config(str(ALEMBIC_INI_PATH))
                cfg.attributes["connection"] = sync_conn
                command.upgrade(cfg, "head")

            await conn.run_sync(_ensure_head_migration)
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


@pytest_asyncio.fixture(scope="function", autouse=True)
async def isolate_and_cleanup_rate_limits() -> AsyncGenerator[None, None]:
    """Isolate production rate limiter namespaces per test and clean up test keys.

    Enforces strict test isolation:
    1. Re-namespaces all production rate limiters with a unique test run prefix.
    2. Deletes ONLY keys matching that unique test prefix on teardown.
    3. Never calls FLUSHDB or FLUSHALL, protecting shared cache data.
    4. Safely reports cleanup failures without leaking key values or PII.
    5. Closes test Redis clients and connection pools in finally blocks.
    """
    import logging
    import uuid
    import redis.asyncio as aioredis
    from redis.asyncio.connection import ConnectionPool

    from app.api.auth import (
        login_account_limiter,
        login_ip_limiter,
        refresh_ip_limiter,
        register_ip_limiter,
    )
    from app.api.workspaces import workspace_invite_limiter

    test_id = uuid.uuid4().hex[:8]
    test_prefix = f"test_{test_id}"

    limiters = [
        register_ip_limiter,
        login_ip_limiter,
        login_account_limiter,
        refresh_ip_limiter,
        workspace_invite_limiter,
    ]
    orig_namespaces = {lim: lim.namespace for lim in limiters}

    # Set test-isolated namespace
    for lim in limiters:
        lim.namespace = f"{test_prefix}.{orig_namespaces[lim]}"

    try:
        yield
    finally:
        # Teardown: Clean ONLY keys created for this test's unique prefix
        pattern = f"rl:{test_prefix}.*"
        pool = None
        client = None
        try:
            from app.core.config import settings
            pool = ConnectionPool.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
                socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT,
            )
            client = aioredis.Redis(connection_pool=pool)
            keys_to_delete = []
            async for key in client.scan_iter(pattern):
                keys_to_delete.append(key)
            if keys_to_delete:
                await client.delete(*keys_to_delete)
        except Exception as exc:
            # Report failure safely without logging key values or sensitive identifiers
            logging.getLogger("supportflow.test").warning(
                "Redis rate limit cleanup failed for test prefix '%s': %s",
                test_prefix,
                type(exc).__name__,
            )
        finally:
            # Restore original production namespaces
            for lim, orig_ns in orig_namespaces.items():
                lim.namespace = orig_ns
            # Ensure test Redis client and connection pool are closed
            if client is not None:
                await client.aclose()
            if pool is not None:
                await pool.disconnect()
