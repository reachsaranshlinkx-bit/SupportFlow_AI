"""Integration tests for SQLAlchemy AsyncSession lifecycle, savepoints, and PostgreSQL transactions."""

import uuid
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.workspace import Workspace

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_session_savepoint_commit_and_isolation(db_session: AsyncSession):
    """Verify that calling session.commit() inside db_session releases savepoints and persists within the session."""
    workspace = Workspace(name="Savepoint Test", slug="savepoint-test")
    db_session.add(workspace)
    # Releases the inner savepoint; outer root transaction remains open
    await db_session.commit()

    # Querying within the same session sees the row
    stmt = select(Workspace).where(Workspace.id == workspace.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()
    assert retrieved.name == "Savepoint Test"


@pytest.mark.asyncio
async def test_session_savepoint_recovery_after_integrity_error(db_session: AsyncSession):
    """Verify session recovers cleanly after an IntegrityError when rolled back to a savepoint."""
    w1 = Workspace(name="Base WS", slug="base-slug")
    db_session.add(w1)
    await db_session.flush()

    # Induce an IntegrityError inside a nested savepoint
    async with db_session.begin_nested() as savepoint:
        w_duplicate = Workspace(name="Duplicate WS", slug="base-slug")
        db_session.add(w_duplicate)
        with pytest.raises(IntegrityError):
            await db_session.flush()

        # Rolling back to savepoint clears PostgreSQL's aborted transaction state
        await savepoint.rollback()

    # Verify session is operational: can execute queries and insert valid data
    valid_query = await db_session.execute(select(text("1")))
    assert valid_query.scalar() == 1

    w2 = Workspace(name="Followup WS", slug="followup-slug")
    db_session.add(w2)
    await db_session.flush()

    assert w2.id is not None


@pytest.mark.asyncio
async def test_separate_connection_read_committed_visibility(test_engine: AsyncEngine):
    """Verify true PostgreSQL Read Committed isolation across two independent physical connections."""
    tracked_workspace_id = None
    unique_slug = f"iso-{uuid.uuid4().hex[:12]}"

    conn1 = await test_engine.connect()
    conn2 = await test_engine.connect()
    trans1 = await conn1.begin()

    try:
        # Connection 1 inserts a workspace within an active, uncommitted transaction
        res = await conn1.execute(
            text("INSERT INTO workspaces (name, slug) VALUES ('Iso Corp', :slug) RETURNING id;"),
            {"slug": unique_slug},
        )
        tracked_workspace_id = res.scalar_one()

        # Connection 2 queries under Read Committed -> must NOT see the uncommitted row
        check1 = await conn2.execute(
            text("SELECT count(*) FROM workspaces WHERE id = :id;"),
            {"id": tracked_workspace_id},
        )
        assert check1.scalar_one() == 0

        # Connection 1 issues a durable PostgreSQL COMMIT
        await trans1.commit()

        # Connection 2 queries again -> row IS now visible
        check2 = await conn2.execute(
            text("SELECT count(*) FROM workspaces WHERE id = :id;"),
            {"id": tracked_workspace_id},
        )
        assert check2.scalar_one() == 1
    finally:
        await conn1.close()
        await conn2.close()

        # Strict cleanup of the committed test record (zero global truncation)
        if tracked_workspace_id:
            async with test_engine.begin() as cleanup_conn:
                await cleanup_conn.execute(
                    text("DELETE FROM workspaces WHERE id = :id;"),
                    {"id": tracked_workspace_id},
                )


@pytest.mark.asyncio
async def test_connection_closure_and_resource_cleanup(test_engine: AsyncEngine):
    """Verify asyncpg connections acquired from test_engine close cleanly."""
    conn = await test_engine.connect()
    assert not conn.closed

    res = await conn.execute(text("SELECT 1;"))
    assert res.scalar() == 1

    await conn.close()
    assert conn.closed


@pytest.mark.asyncio
async def test_scoped_session_generator_lifecycle_and_rollback(test_engine: AsyncEngine):
    """Verify that a request-scoped session generator rolls back on exceptions and closes reliably."""
    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    tracked_id = None
    unique_slug = f"gen-{uuid.uuid4().hex[:12]}"

    # Generator following the app.db.session.get_db_session pattern
    async def sample_get_session():
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    # Simulate request raising an unhandled exception
    with pytest.raises(ValueError, match="Simulated application failure"):
        gen = sample_get_session()
        session = await anext(gen)
        try:
            workspace = Workspace(name="Uncommitted Gen", slug=unique_slug)
            session.add(workspace)
            await session.flush()
            tracked_id = workspace.id
            raise ValueError("Simulated application failure")
        finally:
            await gen.aclose()

    # Confirm the uncommitted record was rolled back
    if tracked_id:
        async with test_engine.connect() as verify_conn:
            check = await verify_conn.execute(
                text("SELECT count(*) FROM workspaces WHERE id = :id;"),
                {"id": tracked_id},
            )
            assert check.scalar_one() == 0

