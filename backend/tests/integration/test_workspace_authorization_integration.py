"""PostgreSQL integration tests for SupportFlow Workspace & Membership Authorization.

Tests end-to-end HTTP workspace authorization, RBAC permission hierarchy,
multi-tenant isolation, concurrent operations, and lifecycle transitions using
the real FastAPI application, ASGITransport, and PostgreSQL (supportflow_test).

Strictly verifies:
- Connection safety: current_database() == 'supportflow_test'
- Clean database teardown with zero persistent domain records
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from datetime import datetime

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import bindparam, delete, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.security import get_password_hash
from app.core.token import create_access_token
from app.db.session import get_db_session
from app.main import app
from app.models.knowledge import KnowledgeBase
from app.models.membership import (
    MembershipStatus,
    WorkspaceMembership,
    WorkspaceRole,
)
from app.models.user import User
from app.models.workspace import Workspace

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Database Safety and Fixtures
# ---------------------------------------------------------------------------


_active_ws_auth_tracker: ContextVar[tuple[set[uuid.UUID], set[uuid.UUID]] | None] = (
    ContextVar("_active_ws_auth_tracker", default=None)
)


def _track_user_id(user_id: uuid.UUID | str) -> None:
    tracker = _active_ws_auth_tracker.get()
    if tracker is not None:
        uid = user_id if isinstance(user_id, uuid.UUID) else uuid.UUID(str(user_id))
        tracker[0].add(uid)


def _track_workspace_id(workspace_id: uuid.UUID | str) -> None:
    tracker = _active_ws_auth_tracker.get()
    if tracker is not None:
        wid = (
            workspace_id
            if isinstance(workspace_id, uuid.UUID)
            else uuid.UUID(str(workspace_id))
        )
        tracker[1].add(wid)


def _unique_test_email(prefix: str, domain: str = "sf.io") -> str:
    return f"{prefix}_{uuid.uuid4().hex}@{domain}"


@pytest_asyncio.fixture(autouse=True)
async def cleanup_database_tables(
    test_engine: AsyncEngine,
) -> AsyncGenerator[None, None]:
    """Verify supportflow_test identity and clean up only records created by the current test."""
    async with test_engine.connect() as conn:
        db_name = await conn.scalar(text("SELECT current_database();"))
        if db_name != "supportflow_test":
            raise RuntimeError(
                f"CRITICAL SAFETY VIOLATION: Integration tests connected to '{db_name}' instead of 'supportflow_test'!"
            )

    user_ids: set[uuid.UUID] = set()
    workspace_ids: set[uuid.UUID] = set()
    token = _active_ws_auth_tracker.set((user_ids, workspace_ids))

    try:
        yield
    finally:
        _active_ws_auth_tracker.reset(token)
        if user_ids or workspace_ids:
            async with test_engine.begin() as conn:
                db_name = await conn.scalar(text("SELECT current_database();"))
                if db_name != "supportflow_test":
                    raise RuntimeError(
                        f"CRITICAL SAFETY VIOLATION: Refusing cleanup on '{db_name}' instead of 'supportflow_test'!"
                    )

                if workspace_ids:
                    ws_list = list(workspace_ids)
                    await conn.execute(
                        delete(WorkspaceMembership).where(
                            WorkspaceMembership.workspace_id.in_(ws_list)
                        )
                    )
                    await conn.execute(
                        delete(KnowledgeBase).where(
                            KnowledgeBase.workspace_id.in_(ws_list)
                        )
                    )
                    await conn.execute(
                        delete(Workspace).where(Workspace.id.in_(ws_list))
                    )

                if user_ids:
                    delete_users_stmt = text(
                        """
                        DELETE FROM users AS u
                        WHERE u.id = ANY(:uids)
                        AND NOT EXISTS (
                            SELECT 1
                            FROM knowledge_document_upload_archive_events AS e
                            WHERE e.actor_user_id = u.id
                        )
                        AND NOT EXISTS (
                            SELECT 1
                            FROM platform_operator_audit_events AS e
                            WHERE e.actor_user_id = u.id
                            OR e.target_user_id = u.id
                        );
                        """
                    ).bindparams(bindparam("uids", type_=ARRAY(PG_UUID(as_uuid=True))))
                    await conn.execute(delete_users_stmt, {"uids": list(user_ids)})


@pytest_asyncio.fixture
async def integration_sessionmaker(
    test_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Provide an async session factory bound strictly to supportflow_test."""
    return async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest_asyncio.fixture
