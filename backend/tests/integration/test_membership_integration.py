"""Integration tests for WorkspaceMembership persistence, relationships, and foreign keys in PostgreSQL."""

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_membership_creation_and_retrieval(db_session: AsyncSession):
    """Verify creating and retrieving a WorkspaceMembership."""
    workspace = Workspace(name="Relational Corp", slug="relational-corp")
    user = User(email="member@relational.io", full_name="Relational Member")
    db_session.add_all([workspace, user])
    await db_session.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.AGENT,
        status=MembershipStatus.ACTIVE,
    )
    db_session.add(membership)
    await db_session.commit()

    stmt = select(WorkspaceMembership).where(WorkspaceMembership.id == membership.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()

    assert retrieved.id == membership.id
    assert retrieved.workspace_id == workspace.id
    assert retrieved.user_id == user.id
    assert retrieved.role == WorkspaceRole.AGENT
    assert retrieved.status == MembershipStatus.ACTIVE
    assert retrieved.joined_at is None


@pytest.mark.asyncio
async def test_membership_explicit_role_assignment(db_session: AsyncSession):
    """Verify all valid roles can be explicitly assigned and persisted in PostgreSQL."""
    workspace = Workspace(name="Roles Workspace", slug="roles-workspace")
    db_session.add(workspace)
    await db_session.flush()

    for r in [WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.AGENT, WorkspaceRole.VIEWER]:
        user = User(email=f"{r.value}@roles.io", full_name=f"Role {r.value}")
        db_session.add(user)
        await db_session.flush()

        mem = WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=user.id,
            role=r,
            status=MembershipStatus.INVITED,
        )
        db_session.add(mem)
        await db_session.commit()

        stmt = select(WorkspaceMembership).where(WorkspaceMembership.id == mem.id)
        persisted = (await db_session.execute(stmt)).scalar_one()
        assert persisted.role == r.value


@pytest.mark.asyncio
async def test_membership_status_default_is_invited(db_session: AsyncSession):
    """Verify status defaults to 'invited' when omitted."""
    workspace = Workspace(name="Status Default Corp", slug="status-default-corp")
    user = User(email="invited@status.io", full_name="Invited User")
    db_session.add_all([workspace, user])
    await db_session.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.VIEWER,
    )
    db_session.add(membership)
    await db_session.commit()

    stmt = select(WorkspaceMembership).where(WorkspaceMembership.id == membership.id)
    retrieved = (await db_session.execute(stmt)).scalar_one()
    assert retrieved.status == MembershipStatus.INVITED


@pytest.mark.asyncio
async def test_membership_relationship_loading(db_session: AsyncSession):
    """Verify eager loading of workspace and user relationships."""
    workspace = Workspace(name="Graph Workspace", slug="graph-workspace")
    user = User(email="graph.user@example.com", full_name="Graph User")
    db_session.add_all([workspace, user])
    await db_session.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.ADMIN,
        status=MembershipStatus.ACTIVE,
    )
    db_session.add(membership)
    await db_session.commit()

    # Forward navigation: membership -> workspace, membership -> user
    stmt = (
        select(WorkspaceMembership)
        .where(WorkspaceMembership.id == membership.id)
        .options(joinedload(WorkspaceMembership.workspace), joinedload(WorkspaceMembership.user))
    )
    retrieved = (await db_session.execute(stmt)).scalar_one()
    assert retrieved.workspace.name == "Graph Workspace"
    assert retrieved.user.email == "graph.user@example.com"

    # Reverse navigation: workspace -> memberships
    ws_stmt = (
        select(Workspace)
        .where(Workspace.id == workspace.id)
        .options(selectinload(Workspace.memberships))
    )
    ws_retrieved = (await db_session.execute(ws_stmt)).scalar_one()
    assert len(ws_retrieved.memberships) == 1
    assert ws_retrieved.memberships[0].role == WorkspaceRole.ADMIN


@pytest.mark.asyncio
async def test_membership_composite_unique_constraint(db_session: AsyncSession):
    """Verify PostgreSQL rejects duplicate (workspace_id, user_id) pairs."""
    workspace = Workspace(name="Dup WS", slug="dup-ws")
    user = User(email="dup.user@example.com", full_name="Dup User")
    db_session.add_all([workspace, user])
    await db_session.flush()

    mem1 = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.AGENT,
    )
    db_session.add(mem1)
    await db_session.commit()

    # Attempt second membership for same user in same workspace
    async with db_session.begin_nested() as savepoint:
        mem2 = WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=user.id,
            role=WorkspaceRole.VIEWER,
        )
        db_session.add(mem2)
        with pytest.raises(IntegrityError) as exc_info:
            await db_session.flush()

        assert "uq_workspace_memberships_workspace_id_user_id" in str(exc_info.value)
        await savepoint.rollback()

    # Verify session is operational
    count = (await db_session.execute(
        select(WorkspaceMembership).where(WorkspaceMembership.workspace_id == workspace.id)
    )).scalars().all()
    assert len(count) == 1


@pytest.mark.asyncio
async def test_workspace_deletion_cascades_to_memberships(db_session: AsyncSession):
    """Verify deleting a Workspace CASCADE-deletes its associated memberships in PostgreSQL."""
    workspace = Workspace(name="Cascade Corp", slug="cascade-corp")
    user = User(email="cascade.member@example.com", full_name="Cascade Member")
    db_session.add_all([workspace, user])
    await db_session.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.AGENT,
    )
    db_session.add(membership)
    await db_session.commit()

    # Execute physical DELETE on workspace via PostgreSQL
    await db_session.execute(
        text("DELETE FROM workspaces WHERE id = :id;"),
        {"id": workspace.id},
    )
    await db_session.flush()

    # Verify associated membership was cascade-deleted by PostgreSQL
    raw_res = await db_session.execute(
        text("SELECT count(*) FROM workspace_memberships WHERE workspace_id = :id;"),
        {"id": workspace.id},
    )
    count = raw_res.scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_user_deletion_restricted_when_memberships_exist(db_session: AsyncSession):
    """Verify deleting a User with active memberships is RESTRICTED by PostgreSQL."""
    workspace = Workspace(name="Restrict Corp", slug="restrict-corp")
    user = User(email="restrict.user@example.com", full_name="Restrict User")
    db_session.add_all([workspace, user])
    await db_session.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.VIEWER,
    )
    db_session.add(membership)
    await db_session.commit()

    # Attempt deleting user directly in PostgreSQL
    async with db_session.begin_nested() as savepoint:
        with pytest.raises(IntegrityError) as exc_info:
            await db_session.execute(
                text("DELETE FROM users WHERE id = :id;"),
                {"id": user.id},
            )
            await db_session.flush()

        assert "fk_workspace_memberships_user_id_users" in str(exc_info.value)
        await savepoint.rollback()

    # User still exists
    user_check = await db_session.execute(select(User).where(User.id == user.id))
    assert user_check.scalar_one() is not None

