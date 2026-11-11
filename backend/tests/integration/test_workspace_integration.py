"""Integration tests for Workspace persistence, constraints, and lifecycle in PostgreSQL."""

from datetime import datetime, timezone
import uuid
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace import Workspace

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_create_and_retrieve_workspace(db_session: AsyncSession):
    """Verify creating and retrieving a Workspace from PostgreSQL."""
    workspace = Workspace(name="Acme Support", slug="acme-support")
    db_session.add(workspace)
    await db_session.commit()

    stmt = select(Workspace).where(Workspace.id == workspace.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()

    assert retrieved.id == workspace.id
    assert retrieved.name == "Acme Support"
    assert retrieved.slug == "acme-support"
    assert retrieved.deleted_at is None
    assert retrieved.is_deleted is False


@pytest.mark.asyncio
async def test_update_workspace(db_session: AsyncSession):
    """Verify updating a Workspace's name persists in PostgreSQL."""
    workspace = Workspace(name="Original Name", slug="original-slug")
    db_session.add(workspace)
    await db_session.commit()

    workspace.name = "Updated Workspace Name"
    await db_session.commit()

    stmt = select(Workspace).where(Workspace.id == workspace.id)
    refreshed = (await db_session.execute(stmt)).scalar_one()

    assert refreshed.name == "Updated Workspace Name"
    assert refreshed.slug == "original-slug"


@pytest.mark.asyncio
async def test_workspace_uuid_generation(db_session: AsyncSession):
    """Verify PostgreSQL generates a valid UUIDv4 when id is omitted via raw SQL."""
    res = await db_session.execute(
        text("INSERT INTO workspaces (name, slug) VALUES ('Auto ID Corp', 'auto-id-corp') RETURNING id;")
    )
    generated_id = res.scalar_one()

    assert isinstance(generated_id, uuid.UUID)
    assert generated_id.version == 4


@pytest.mark.asyncio
async def test_workspace_timestamp_defaults_and_timezone(db_session: AsyncSession):
    """Verify PostgreSQL populates timezone-aware created_at and updated_at timestamps."""
    workspace = Workspace(name="Timezone Corp", slug="timezone-corp")
    db_session.add(workspace)
    await db_session.commit()

    stmt = select(Workspace).where(Workspace.id == workspace.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()

    assert isinstance(retrieved.created_at, datetime)
    assert isinstance(retrieved.updated_at, datetime)
    assert retrieved.created_at.tzinfo is not None
    assert retrieved.updated_at.tzinfo is not None


@pytest.mark.asyncio
async def test_workspace_updated_at_behavior(db_session: AsyncSession):
    """Verify updated_at behavior when row is modified in PostgreSQL."""
    res = await db_session.execute(
        text("INSERT INTO workspaces (name, slug) VALUES ('Timestamp Test', 'timestamp-test') RETURNING id, created_at, updated_at;")
    )
    row = res.fetchone()
    assert row is not None
    ws_id, created_at, initial_updated_at = row[0], row[1], row[2]

    stmt = select(Workspace).where(Workspace.id == ws_id)
    workspace = (await db_session.execute(stmt)).scalar_one()

    workspace.name = "Timestamp Test Modified"
    await db_session.commit()
    await db_session.refresh(workspace)

    assert workspace.name == "Timestamp Test Modified"
    assert workspace.created_at == created_at
    assert workspace.updated_at >= initial_updated_at
    assert workspace.updated_at >= workspace.created_at


@pytest.mark.asyncio
async def test_workspace_soft_deletion(db_session: AsyncSession):
    """Verify soft-deleting a Workspace marks is_deleted without physically dropping the row."""
    workspace = Workspace(name="Soft Delete Corp", slug="soft-delete-corp")
    db_session.add(workspace)
    await db_session.commit()

    now_utc = datetime.now(timezone.utc)
    workspace.deleted_at = now_utc
    await db_session.commit()

    assert workspace.is_deleted is True

    # Physical row must still exist in PostgreSQL
    raw_res = await db_session.execute(
        text("SELECT id, name, deleted_at FROM workspaces WHERE id = :id;"),
        {"id": workspace.id},
    )
    row = raw_res.fetchone()

    assert row is not None
    assert row[0] == workspace.id
    assert row[1] == "Soft Delete Corp"
    assert row[2] is not None


@pytest.mark.asyncio
async def test_workspace_slug_uniqueness_enforced_by_database(db_session: AsyncSession):
    """Verify PostgreSQL rejects duplicate identical workspace slugs."""
    w1 = Workspace(name="Workspace One", slug="duplicate-slug")
    db_session.add(w1)
    await db_session.commit()

    # Attempt inserting duplicate slug in a nested savepoint
    async with db_session.begin_nested() as savepoint:
        w2 = Workspace(name="Workspace Two", slug="duplicate-slug")
        db_session.add(w2)
        with pytest.raises(IntegrityError) as exc_info:
            await db_session.flush()

        assert "uq_workspaces_lower_slug" in str(exc_info.value)
        await savepoint.rollback()

    # Verify session recovered and is healthy
    count = (await db_session.execute(
        select(Workspace).where(Workspace.slug == "duplicate-slug")
    )).scalars().all()
    assert len(count) == 1


@pytest.mark.asyncio
async def test_workspace_case_variant_slug_rejection(db_session: AsyncSession):
    """Verify PostgreSQL rejects case variants via check constraint or functional unique index."""
    w1 = Workspace(name="Case Alpha", slug="alpha-corp")
    db_session.add(w1)
    await db_session.commit()

    # Raw SQL insert with uppercase slug to bypass Python validator
    async with db_session.begin_nested() as savepoint:
        with pytest.raises(IntegrityError) as exc_info:
            await db_session.execute(
                text("INSERT INTO workspaces (name, slug) VALUES ('Case Alpha Variant', 'ALPHA-CORP');")
            )
            await db_session.flush()

        error_msg = str(exc_info.value)
        assert "ck_workspaces_slug_format" in error_msg or "uq_workspaces_lower_slug" in error_msg
        await savepoint.rollback()

    # Verify session remains operational
    res = await db_session.execute(select(Workspace).where(Workspace.slug == "alpha-corp"))
    assert res.scalar_one().name == "Case Alpha"

