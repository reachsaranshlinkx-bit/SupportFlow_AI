"""Integration tests for PostgreSQL constraints, check rules, and partial indexes."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_active_owner_partial_unique_index_rules(db_session: AsyncSession):
    """Verify PostgreSQL partial unique index uq_workspace_memberships_single_active_owner.

    Rules tested:
    1. One active owner allowed per workspace.
    2. Duplicate active owner in same workspace is rejected.
    3. An invited owner is allowed alongside the active owner.
    4. Active admin and agent are allowed alongside the active owner.
    5. Active owners in different workspaces are allowed.
    """
    w1 = Workspace(name="Workspace One", slug="ws-one")
    w2 = Workspace(name="Workspace Two", slug="ws-two")
    u1 = User(email="owner1@example.com", full_name="Owner One")
    u2 = User(email="owner2@example.com", full_name="Owner Two")
    u3 = User(email="admin1@example.com", full_name="Admin One")
    u4 = User(email="agent1@example.com", full_name="Agent One")
    db_session.add_all([w1, w2, u1, u2, u3, u4])
    await db_session.flush()

    # Rule 1: First active owner in w1 succeeds
    mem_owner1 = WorkspaceMembership(
        workspace_id=w1.id,
        user_id=u1.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )
    db_session.add(mem_owner1)
    await db_session.flush()

    # Rule 2: Second active owner in w1 is rejected by partial unique index
    async with db_session.begin_nested() as sp_owner_conflict:
        mem_owner2_conflict = WorkspaceMembership(
            workspace_id=w1.id,
            user_id=u2.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        db_session.add(mem_owner2_conflict)
        with pytest.raises(IntegrityError) as exc_conflict:
            await db_session.flush()

        assert "uq_workspace_memberships_single_active_owner" in str(exc_conflict.value)
        await sp_owner_conflict.rollback()

    # Verify session is recovered and operational
    check_query = await db_session.execute(select(text("1")))
    assert check_query.scalar() == 1

    # Rule 3: Invited owner in w1 is allowed (status is not active)
    mem_owner2_invited = WorkspaceMembership(
        workspace_id=w1.id,
        user_id=u2.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.INVITED,
    )
    db_session.add(mem_owner2_invited)
    await db_session.flush()

    # Rule 4: Admin and Agent in w1 with active status are allowed (role is not owner)
    mem_admin = WorkspaceMembership(
        workspace_id=w1.id,
        user_id=u3.id,
        role=WorkspaceRole.ADMIN,
        status=MembershipStatus.ACTIVE,
    )
    mem_agent = WorkspaceMembership(
        workspace_id=w1.id,
        user_id=u4.id,
        role=WorkspaceRole.AGENT,
        status=MembershipStatus.ACTIVE,
    )
    db_session.add_all([mem_admin, mem_agent])
    await db_session.flush()

    # Rule 5: Active owner in different workspace w2 is allowed
    mem_w2_owner = WorkspaceMembership(
        workspace_id=w2.id,
        user_id=u1.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )
    db_session.add(mem_w2_owner)
    await db_session.commit()

    # Verify all allowed memberships persist
    w1_mems = (await db_session.execute(
        select(WorkspaceMembership).where(WorkspaceMembership.workspace_id == w1.id)
    )).scalars().all()
    assert len(w1_mems) == 4

    w2_mems = (await db_session.execute(
        select(WorkspaceMembership).where(WorkspaceMembership.workspace_id == w2.id)
    )).scalars().all()
    assert len(w2_mems) == 1


@pytest.mark.asyncio
async def test_duplicate_membership_rejected_by_composite_unique(db_session: AsyncSession):
    """Verify PostgreSQL rejects duplicate membership for same user in same workspace."""
    workspace = Workspace(name="Unique Test Corp", slug="unique-test-corp")
    user = User(email="test.user@unique.io", full_name="Test User")
    db_session.add_all([workspace, user])
    await db_session.flush()

    mem1 = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.VIEWER,
    )
    db_session.add(mem1)
    await db_session.flush()

    async with db_session.begin_nested() as savepoint:
        mem2 = WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=user.id,
            role=WorkspaceRole.ADMIN,
        )
        db_session.add(mem2)
        with pytest.raises(IntegrityError) as exc_info:
            await db_session.flush()

        assert "uq_workspace_memberships_workspace_id_user_id" in str(exc_info.value)
        await savepoint.rollback()

    # Verify session remains operational
    res = await db_session.execute(select(text("1")))
    assert res.scalar() == 1


@pytest.mark.asyncio
async def test_workspace_check_constraints(db_session: AsyncSession):
    """Verify PostgreSQL check constraints on workspaces table."""
    # 1. Invalid slug format (consecutive hyphens) rejected by ck_workspaces_slug_format
    async with db_session.begin_nested() as sp_slug:
        with pytest.raises(IntegrityError) as exc_slug:
            await db_session.execute(
                text("INSERT INTO workspaces (name, slug) VALUES ('Invalid Slug WS', 'invalid--slug');")
            )
            await db_session.flush()
        assert "ck_workspaces_slug_format" in str(exc_slug.value)
        await sp_slug.rollback()

    # 2. Empty name rejected by ck_workspaces_name_not_empty
    async with db_session.begin_nested() as sp_name:
        with pytest.raises(IntegrityError) as exc_name:
            await db_session.execute(
                text("INSERT INTO workspaces (name, slug) VALUES ('   ', 'valid-slug');")
            )
            await db_session.flush()
        assert "ck_workspaces_name_not_empty" in str(exc_name.value)
        await sp_name.rollback()

    # Verify session is operational
    res = await db_session.execute(select(text("1")))
    assert res.scalar() == 1


@pytest.mark.asyncio
async def test_membership_check_constraints(db_session: AsyncSession):
    """Verify PostgreSQL check constraints on workspace_memberships table."""
    workspace = Workspace(name="Check WS", slug="check-ws")
    user = User(email="check.user@example.com", full_name="Check User")
    db_session.add_all([workspace, user])
    await db_session.flush()

    # 1. Invalid role rejected by ck_workspace_memberships_role
    async with db_session.begin_nested() as sp_role:
        with pytest.raises(IntegrityError) as exc_role:
            await db_session.execute(
                text("""
                    INSERT INTO workspace_memberships (workspace_id, user_id, role, status)
                    VALUES (:w, :u, 'superadmin', 'active');
                """),
                {"w": workspace.id, "u": user.id},
            )
            await db_session.flush()
        assert "ck_workspace_memberships_role" in str(exc_role.value)
        await sp_role.rollback()

    # 2. Invalid status rejected by ck_workspace_memberships_status
    async with db_session.begin_nested() as sp_status:
        with pytest.raises(IntegrityError) as exc_status:
            await db_session.execute(
                text("""
                    INSERT INTO workspace_memberships (workspace_id, user_id, role, status)
                    VALUES (:w, :u, 'agent', 'banned');
                """),
                {"w": workspace.id, "u": user.id},
            )
            await db_session.flush()
        assert "ck_workspace_memberships_status" in str(exc_status.value)
        await sp_status.rollback()

    # Session remains operational
    res = await db_session.execute(select(text("1")))
    assert res.scalar() == 1