async def client(
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    """Provide an AsyncClient making HTTP requests against the real FastAPI app with isolated sessions."""

    async def override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        async with integration_sessionmaker() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    app.dependency_overrides[get_db_session] = override_get_db_session

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as http_client:
        yield http_client

    app.dependency_overrides.pop(get_db_session, None)


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------


async def _create_user(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    email: str,
    password: str = "StrongP@ss123!",
    full_name: str = "Test User",
    is_active: bool = True,
    is_verified: bool = True,
    deleted_at: datetime | None = None,
) -> User:
    """Persist a user directly to supportflow_test."""
    async with sessionmaker_obj() as db:
        hashed = get_password_hash(password)
        user = User(
            email=email.strip().lower(),
            full_name=full_name.strip(),
            hashed_password=hashed,
            is_active=is_active,
            is_verified=is_verified,
            deleted_at=deleted_at,
        )
        db.add(user)
        await db.commit()
        _track_user_id(user.id)
        await db.refresh(user)
        return user


def _auth_headers(user: User) -> dict[str, str]:
    """Construct Bearer authorization headers for a given user."""
    token = create_access_token(user_id=user.id, settings_obj=settings)
    return {"Authorization": f"Bearer {token}"}


def _extract_error_detail(resp) -> str:
    """Extract human-readable error detail from FastAPI standard or custom error responses."""
    data = resp.json()
    if isinstance(data, dict):
        if (
            "error" in data
            and isinstance(data["error"], dict)
            and "message" in data["error"]
        ):
            return data["error"]["message"]
        if "detail" in data:
            return data["detail"]
    return str(data)


# ---------------------------------------------------------------------------
# Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_workspace_creation_atomic_owner_assignment(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """1. Workspace creation with atomic Owner membership assignment."""
    owner = await _create_user(
        integration_sessionmaker,
        email=_unique_test_email("owner_create", "supportflow.io"),
        full_name="Workspace Founder",
    )

    payload = {
        "name": "Acme Support",
        "slug": "acme-support",
    }
    response = await client.post(
        "/api/v1/workspaces",
        json=payload,
        headers=_auth_headers(owner),
    )
    assert response.status_code == 201
    data = response.json()
    _track_workspace_id(data["id"])
    workspace_id = uuid.UUID(data["id"])
    assert data["name"] == "Acme Support"
    assert data["slug"] == "acme-support"

    # Verify atomic database persistence
    async with integration_sessionmaker() as db:
        ws_stmt = select(Workspace).where(Workspace.id == workspace_id)
        ws = (await db.execute(ws_stmt)).scalar_one_or_none()

        assert ws is not None
        assert ws.name == "Acme Support"
        assert ws.slug == "acme-support"
        assert ws.deleted_at is None
        assert ws.is_deleted is False

        mem_stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id
        )
        memberships = (await db.execute(mem_stmt)).scalars().all()

        assert len(memberships) == 1

        membership = memberships[0]
        assert membership.user_id == owner.id
        assert membership.role == WorkspaceRole.OWNER
        assert membership.status == MembershipStatus.ACTIVE

        # Verify default Knowledge Base was created atomically
        kb_stmt = select(KnowledgeBase).where(
            KnowledgeBase.workspace_id == workspace_id,
            KnowledgeBase.is_default.is_(True),
            KnowledgeBase.deleted_at.is_(None),
        )

        knowledge_base = (await db.execute(kb_stmt)).scalar_one()

        assert knowledge_base.name == "Default Knowledge Base"
        assert knowledge_base.slug == "default"
        assert knowledge_base.description == "Primary workspace knowledge base."
        assert knowledge_base.is_default is True


