"""PostgreSQL Integration Tests for FastAPI Ticket & Message API Endpoints.

Tests end-to-end HTTP pipeline, JWT authentication, RBAC permission hierarchy,
multi-tenant workspace isolation, message thread public/internal visibility filtering,
and database persistence using the real FastAPI application, ASGITransport, and
the isolated PostgreSQL test database (supportflow_test).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.security import get_password_hash
from app.core.token import create_access_token
from app.db.session import get_db_session
from app.main import app
from app.models.customer import Customer, CustomerTier
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import Order, OrderFulfillmentStatus
from app.models.ticket import Ticket, TicketAttachment, TicketMessage
from app.models.user import User
from app.models.workspace import Workspace

_active_tracker: ContextVar[tuple[set[uuid.UUID], set[uuid.UUID]] | None] = ContextVar(
    "_active_tracker", default=None
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Test Fixtures & Helpers
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(autouse=True)
async def cleanup_ticket_test_records(
    test_engine: AsyncEngine,
) -> AsyncGenerator[None, None]:
    """Delete only records created by the current test in supportflow_test."""
    workspace_ids: set[uuid.UUID] = set()
    user_ids: set[uuid.UUID] = set()
    token = _active_tracker.set((workspace_ids, user_ids))
    try:
        yield
    finally:
        _active_tracker.reset(token)
        if workspace_ids or user_ids:
            async with test_engine.begin() as conn:
                db_name = await conn.scalar(text("SELECT current_database()"))
                if db_name != "supportflow_test":
                    raise RuntimeError(
                        f"CRITICAL SAFETY VIOLATION: Refusing cleanup on '{db_name}' "
                        "instead of 'supportflow_test'."
                    )
                if workspace_ids:
                    ws_list = list(workspace_ids)
                    await conn.execute(
                        delete(TicketAttachment).where(
                            TicketAttachment.workspace_id.in_(ws_list)
                        )
                    )
                    await conn.execute(
                        delete(TicketMessage).where(
                            TicketMessage.workspace_id.in_(ws_list)
                        )
                    )
                    await conn.execute(
                        delete(Ticket).where(Ticket.workspace_id.in_(ws_list))
                    )
                    await conn.execute(
                        delete(Order).where(Order.workspace_id.in_(ws_list))
                    )
                    await conn.execute(
                        delete(Customer).where(Customer.workspace_id.in_(ws_list))
                    )
                    await conn.execute(
                        delete(WorkspaceMembership).where(
                            WorkspaceMembership.workspace_id.in_(ws_list)
                        )
                    )
                    await conn.execute(
                        delete(Workspace).where(Workspace.id.in_(ws_list))
                    )
                if user_ids:
                    await conn.execute(delete(User).where(User.id.in_(list(user_ids))))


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
    """Provide an AsyncClient making HTTP requests against the real FastAPI app."""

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


async def _create_user(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    email_prefix: str = "user",
    full_name: str = "Test User",
) -> User:
    """Persist an active verified user in supportflow_test."""
    async with sessionmaker_obj() as db:
        user = User(
            email=f"{email_prefix}_{uuid.uuid4().hex[:8]}@supportflow.io",
            full_name=full_name,
            hashed_password=get_password_hash("SecretP@ss123!"),
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.commit()
        tracker = _active_tracker.get()
        if tracker is not None:
            tracker[1].add(user.id)
        await db.refresh(user)
        return user


async def _create_workspace(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    name: str = "Acme E-Commerce Support",
) -> Workspace:
    """Persist a workspace in supportflow_test."""
    async with sessionmaker_obj() as db:
        ws = Workspace(
            name=name,
            slug=f"ws-{uuid.uuid4().hex[:10]}",
        )
        db.add(ws)
        await db.commit()
        tracker = _active_tracker.get()
        if tracker is not None:
            tracker[0].add(ws.id)
        await db.refresh(ws)
        return ws


async def _create_membership(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: WorkspaceRole,
    status: MembershipStatus = MembershipStatus.ACTIVE,
) -> WorkspaceMembership:
    """Persist a workspace membership in supportflow_test."""
    async with sessionmaker_obj() as db:
        m = WorkspaceMembership(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            status=status,
            joined_at=datetime.now(UTC),
        )
        db.add(m)
        await db.commit()
        await db.refresh(m)
        return m


async def _create_customer(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    name: str = "Jane Customer",
) -> Customer:
    """Persist a customer in supportflow_test."""
    async with sessionmaker_obj() as db:
        cust = Customer(
            workspace_id=workspace_id,
            full_name=name,
            email=f"cust_{uuid.uuid4().hex[:8]}@customer.com",
            tier=CustomerTier.VIP,
        )
        db.add(cust)
        await db.commit()
        await db.refresh(cust)
        return cust


async def _create_order(
    sessionmaker_obj: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> Order:
    """Persist an order in supportflow_test."""
    async with sessionmaker_obj() as db:
        order = Order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            order_number=f"ORD-{uuid.uuid4().hex[:8].upper()}",
            order_date=datetime.now(UTC) - timedelta(days=2),
            status=OrderFulfillmentStatus.SHIPPED,
        )
        db.add(order)
        await db.commit()
        await db.refresh(order)
        return order


def _auth_headers(user: User) -> dict[str, str]:
    """Construct Bearer authorization headers for a given user."""
    token = create_access_token(user_id=user.id, settings_obj=settings)
    return {"Authorization": f"Bearer {token}"}


def _extract_error(resp) -> str:
    """Extract error message from response."""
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
# End-to-End API Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ticket_creation_and_sequencing_api(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """POST /tickets creates tickets with sequenced display IDs and persists in PostgreSQL."""
    ws = await _create_workspace(integration_sessionmaker)
    agent = await _create_user(
        integration_sessionmaker, email_prefix="agent", full_name="Support Agent"
    )
    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws.id,
        user_id=agent.id,
        role=WorkspaceRole.AGENT,
    )
    cust = await _create_customer(integration_sessionmaker, workspace_id=ws.id)
    order = await _create_order(
        integration_sessionmaker, workspace_id=ws.id, customer_id=cust.id
    )

    headers = _auth_headers(agent)
    sla = (datetime.now(UTC) + timedelta(hours=4)).isoformat()

    # 1. Create first ticket
    payload1 = {
        "customer_id": str(cust.id),
        "order_id": str(order.id),
        "subject": "Damaged parcel upon arrival",
        "priority": "high",
        "category": "damaged_item",
        "channel": "email",
        "sla_deadline": sla,
    }
    resp1 = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets",
        json=payload1,
        headers=headers,
    )
    assert resp1.status_code == 201
    data1 = resp1.json()
    assert data1["display_id"] == "TKT-1001"
    assert data1["status"] == "open"
    assert data1["subject"] == "Damaged parcel upon arrival"
    assert data1["customer_id"] == str(cust.id)
    assert data1["order_id"] == str(order.id)
    assert data1["sla_remaining_minutes"] > 0

    # 2. Create second ticket
    payload2 = {
        "customer_id": str(cust.id),
        "subject": "Inquiry about extended warranty",
        "category": "product_inquiry",
        "sla_deadline": sla,
    }
    resp2 = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets",
        json=payload2,
        headers=headers,
    )
    assert resp2.status_code == 201
    data2 = resp2.json()
    assert data2["display_id"] == "TKT-1002"
    assert data2["order_id"] is None


@pytest.mark.asyncio
async def test_ticket_listing_and_detail_api(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """GET /tickets and GET /tickets/{id} return expected schema structures."""
    ws = await _create_workspace(integration_sessionmaker)
    agent = await _create_user(integration_sessionmaker, email_prefix="agent_list")
    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws.id,
        user_id=agent.id,
        role=WorkspaceRole.AGENT,
    )
    cust = await _create_customer(integration_sessionmaker, workspace_id=ws.id)

    headers = _auth_headers(agent)
    sla = (datetime.now(UTC) + timedelta(hours=8)).isoformat()

    # Create ticket
    create_resp = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets",
        json={
            "customer_id": str(cust.id),
            "subject": "Refund Request for Returned Goods",
            "category": "return_refund",
            "sla_deadline": sla,
        },
        headers=headers,
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]

    # List tickets
    list_resp = await client.get(
        f"/api/v1/workspaces/{ws.id}/tickets?category=return_refund&limit=10&offset=0",
        headers=headers,
    )
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] == 1
    assert len(list_data["items"]) == 1
    assert list_data["items"][0]["id"] == ticket_id

    # Retrieve ticket detail
    detail_resp = await client.get(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}",
        headers=headers,
    )
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()
    assert detail_data["id"] == ticket_id
    assert "messages" in detail_data
    assert isinstance(detail_data["messages"], list)


@pytest.mark.asyncio
async def test_ticket_update_api(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """PATCH /tickets/{id} applies partial updates and verifies role assignments."""
    ws = await _create_workspace(integration_sessionmaker)
    agent = await _create_user(
        integration_sessionmaker, email_prefix="agent_upd", full_name="Assigned Agent"
    )
    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws.id,
        user_id=agent.id,
        role=WorkspaceRole.AGENT,
    )
    cust = await _create_customer(integration_sessionmaker, workspace_id=ws.id)

    headers = _auth_headers(agent)
    sla = (datetime.now(UTC) + timedelta(hours=4)).isoformat()

    # Create ticket
    create_resp = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets",
        json={
            "customer_id": str(cust.id),
            "subject": "Initial Subject",
            "category": "billing_issue",
            "sla_deadline": sla,
        },
        headers=headers,
    )
    ticket_id = create_resp.json()["id"]

    # Update ticket status, priority, and assign agent
    update_payload = {
        "status": "pending",
        "priority": "urgent",
        "assigned_agent_id": str(agent.id),
    }
    patch_resp = await client.patch(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}",
        json=update_payload,
        headers=headers,
    )
    assert patch_resp.status_code == 200
    patch_data = patch_resp.json()
    assert patch_data["status"] == "pending"
    assert patch_data["priority"] == "urgent"
    assert patch_data["assigned_agent_id"] == str(agent.id)

    # Unassign agent
    unassign_resp = await client.patch(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}",
        json={"assigned_agent_id": None},
        headers=headers,
    )
    assert unassign_resp.status_code == 200
    assert unassign_resp.json()["assigned_agent_id"] is None


@pytest.mark.asyncio
async def test_message_visibility_isolation_between_roles(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Internal notes are visible to agents but hidden from viewers."""
    ws = await _create_workspace(integration_sessionmaker)
    agent = await _create_user(
        integration_sessionmaker, email_prefix="agent_msg", full_name="Agent Mulder"
    )
    viewer = await _create_user(
        integration_sessionmaker, email_prefix="viewer_msg", full_name="Viewer Scully"
    )
    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws.id,
        user_id=agent.id,
        role=WorkspaceRole.AGENT,
    )
    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws.id,
        user_id=viewer.id,
        role=WorkspaceRole.VIEWER,
    )
    cust = await _create_customer(integration_sessionmaker, workspace_id=ws.id)

    agent_headers = _auth_headers(agent)
    viewer_headers = _auth_headers(viewer)
    sla = (datetime.now(UTC) + timedelta(hours=4)).isoformat()

    # 1. Agent creates ticket
    create_resp = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets",
        json={
            "customer_id": str(cust.id),
            "subject": "Item Verification",
            "category": "product_inquiry",
            "sla_deadline": sla,
        },
        headers=agent_headers,
    )
    ticket_id = create_resp.json()["id"]

    # 2. Agent creates public message
    msg_pub_resp = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}/messages",
        json={
            "content": "Hello customer, checking with warehouse.",
            "visibility": "public",
        },
        headers=agent_headers,
    )
    assert msg_pub_resp.status_code == 201
    assert msg_pub_resp.json()["author_name"] == "Agent Mulder"
    assert msg_pub_resp.json()["visibility"] == "public"

    # 3. Agent creates internal message
    msg_int_resp = await client.post(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}/messages",
        json={
            "content": "Internal: SKU #402 is out of stock until Friday.",
            "visibility": "internal",
        },
        headers=agent_headers,
    )
    assert msg_int_resp.status_code == 201
    assert msg_int_resp.json()["visibility"] == "internal"

    # 4. Viewer lists messages: MUST ONLY see public message
    viewer_list = await client.get(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}/messages",
        headers=viewer_headers,
    )
    assert viewer_list.status_code == 200
    viewer_data = viewer_list.json()
    assert viewer_data["total"] == 1
    assert len(viewer_data["items"]) == 1
    assert viewer_data["items"][0]["visibility"] == "public"
    assert (
        viewer_data["items"][0]["content"] == "Hello customer, checking with warehouse."
    )

    # 5. Agent lists messages: sees BOTH public and internal
    agent_list = await client.get(
        f"/api/v1/workspaces/{ws.id}/tickets/{ticket_id}/messages",
        headers=agent_headers,
    )
    assert agent_list.status_code == 200
    agent_data = agent_list.json()
    assert agent_data["total"] == 2
    assert len(agent_data["items"]) == 2


