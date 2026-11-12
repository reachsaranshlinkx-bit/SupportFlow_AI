"""Integration tests for User persistence, normalization, and constraints in PostgreSQL."""

from datetime import datetime, timezone
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_create_and_retrieve_user(db_session: AsyncSession):
    """Verify creating and retrieving a User from PostgreSQL."""
    user = User(email="agent@supportflow.io", full_name="Agent Smith")
    db_session.add(user)
    await db_session.commit()

    stmt = select(User).where(User.id == user.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()

    assert retrieved.id == user.id
    assert retrieved.email == "agent@supportflow.io"
    assert retrieved.full_name == "Agent Smith"
    assert retrieved.is_active is True
    assert retrieved.deleted_at is None
    assert retrieved.is_deleted is False


@pytest.mark.asyncio
async def test_user_email_normalization(db_session: AsyncSession):
    """Verify email address is normalized to lowercase and trimmed."""
    user = User(email="  Lead.Admin@SupportFlow.IO  ", full_name="Admin Lead")
    db_session.add(user)
    await db_session.commit()

    stmt = select(User).where(User.id == user.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()

    assert retrieved.email == "lead.admin@supportflow.io"


@pytest.mark.asyncio
async def test_user_case_insensitive_email_uniqueness_in_database(db_session: AsyncSession):
    """Verify PostgreSQL functional index uq_users_lower_email rejects case variants."""
    user1 = User(email="unique.user@example.com", full_name="Unique User")
    db_session.add(user1)
    await db_session.commit()

    # Raw SQL insert with uppercase email to bypass Python validator
    async with db_session.begin_nested() as savepoint:
        with pytest.raises(IntegrityError) as exc_info:
            await db_session.execute(
                text("INSERT INTO users (email, full_name, hashed_password) VALUES ('UNIQUE.USER@EXAMPLE.COM', 'Duplicate User', 'hash123');")
            )
            await db_session.flush()

        assert "uq_users_lower_email" in str(exc_info.value)
        await savepoint.rollback()

    # Verify session remains healthy
    users = (await db_session.execute(
        select(User).where(User.email == "unique.user@example.com")
    )).scalars().all()
    assert len(users) == 1


@pytest.mark.asyncio
async def test_user_is_active_server_default(db_session: AsyncSession):
    """Verify is_active defaults to True via PostgreSQL server_default."""
    res = await db_session.execute(
        text("INSERT INTO users (email, full_name, hashed_password) VALUES ('server-def@example.com', 'Default Active', 'hash123') RETURNING is_active;")
    )
    is_active = res.scalar_one()
    assert is_active is True


@pytest.mark.asyncio
async def test_user_timestamp_defaults(db_session: AsyncSession):
    """Verify created_at and updated_at timestamps are timezone-aware."""
    user = User(email="time.user@example.com", full_name="Time User")
    db_session.add(user)
    await db_session.commit()

    stmt = select(User).where(User.id == user.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()

    assert isinstance(retrieved.created_at, datetime)
    assert isinstance(retrieved.updated_at, datetime)
    assert retrieved.created_at.tzinfo is not None
    assert retrieved.updated_at.tzinfo is not None


@pytest.mark.asyncio
async def test_user_soft_deletion(db_session: AsyncSession):
    """Verify soft-deleting a User marks is_deleted without physically dropping the row."""
    user = User(email="soft.delete@example.com", full_name="Soft Delete User")
    db_session.add(user)
    await db_session.commit()

    user.deleted_at = datetime.now(timezone.utc)
    await db_session.commit()

    assert user.is_deleted is True

    # Confirm row is physically retained in PostgreSQL
    raw_res = await db_session.execute(
        text("SELECT id, email, deleted_at FROM users WHERE id = :id;"),
        {"id": user.id},
    )
    row = raw_res.fetchone()
    assert row is not None
    assert row[1] == "soft.delete@example.com"
    assert row[2] is not None


@pytest.mark.asyncio
async def test_user_empty_fields_rejected_by_check_constraints(db_session: AsyncSession):
    """Verify PostgreSQL check constraints reject empty strings and whitespace-only data."""
    # 1. Empty email rejected by ck_users_email_not_empty
    async with db_session.begin_nested() as sp1:
        with pytest.raises(IntegrityError) as exc1:
            await db_session.execute(
                text("INSERT INTO users (email, full_name, hashed_password) VALUES ('   ', 'Valid Name', 'hash123');")
            )
            await db_session.flush()
        assert "ck_users_email_not_empty" in str(exc1.value)
        await sp1.rollback()

    # 2. Empty full_name rejected by ck_users_full_name_not_empty
    async with db_session.begin_nested() as sp2:
        with pytest.raises(IntegrityError) as exc2:
            await db_session.execute(
                text("INSERT INTO users (email, full_name, hashed_password) VALUES ('valid.email@example.com', '   ', 'hash123');")
            )
            await db_session.flush()
        assert "ck_users_full_name_not_empty" in str(exc2.value)
        await sp2.rollback()

    # 3. Empty hashed_password rejected by ck_users_hashed_password_not_empty
    async with db_session.begin_nested() as sp3:
        with pytest.raises(IntegrityError) as exc3:
            await db_session.execute(
                text("INSERT INTO users (email, full_name, hashed_password) VALUES ('valid.pass@example.com', 'Valid Name', '   ');")
            )
            await db_session.flush()
        assert "ck_users_hashed_password_not_empty" in str(exc3.value)
        await sp3.rollback()

    # Session is healthy after rollbacks
    res = await db_session.execute(select(text("1")))
    assert res.scalar() == 1