@pytest.mark.asyncio
async def test_slug_collision_and_rollback(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """2. Slug collision returns 409 Conflict and executes clean rollback."""
    user1 = await _create_user(
        integration_sessionmaker,
        email=_unique_test_email("user1_slug", "supportflow.io"),
        full_name="User One",
    )
    user2 = await _create_user(
        integration_sessionmaker,
        email=_unique_test_email("user2_slug", "supportflow.io"),
        full_name="User Two",
    )

    # First creation succeeds
    resp1 = await client.post(
        "/api/v1/workspaces",
        json={"name": "Duplicate Corp", "slug": "dup-slug"},
        headers=_auth_headers(user1),
    )
    assert resp1.status_code == 201
    first_workspace_id = uuid.UUID(resp1.json()["id"])
    _track_workspace_id(first_workspace_id)

    # Second creation with identical slug fails with 409
    resp2 = await client.post(
        "/api/v1/workspaces",
        json={"name": "Duplicate Impostor", "slug": "dup-slug"},
        headers=_auth_headers(user2),
    )
    assert resp2.status_code == 409
    assert _extract_error_detail(resp2) == "Workspace slug already taken"

    # Uppercase/invalid slug fails schema validation with 422
    resp_invalid = await client.post(
        "/api/v1/workspaces",
        json={"name": "Upper Corp", "slug": "DUP-SLUG"},
        headers=_auth_headers(user2),
    )
    assert resp_invalid.status_code == 422

    # Verify no orphan workspace, membership or Knowledge Base exists
    async with integration_sessionmaker() as db:
        ws_count = (
            await db.execute(
                select(func.count(Workspace.id)).where(
                    Workspace.id == first_workspace_id
                )
            )
        ).scalar_one()
        assert ws_count == 1

        mem_count = (
            await db.execute(
                select(func.count(WorkspaceMembership.id)).where(
                    WorkspaceMembership.workspace_id == first_workspace_id
                )
            )
        ).scalar_one()
        assert mem_count == 1

        kb_count = (
            await db.execute(
                select(func.count(KnowledgeBase.id)).where(
                    KnowledgeBase.workspace_id == first_workspace_id
                )
            )
        ).scalar_one()
        assert kb_count == 1, f"Expected 1 Knowledge Base, found {kb_count}"

    # Slug collision on PATCH also returns 409
    resp_other = await client.post(
        "/api/v1/workspaces",
        json={"name": "Other Corp", "slug": "other-slug"},
        headers=_auth_headers(user2),
    )
    assert resp_other.status_code == 201
    ws2_id = resp_other.json()["id"]
    _track_workspace_id(ws2_id)

    resp_patch = await client.patch(
        f"/api/v1/workspaces/{ws2_id}",
        json={"slug": "dup-slug"},
        headers=_auth_headers(user2),
    )
    assert resp_patch.status_code == 409
    assert _extract_error_detail(resp_patch) == "Workspace slug already taken"


@pytest.mark.asyncio
async def test_unverified_user_rejection_and_m4_me_compatibility(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """3. Unverified user rejection and M4 /me compatibility."""
    unverified_email = _unique_test_email("unverified", "supportflow.io")
    unverified_user = await _create_user(
        integration_sessionmaker,
        email=unverified_email,
        is_verified=False,
    )

    unverified_headers = _auth_headers(unverified_user)
    dummy_uuid = uuid.uuid4()

    # Workspace operations require verified email (403)
    resp_create = await client.post(
        "/api/v1/workspaces",
        json={"name": "Unverified Corp", "slug": "unverified-corp"},
        headers=unverified_headers,
    )
    assert resp_create.status_code == 403
    assert _extract_error_detail(resp_create) == "Email verification required"

    resp_get = await client.get(
        f"/api/v1/workspaces/{dummy_uuid}",
        headers=unverified_headers,
    )
    assert resp_get.status_code == 403
    assert _extract_error_detail(resp_get) == "Email verification required"

    resp_accept = await client.post(
        f"/api/v1/invitations/{dummy_uuid}/accept",
        headers=unverified_headers,
    )
    assert resp_accept.status_code == 403
    assert _extract_error_detail(resp_accept) == "Email verification required"

    # M4 compatibility: Unverified user can retrieve /me profile with empty workspaces
    resp_me = await client.get("/api/v1/auth/me", headers=unverified_headers)
    assert resp_me.status_code == 200
    data = resp_me.json()
    assert data["email"] == unverified_email
    assert data["is_verified"] is False
    assert data["workspaces"] == []


@pytest.mark.asyncio
async def test_anti_idor_404_for_foreign_missing_and_soft_deleted_workspaces(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """4. Anti-IDOR 404 for foreign, missing, and soft-deleted workspaces."""
    user_a = await _create_user(
        integration_sessionmaker,
        email=_unique_test_email("user_a_idor", "supportflow.io"),
    )
    user_b = await _create_user(
        integration_sessionmaker,
        email=_unique_test_email("user_b_idor", "supportflow.io"),
    )

    # User A creates Workspace A
    res_a = await client.post(
        "/api/v1/workspaces",
        json={"name": "Workspace A", "slug": "workspace-a"},
        headers=_auth_headers(user_a),
    )
    ws_a_id = res_a.json()["id"]
    _track_workspace_id(ws_a_id)

    # 1. Foreign workspace lookup returns 404
    res_foreign = await client.get(
        f"/api/v1/workspaces/{ws_a_id}",
        headers=_auth_headers(user_b),
    )
    assert res_foreign.status_code == 404
    assert _extract_error_detail(res_foreign) == "Workspace not found"

    # 2. Missing random UUID returns 404
    res_missing = await client.get(
        f"/api/v1/workspaces/{uuid.uuid4()}",
        headers=_auth_headers(user_a),
    )
    assert res_missing.status_code == 404
    assert _extract_error_detail(res_missing) == "Workspace not found"

    # 3. Soft-delete Workspace A
    del_res = await client.delete(
        f"/api/v1/workspaces/{ws_a_id}",
        headers=_auth_headers(user_a),
    )
    assert del_res.status_code == 200

    # 4. Soft-deleted workspace returns 404 to owner and foreign user alike
    res_deleted_owner = await client.get(
        f"/api/v1/workspaces/{ws_a_id}",
        headers=_auth_headers(user_a),
    )
    assert res_deleted_owner.status_code == 404
    assert _extract_error_detail(res_deleted_owner) == "Workspace not found"

    res_deleted_foreign = await client.get(
        f"/api/v1/workspaces/{ws_a_id}",
        headers=_auth_headers(user_b),
    )
    assert res_deleted_foreign.status_code == 404
    assert _extract_error_detail(res_deleted_foreign) == "Workspace not found"


@pytest.mark.asyncio
async def test_role_permission_hierarchy(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """5. Owner/Admin/Agent/Viewer permission hierarchy."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_role")
    )
    admin = await _create_user(
        integration_sessionmaker, email=_unique_test_email("admin_role")
    )
    agent = await _create_user(
        integration_sessionmaker, email=_unique_test_email("agent_role")
    )
    viewer = await _create_user(
        integration_sessionmaker, email=_unique_test_email("viewer_role")
    )

    # Create workspace
    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Hierarchy Corp", "slug": "hierarchy-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = res_ws.json()["id"]
    _track_workspace_id(ws_id)

    # Directly populate memberships for admin, agent, viewer
    async with integration_sessionmaker() as db:
        m_admin = WorkspaceMembership(
            workspace_id=uuid.UUID(ws_id),
            user_id=admin.id,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        m_agent = WorkspaceMembership(
            workspace_id=uuid.UUID(ws_id),
            user_id=agent.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.ACTIVE,
        )
        m_viewer = WorkspaceMembership(
            workspace_id=uuid.UUID(ws_id),
            user_id=viewer.id,
            role=WorkspaceRole.VIEWER,
            status=MembershipStatus.ACTIVE,
        )
        db.add_all([m_admin, m_agent, m_viewer])
        await db.commit()

    # A. Owner has full permissions
    assert (
        await client.get(f"/api/v1/workspaces/{ws_id}", headers=_auth_headers(owner))
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws_id}",
            json={"name": "Hierarchy Corp Updated"},
            headers=_auth_headers(owner),
        )
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/workspaces/{ws_id}/members", headers=_auth_headers(owner)
        )
    ).status_code == 200

    # B. Admin can update workspace name, but CANNOT delete workspace
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws_id}",
            json={"name": "Admin Updated Corp"},
            headers=_auth_headers(admin),
        )
    ).status_code == 200
    del_admin = await client.delete(
        f"/api/v1/workspaces/{ws_id}", headers=_auth_headers(admin)
    )
    assert del_admin.status_code == 403
    assert _extract_error_detail(del_admin) == "Insufficient workspace permissions"

    # C. Agent can read, but CANNOT update workspace, CANNOT delete workspace, CANNOT invite
    assert (
        await client.get(f"/api/v1/workspaces/{ws_id}", headers=_auth_headers(agent))
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/workspaces/{ws_id}/members", headers=_auth_headers(agent)
        )
    ).status_code == 200
    patch_agent = await client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "Agent Hack"},
        headers=_auth_headers(agent),
    )
    assert patch_agent.status_code == 403
    invite_agent = await client.post(
        f"/api/v1/workspaces/{ws_id}/invitations",
        json={"email": "nobody@sf.io", "role": "viewer"},
        headers=_auth_headers(agent),
    )
    assert invite_agent.status_code == 403

    # D. Viewer can read, but CANNOT update, invite, or modify roles
    assert (
        await client.get(f"/api/v1/workspaces/{ws_id}", headers=_auth_headers(viewer))
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/workspaces/{ws_id}/members", headers=_auth_headers(viewer)
        )
    ).status_code == 200
    patch_viewer = await client.patch(
        f"/api/v1/workspaces/{ws_id}",
        json={"name": "Viewer Hack"},
        headers=_auth_headers(viewer),
    )
    assert patch_viewer.status_code == 403
    role_viewer = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{agent.id}",
        json={"role": "admin"},
        headers=_auth_headers(viewer),
    )
    assert role_viewer.status_code == 403


@pytest.mark.asyncio
async def test_admin_invitation_and_role_escalation_restrictions(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """6. Admin invitation and role-escalation restrictions."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_esc")
    )
    admin = await _create_user(
        integration_sessionmaker, email=_unique_test_email("admin_esc")
    )
    other_admin = await _create_user(
        integration_sessionmaker, email=_unique_test_email("other_admin_esc")
    )
    agent = await _create_user(
        integration_sessionmaker, email=_unique_test_email("agent_esc")
    )
    candidate_agent = await _create_user(
        integration_sessionmaker, email=_unique_test_email("cand_agent")
    )
    candidate_admin = await _create_user(
        integration_sessionmaker, email=_unique_test_email("cand_admin")
    )

    # Create workspace with owner
    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Escalation Check", "slug": "esc-check"},
        headers=_auth_headers(owner),
    )
    ws_id = res_ws.json()["id"]
    _track_workspace_id(ws_id)

    # Add admin and agent
    async with integration_sessionmaker() as db:
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=uuid.UUID(ws_id),
                    user_id=admin.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=uuid.UUID(ws_id),
                    user_id=other_admin.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=uuid.UUID(ws_id),
                    user_id=agent.id,
                    role=WorkspaceRole.AGENT,
                    status=MembershipStatus.ACTIVE,
                ),
            ]
        )
        await db.commit()

    admin_headers = _auth_headers(admin)

    # 1. Admin CAN invite agent
    resp_inv_agent = await client.post(
        f"/api/v1/workspaces/{ws_id}/invitations",
        json={"email": candidate_agent.email, "role": "agent"},
        headers=admin_headers,
    )
    assert resp_inv_agent.status_code == 201

    # 2. Admin CANNOT invite admin (403)
    resp_inv_admin = await client.post(
        f"/api/v1/workspaces/{ws_id}/invitations",
        json={"email": candidate_admin.email, "role": "admin"},
        headers=admin_headers,
    )
    assert resp_inv_admin.status_code == 403
    assert (
        _extract_error_detail(resp_inv_admin)
        == "Admins cannot invite users as administrator or owner"
    )

    # 3. Inviting as owner is rejected (400)
    resp_inv_owner = await client.post(
        f"/api/v1/workspaces/{ws_id}/invitations",
        json={"email": candidate_admin.email, "role": "owner"},
        headers=admin_headers,
    )
    assert resp_inv_owner.status_code == 400
    assert (
        _extract_error_detail(resp_inv_owner)
        == "Cannot invite another user as workspace owner"
    )

    # 4. Admin CANNOT promote agent to admin (403)
    resp_promote_admin = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{agent.id}",
        json={"role": "admin"},
        headers=admin_headers,
    )
    assert resp_promote_admin.status_code == 403
    assert (
        _extract_error_detail(resp_promote_admin)
        == "Admins can only assign agent or viewer roles"
    )

    # 5. Admin CANNOT promote agent to owner (403)
    resp_promote_owner = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{agent.id}",
        json={"role": "owner"},
        headers=admin_headers,
    )
    assert resp_promote_owner.status_code == 403
    assert (
        _extract_error_detail(resp_promote_owner)
        == "Admins can only assign agent or viewer roles"
    )

    # 6. Admin CANNOT modify another admin's membership (403)
    resp_demote_admin = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{other_admin.id}",
        json={"role": "agent"},
        headers=admin_headers,
    )
    assert resp_demote_admin.status_code == 403
    assert (
        _extract_error_detail(resp_demote_admin)
        == "Admins cannot modify administrators or the workspace owner"
    )

    # 7. Admin CANNOT modify owner's membership (403)
    resp_modify_owner = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner.id}",
        json={"role": "agent"},
        headers=admin_headers,
    )
    assert resp_modify_owner.status_code == 403
    assert (
        _extract_error_detail(resp_modify_owner)
        == "Admins cannot modify administrators or the workspace owner"
    )