@pytest.mark.asyncio
async def test_rbac_and_cross_workspace_isolation(
    client: AsyncClient,
    integration_sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    """Viewer cannot create/update tickets and cross-workspace access returns 404."""
    ws1 = await _create_workspace(integration_sessionmaker, name="Workspace Alpha")
    ws2 = await _create_workspace(integration_sessionmaker, name="Workspace Beta")

    user_ws1 = await _create_user(integration_sessionmaker, email_prefix="user_ws1")
    viewer_ws1 = await _create_user(integration_sessionmaker, email_prefix="viewer_ws1")

    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws1.id,
        user_id=user_ws1.id,
        role=WorkspaceRole.AGENT,
    )
    await _create_membership(
        integration_sessionmaker,
        workspace_id=ws1.id,
        user_id=viewer_ws1.id,
        role=WorkspaceRole.VIEWER,
    )

    cust_ws1 = await _create_customer(integration_sessionmaker, workspace_id=ws1.id)
    sla = (datetime.now(UTC) + timedelta(hours=4)).isoformat()

    # Viewer cannot create tickets (403)
    viewer_create = await client.post(
        f"/api/v1/workspaces/{ws1.id}/tickets",
        json={
            "customer_id": str(cust_ws1.id),
            "subject": "Unauthorized Viewer Ticket",
            "category": "damaged_item",
            "sla_deadline": sla,
        },
        headers=_auth_headers(viewer_ws1),
    )
    assert viewer_create.status_code == 403

    # User in WS1 accessing WS2 receives 404 (anti-IDOR)
    cross_access = await client.get(
        f"/api/v1/workspaces/{ws2.id}/tickets",
        headers=_auth_headers(user_ws1),
    )
    assert cross_access.status_code == 404
    assert _extract_error(cross_access) == "Workspace not found"