@pytest.mark.asyncio
async def test_invitation_lifecycle_and_foreign_idor_protection(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """7. Invitation acceptance, rejection and foreign invitation 404."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_inv")
    )
    invitee_accept = await _create_user(
        integration_sessionmaker, email=_unique_test_email("invitee_acc")
    )
    invitee_reject = await _create_user(
        integration_sessionmaker, email=_unique_test_email("invitee_rej")
    )
    foreign_user = await _create_user(
        integration_sessionmaker, email=_unique_test_email("foreign_inv")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Invite Corp", "slug": "invite-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = res_ws.json()["id"]
    _track_workspace_id(ws_id)

    # Owner invites invitee_accept
    res_inv1 = await client.post(
        f"/api/v1/workspaces/{ws_id}/invitations",
        json={"email": invitee_accept.email, "role": "agent"},
        headers=_auth_headers(owner),
    )
    assert res_inv1.status_code == 201
    membership_id = res_inv1.json()["id"]

    # Invitee attempting to access workspace before accepting receives 403
    res_blocked = await client.get(
        f"/api/v1/workspaces/{ws_id}",
        headers=_auth_headers(invitee_accept),
    )
    assert res_blocked.status_code == 403
    assert (
        _extract_error_detail(res_blocked)
        == "Invitation must be accepted before accessing workspace"
    )

    # Foreign user attempting to accept or reject returns 404 (Anti-IDOR)
    res_foreign_acc = await client.post(
        f"/api/v1/invitations/{membership_id}/accept",
        headers=_auth_headers(foreign_user),
    )
    assert res_foreign_acc.status_code == 404
    assert _extract_error_detail(res_foreign_acc) == "Invitation not found"

    res_foreign_rej = await client.post(
        f"/api/v1/invitations/{membership_id}/reject",
        headers=_auth_headers(foreign_user),
    )
    assert res_foreign_rej.status_code == 404
    assert _extract_error_detail(res_foreign_rej) == "Invitation not found"

    # Invitee accepts invitation successfully (returns WorkspaceMemberResponse)
    res_acc = await client.post(
        f"/api/v1/invitations/{membership_id}/accept",
        headers=_auth_headers(invitee_accept),
    )
    assert res_acc.status_code == 200
    acc_data = res_acc.json()
    assert acc_data["status"] == "active"
    assert acc_data["user_id"] == str(invitee_accept.id)

    # Invitee can now access the workspace
    res_allowed = await client.get(
        f"/api/v1/workspaces/{ws_id}",
        headers=_auth_headers(invitee_accept),
    )
    assert res_allowed.status_code == 200

    # Test rejection flow
    res_inv2 = await client.post(
        f"/api/v1/workspaces/{ws_id}/invitations",
        json={"email": invitee_reject.email, "role": "viewer"},
        headers=_auth_headers(owner),
    )
    assert res_inv2.status_code == 201
    mem2_id = res_inv2.json()["id"]

    res_rej = await client.post(
        f"/api/v1/invitations/{mem2_id}/reject",
        headers=_auth_headers(invitee_reject),
    )
    assert res_rej.status_code == 200
    assert res_rej.json()["message"] == "Invitation rejected successfully"

    # Direct DB check: rejected membership is completely deleted
    async with integration_sessionmaker() as db:
        m2 = (
            await db.execute(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.id == uuid.UUID(mem2_id)
                )
            )
        ).scalar_one_or_none()
        assert m2 is None


@pytest.mark.asyncio
async def test_concurrent_duplicate_invitations(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """8. Concurrent duplicate invitations with separate database connections."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_race")
    )
    candidate = await _create_user(
        integration_sessionmaker, email=_unique_test_email("candidate_race")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Race Corp", "slug": "race-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = res_ws.json()["id"]
    _track_workspace_id(ws_id)

    payload = {"email": candidate.email, "role": "agent"}
    headers = _auth_headers(owner)

    # Issue 2 concurrent invitations for the exact same candidate
    tasks = [
        client.post(
            f"/api/v1/workspaces/{ws_id}/invitations", json=payload, headers=headers
        ),
        client.post(
            f"/api/v1/workspaces/{ws_id}/invitations", json=payload, headers=headers
        ),
    ]
    resp1, resp2 = await asyncio.gather(*tasks)

    status_codes = sorted([resp1.status_code, resp2.status_code])
    assert status_codes == [201, 409]

    conflict_resp = resp1 if resp1.status_code == 409 else resp2
    assert _extract_error_detail(conflict_resp) in [
        "User is already a member of this workspace",
        "User is already a member or has a pending invitation",
    ]

    # Exactly one membership record persisted in PostgreSQL
    async with integration_sessionmaker() as db:
        stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == uuid.UUID(ws_id),
            WorkspaceMembership.user_id == candidate.id,
        )
        memberships = (await db.execute(stmt)).scalars().all()
        assert len(memberships) == 1
        assert memberships[0].status == MembershipStatus.INVITED


@pytest.mark.asyncio
async def test_self_leave_for_admin_agent_and_viewer(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """9. Self-leave for Admin, Agent, and Viewer."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_leave")
    )
    admin = await _create_user(
        integration_sessionmaker, email=_unique_test_email("admin_leave")
    )
    agent = await _create_user(
        integration_sessionmaker, email=_unique_test_email("agent_leave")
    )
    viewer = await _create_user(
        integration_sessionmaker, email=_unique_test_email("viewer_leave")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Leave Corp", "slug": "leave-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = uuid.UUID(res_ws.json()["id"])
    _track_workspace_id(ws_id)

    async with integration_sessionmaker() as db:
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=admin.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=agent.id,
                    role=WorkspaceRole.AGENT,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=viewer.id,
                    role=WorkspaceRole.VIEWER,
                    status=MembershipStatus.ACTIVE,
                ),
            ]
        )
        await db.commit()

    # Viewer self-leaves
    res_v = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{viewer.id}", headers=_auth_headers(viewer)
    )
    assert res_v.status_code == 200
    assert res_v.json()["message"] == "Successfully left workspace"

    # Agent self-leaves
    res_a = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{agent.id}", headers=_auth_headers(agent)
    )
    assert res_a.status_code == 200
    assert res_a.json()["message"] == "Successfully left workspace"

    # Admin self-leaves
    res_ad = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{admin.id}", headers=_auth_headers(admin)
    )
    assert res_ad.status_code == 200
    assert res_ad.json()["message"] == "Successfully left workspace"

    # Verify only owner remains
    async with integration_sessionmaker() as db:
        remaining = (
            (
                await db.execute(
                    select(WorkspaceMembership).where(
                        WorkspaceMembership.workspace_id == ws_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(remaining) == 1
        assert remaining[0].user_id == owner.id


@pytest.mark.asyncio
async def test_owner_cannot_leave_without_transferring_ownership(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """10. Owner cannot leave without transferring ownership."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_stuck")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Stuck Corp", "slug": "stuck-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = res_ws.json()["id"]
    _track_workspace_id(ws_id)

    # Owner attempts self-leave
    res_leave = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{owner.id}",
        headers=_auth_headers(owner),
    )
    assert res_leave.status_code == 400
    assert (
        _extract_error_detail(res_leave)
        == "Workspace owner cannot leave without transferring ownership"
    )

    # Direct DB check: owner remains active
    async with integration_sessionmaker() as db:
        mem = (
            await db.execute(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == uuid.UUID(ws_id),
                    WorkspaceMembership.user_id == owner.id,
                )
            )
        ).scalar_one()
        assert mem.role == WorkspaceRole.OWNER
        assert mem.status == MembershipStatus.ACTIVE


@pytest.mark.asyncio
async def test_admin_cannot_remove_owner_or_another_admin(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """11. Admin cannot remove Owner or another Admin."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_prot")
    )
    admin1 = await _create_user(
        integration_sessionmaker, email=_unique_test_email("admin1_prot")
    )
    admin2 = await _create_user(
        integration_sessionmaker, email=_unique_test_email("admin2_prot")
    )
    agent = await _create_user(
        integration_sessionmaker, email=_unique_test_email("agent_prot")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Prot Corp", "slug": "prot-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = uuid.UUID(res_ws.json()["id"])
    _track_workspace_id(ws_id)

    async with integration_sessionmaker() as db:
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=admin1.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=admin2.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=agent.id,
                    role=WorkspaceRole.AGENT,
                    status=MembershipStatus.ACTIVE,
                ),
            ]
        )
        await db.commit()

    admin1_headers = _auth_headers(admin1)

    # 1. Admin cannot remove owner (403)
    res_rem_owner = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{owner.id}", headers=admin1_headers
    )
    assert res_rem_owner.status_code == 403
    assert (
        _extract_error_detail(res_rem_owner)
        == "Admins cannot remove administrators or the workspace owner"
    )

    # 2. Admin cannot remove other admin (403)
    res_rem_admin = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{admin2.id}", headers=admin1_headers
    )
    assert res_rem_admin.status_code == 403
    assert (
        _extract_error_detail(res_rem_admin)
        == "Admins cannot remove administrators or the workspace owner"
    )

    # 3. Admin CAN remove agent (200)
    res_rem_agent = await client.delete(
        f"/api/v1/workspaces/{ws_id}/members/{agent.id}", headers=admin1_headers
    )
    assert res_rem_agent.status_code == 200
    assert (
        res_rem_agent.json()["message"] == "Member removed from workspace successfully"
    )

    # Direct DB check: agent deleted, owner and both admins intact
    async with integration_sessionmaker() as db:
        remaining = (
            (
                await db.execute(
                    select(WorkspaceMembership).where(
                        WorkspaceMembership.workspace_id == ws_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(remaining) == 3


@pytest.mark.asyncio
async def test_ownership_transfer_with_row_locking_and_actor_revalidation(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """12. Ownership transfer with row locking and actor revalidation."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("original_owner")
    )
    successor = await _create_user(
        integration_sessionmaker, email=_unique_test_email("successor")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Transfer Corp", "slug": "transfer-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = uuid.UUID(res_ws.json()["id"])
    _track_workspace_id(ws_id)

    async with integration_sessionmaker() as db:
        db.add(
            WorkspaceMembership(
                workspace_id=ws_id,
                user_id=successor.id,
                role=WorkspaceRole.ADMIN,
                status=MembershipStatus.ACTIVE,
            )
        )
        await db.commit()

    # Owner transfers ownership to successor
    res_transfer = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{successor.id}",
        json={"role": "owner"},
        headers=_auth_headers(owner),
    )
    assert res_transfer.status_code == 200
    data = res_transfer.json()
    assert data["user_id"] == str(successor.id)
    assert data["role"] == "owner"

    # Verify atomic swap in PostgreSQL: successor is OWNER, former owner is ADMIN
    async with integration_sessionmaker() as db:
        stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == ws_id
        )
        members = (await db.execute(stmt)).scalars().all()
        assert len(members) == 2

        by_user = {m.user_id: m for m in members}
        assert by_user[successor.id].role == WorkspaceRole.OWNER
        assert by_user[successor.id].status == MembershipStatus.ACTIVE
        assert by_user[owner.id].role == WorkspaceRole.ADMIN
        assert by_user[owner.id].status == MembershipStatus.ACTIVE

    # Verify former owner cannot transfer ownership again (now an admin)
    res_fail = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner.id}",
        json={"role": "owner"},
        headers=_auth_headers(owner),
    )
    assert res_fail.status_code == 403
    assert (
        _extract_error_detail(res_fail)
        == "Admins can only assign agent or viewer roles"
    )


@pytest.mark.asyncio
async def test_transfer_to_non_active_members_rejected(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """13. Transfer to invited or suspended members rejected."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("owner_nonact")
    )
    invited_user = await _create_user(
        integration_sessionmaker, email=_unique_test_email("invited_target")
    )
    suspended_user = await _create_user(
        integration_sessionmaker, email=_unique_test_email("suspended_target")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "NonActive Target Corp", "slug": "nonact-target-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = uuid.UUID(res_ws.json()["id"])
    _track_workspace_id(ws_id)

    async with integration_sessionmaker() as db:
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=invited_user.id,
                    role=WorkspaceRole.AGENT,
                    status=MembershipStatus.INVITED,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=suspended_user.id,
                    role=WorkspaceRole.AGENT,
                    status=MembershipStatus.SUSPENDED,
                ),
            ]
        )
        await db.commit()

    owner_headers = _auth_headers(owner)

    # 1. Transfer to invited member -> 400
    res_inv = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{invited_user.id}",
        json={"role": "owner"},
        headers=owner_headers,
    )
    assert res_inv.status_code == 400
    assert (
        _extract_error_detail(res_inv)
        == "Ownership can only be transferred to an active member"
    )

    # 2. Transfer to suspended member -> 400
    res_susp = await client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{suspended_user.id}",
        json={"role": "owner"},
        headers=owner_headers,
    )
    assert res_susp.status_code == 400
    assert (
        _extract_error_detail(res_susp)
        == "Ownership can only be transferred to an active member"
    )

    # Verify owner unchanged
    async with integration_sessionmaker() as db:
        owner_mem = (
            await db.execute(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == ws_id,
                    WorkspaceMembership.user_id == owner.id,
                )
            )
        ).scalar_one()
        assert owner_mem.role == WorkspaceRole.OWNER


@pytest.mark.asyncio
async def test_concurrent_ownership_transfer_serialized(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """14. Concurrent ownership-transfer attempts using separate database connections."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("race_owner")
    )
    candidate_a = await _create_user(
        integration_sessionmaker, email=_unique_test_email("race_cand_a")
    )
    candidate_b = await _create_user(
        integration_sessionmaker, email=_unique_test_email("race_cand_b")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Race Transfer Corp", "slug": "race-transfer-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = uuid.UUID(res_ws.json()["id"])
    _track_workspace_id(ws_id)

    async with integration_sessionmaker() as db:
        db.add_all(
            [
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=candidate_a.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=candidate_b.id,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE,
                ),
            ]
        )
        await db.commit()

    owner_headers = _auth_headers(owner)

    # Concurrently attempt ownership transfer to candidate A and candidate B
    tasks = [
        client.patch(
            f"/api/v1/workspaces/{ws_id}/members/{candidate_a.id}",
            json={"role": "owner"},
            headers=owner_headers,
        ),
        client.patch(
            f"/api/v1/workspaces/{ws_id}/members/{candidate_b.id}",
            json={"role": "owner"},
            headers=owner_headers,
        ),
    ]
    resp1, resp2 = await asyncio.gather(*tasks)

    status_codes = sorted([resp1.status_code, resp2.status_code])
    # Exactly one must succeed (200), the second must fail (403) due to revalidated caller role under row lock
    assert status_codes == [200, 403]

    err_resp = resp1 if resp1.status_code == 403 else resp2
    assert _extract_error_detail(err_resp) in [
        "Admins can only assign agent or viewer roles",
        "Caller is no longer the active workspace owner",
        "Only the workspace owner can transfer ownership",
    ]

    # Verify database integrity: exactly ONE active owner exists, workspace is not ownerless
    async with integration_sessionmaker() as db:
        stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == ws_id,
            WorkspaceMembership.role == WorkspaceRole.OWNER,
            WorkspaceMembership.status == MembershipStatus.ACTIVE,
        )
        owners = (await db.execute(stmt)).scalars().all()
        assert len(owners) == 1


@pytest.mark.asyncio
async def test_cross_tenant_isolation(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """15. Cross-tenant isolation."""
    owner1 = await _create_user(
        integration_sessionmaker, email=_unique_test_email("tenant1_owner")
    )
    owner2 = await _create_user(
        integration_sessionmaker, email=_unique_test_email("tenant2_owner")
    )
    agent2 = await _create_user(
        integration_sessionmaker, email=_unique_test_email("tenant2_agent")
    )

    # Create Workspace 1
    res_ws1 = await client.post(
        "/api/v1/workspaces",
        json={"name": "Tenant One", "slug": "tenant-one"},
        headers=_auth_headers(owner1),
    )
    ws1_id = res_ws1.json()["id"]
    _track_workspace_id(ws1_id)

    # Create Workspace 2
    res_ws2 = await client.post(
        "/api/v1/workspaces",
        json={"name": "Tenant Two", "slug": "tenant-two"},
        headers=_auth_headers(owner2),
    )
    ws2_id = uuid.UUID(res_ws2.json()["id"])
    _track_workspace_id(ws2_id)

    # Add agent to Workspace 2
    async with integration_sessionmaker() as db:
        db.add(
            WorkspaceMembership(
                workspace_id=ws2_id,
                user_id=agent2.id,
                role=WorkspaceRole.AGENT,
                status=MembershipStatus.ACTIVE,
            )
        )
        await db.commit()

    owner1_headers = _auth_headers(owner1)

    # 1. Owner 1 cannot read Workspace 2
    assert (
        await client.get(f"/api/v1/workspaces/{ws2_id}", headers=owner1_headers)
    ).status_code == 404

    # 2. Owner 1 cannot list members of Workspace 2
    assert (
        await client.get(f"/api/v1/workspaces/{ws2_id}/members", headers=owner1_headers)
    ).status_code == 404

    # 3. Owner 1 cannot update Workspace 2
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws2_id}",
            json={"name": "Hijacked"},
            headers=owner1_headers,
        )
    ).status_code == 404

    # 4. Owner 1 cannot manipulate Agent 2 via Workspace 1 endpoint (404)
    res_update_foreign_member = await client.patch(
        f"/api/v1/workspaces/{ws1_id}/members/{agent2.id}",
        json={"role": "admin"},
        headers=owner1_headers,
    )
    assert res_update_foreign_member.status_code == 404
    assert _extract_error_detail(res_update_foreign_member) == "Member not found"

    res_remove_foreign_member = await client.delete(
        f"/api/v1/workspaces/{ws1_id}/members/{agent2.id}",
        headers=owner1_headers,
    )
    assert res_remove_foreign_member.status_code == 404
    assert _extract_error_detail(res_remove_foreign_member) == "Member not found"


@pytest.mark.asyncio
async def test_soft_deletion_behaviour(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """16. Soft-deletion behaviour."""
    owner = await _create_user(
        integration_sessionmaker, email=_unique_test_email("soft_del_owner")
    )
    member = await _create_user(
        integration_sessionmaker, email=_unique_test_email("soft_del_member")
    )

    res_ws = await client.post(
        "/api/v1/workspaces",
        json={"name": "Soft Delete Corp", "slug": "soft-del-corp"},
        headers=_auth_headers(owner),
    )
    ws_id = uuid.UUID(res_ws.json()["id"])
    _track_workspace_id(ws_id)

    async with integration_sessionmaker() as db:
        db.add(
            WorkspaceMembership(
                workspace_id=ws_id,
                user_id=member.id,
                role=WorkspaceRole.AGENT,
                status=MembershipStatus.ACTIVE,
            )
        )
        await db.commit()

    owner_headers = _auth_headers(owner)
    member_headers = _auth_headers(member)

    # Owner performs soft-deletion
    res_del = await client.delete(f"/api/v1/workspaces/{ws_id}", headers=owner_headers)
    assert res_del.status_code == 200
    assert res_del.json()["message"] == "Workspace deleted successfully"

    # Direct DB check: deleted_at is recorded
    async with integration_sessionmaker() as db:
        ws = (
            await db.execute(select(Workspace).where(Workspace.id == ws_id))
        ).scalar_one()
        assert ws.deleted_at is not None
        assert ws.is_deleted is True

    # Subsequent access by owner returns 404 on all endpoints
    assert (
        await client.get(f"/api/v1/workspaces/{ws_id}", headers=owner_headers)
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws_id}",
            json={"name": "Revive"},
            headers=owner_headers,
        )
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/workspaces/{ws_id}/members", headers=owner_headers)
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/workspaces/{ws_id}/invitations",
            json={"email": "new@sf.io", "role": "agent"},
            headers=owner_headers,
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/workspaces/{ws_id}", headers=owner_headers)
    ).status_code == 404
    assert (
        await client.delete(
            f"/api/v1/workspaces/{ws_id}/members/{member.id}", headers=owner_headers
        )
    ).status_code == 404

    # Subsequent access by active member also returns 404
    assert (
        await client.get(f"/api/v1/workspaces/{ws_id}", headers=member_headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_database_connection_uses_supportflow_test(
    test_engine: AsyncEngine,
) -> None:
    """Verify safety guarantee: current_database() == 'supportflow_test'."""
    async with test_engine.begin() as conn:
        db_name = (await conn.execute(text("SELECT current_database();"))).scalar()
        assert db_name == "supportflow_test", (
            f"Safety violation: unexpected database '{db_name}'"
        )
