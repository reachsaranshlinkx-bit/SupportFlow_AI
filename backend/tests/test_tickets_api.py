"""Offline Unit Tests for FastAPI Ticket & Message API Endpoints.

Validates authentication, RBAC permission hierarchy, request validation, error translation,
and response serialization for all six ticket management endpoints completely offline.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceContext, get_current_workspace_context
from app.db.session import get_db_session
from app.main import app
from app.models.customer import Customer
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import Order, OrderItem
from app.models.ticket import (
    CommunicationChannel,
    MessageAuthorType,
    MessageVisibility,
    Ticket,
    TicketCategory,
    TicketMessage,
    TicketPriority,
    TicketStatus,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.ticket import TicketResponse
from app.services.ticket import (
    CustomerNotFoundError,
    InvalidAssignmentError,
    InvalidVisibilityError,
    OrderNotFoundError,
    TicketNotFoundError,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def workspace_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def live_workspace(workspace_id: uuid.UUID) -> Workspace:
    ws = Workspace(name="Acme Corp Support", slug="acme-corp")
    ws.id = workspace_id
    ws.deleted_at = None
    return ws


@pytest.fixture
def agent_user() -> User:
    user = User(
        email="agent@supportflow.io",
        full_name="Agent Smith",
        is_active=True,
        is_verified=True,
    )
    user.id = uuid.uuid4()
    user.deleted_at = None
    return user


@pytest.fixture
def viewer_user() -> User:
    user = User(
        email="viewer@supportflow.io",
        full_name="Viewer Victor",
        is_active=True,
        is_verified=True,
    )
    user.id = uuid.uuid4()
    user.deleted_at = None
    return user


@pytest.fixture
def agent_context(live_workspace: Workspace, agent_user: User) -> WorkspaceContext:
    membership = WorkspaceMembership(
        workspace_id=live_workspace.id,
        user_id=agent_user.id,
        role=WorkspaceRole.AGENT,
        status=MembershipStatus.ACTIVE,
    )
    return WorkspaceContext(
        workspace=live_workspace,
        membership=membership,
        user=agent_user,
    )


@pytest.fixture
def viewer_context(live_workspace: Workspace, viewer_user: User) -> WorkspaceContext:
    membership = WorkspaceMembership(
        workspace_id=live_workspace.id,
        user_id=viewer_user.id,
        role=WorkspaceRole.VIEWER,
        status=MembershipStatus.ACTIVE,
    )
    return WorkspaceContext(
        workspace=live_workspace,
        membership=membership,
        user=viewer_user,
    )


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock(spec=AsyncSession)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    return db


@pytest.fixture
def sample_ticket(live_workspace: Workspace) -> Ticket:
    ticket = Ticket(
        workspace_id=live_workspace.id,
        customer_id=uuid.uuid4(),
        order_id=uuid.uuid4(),
        display_id="TKT-1001",
        subject="Broken Screen upon Arrival",
        status=TicketStatus.OPEN,
        priority=TicketPriority.HIGH,
        category=TicketCategory.DAMAGED_ITEM,
        channel=CommunicationChannel.EMAIL,
        sla_deadline=datetime.now(UTC) + timedelta(hours=4),
    )
    ticket.id = uuid.uuid4()
    ticket.created_at = datetime.now(UTC)
    ticket.updated_at = datetime.now(UTC)
    ticket.deleted_at = None
    ticket.messages = []
    return ticket


@pytest.fixture
def sample_message(sample_ticket: Ticket, agent_user: User) -> TicketMessage:
    msg = TicketMessage(
        workspace_id=sample_ticket.workspace_id,
        ticket_id=sample_ticket.id,
        author_type=MessageAuthorType.AGENT,
        visibility=MessageVisibility.PUBLIC,
        author_name=agent_user.full_name,
        author_avatar=None,
        author_user_id=agent_user.id,
        content="Investigating the report right now.",
    )
    msg.id = uuid.uuid4()
    msg.created_at = datetime.now(UTC)
    return msg


def _extract_error_detail(resp) -> str:
    """Extract human-readable error detail from standard or custom error responses."""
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
# 1. Authentication & RBAC Guard Tests
# ---------------------------------------------------------------------------


class TestTicketEndpointSecurity:
    """Verifies that endpoints require authentication and proper RBAC roles."""

    def test_unauthenticated_requests_return_401(self, workspace_id: uuid.UUID) -> None:
        """All six routes require authentication and return 401 when unauthenticated."""
        client = TestClient(app)
        ticket_id = uuid.uuid4()

        endpoints = [
            ("GET", f"/api/v1/workspaces/{workspace_id}/tickets"),
            ("GET", f"/api/v1/workspaces/{workspace_id}/tickets/{ticket_id}"),
            ("POST", f"/api/v1/workspaces/{workspace_id}/tickets"),
            ("PATCH", f"/api/v1/workspaces/{workspace_id}/tickets/{ticket_id}"),
            ("GET", f"/api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages"),
            ("POST", f"/api/v1/workspaces/{workspace_id}/tickets/{ticket_id}/messages"),
        ]

        for method, url in endpoints:
            if method == "GET":
                res = client.get(url)
            elif method == "POST":
                res = client.post(url, json={})
            else:
                res = client.patch(url, json={})
            assert res.status_code == status.HTTP_401_UNAUTHORIZED, (
                f"{method} {url} returned {res.status_code}"
            )

    def test_viewer_permission_matrix(
        self,
        viewer_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """Viewer has TICKET_READ (GET allowed) but lacks TICKET_CREATE and TICKET_UPDATE (403)."""
        app.dependency_overrides[get_current_workspace_context] = lambda: viewer_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = viewer_context.workspace.id
        ticket_id = sample_ticket.id

        try:
            with patch(
                "app.api.tickets.list_tickets", new_callable=AsyncMock
            ) as mock_list:
                mock_list.return_value = ([sample_ticket], 1)
                res = client.get(f"/api/v1/workspaces/{ws_id}/tickets")
                assert res.status_code == status.HTTP_200_OK

            with patch(
                "app.api.tickets.get_ticket", new_callable=AsyncMock
            ) as mock_get:
                mock_get.return_value = sample_ticket
                res = client.get(f"/api/v1/workspaces/{ws_id}/tickets/{ticket_id}")
                assert res.status_code == status.HTTP_200_OK
                # Viewer must have can_read_internal=False
                assert mock_get.call_args.kwargs["can_read_internal"] is False

            with patch(
                "app.api.tickets.list_messages", new_callable=AsyncMock
            ) as mock_msgs:
                mock_msgs.return_value = ([], 0)
                res = client.get(
                    f"/api/v1/workspaces/{ws_id}/tickets/{ticket_id}/messages"
                )
                assert res.status_code == status.HTTP_200_OK
                assert mock_msgs.call_args.kwargs["can_read_internal"] is False

            # Mutating operations must be 403 Forbidden for Viewer
            res_create = client.post(
                f"/api/v1/workspaces/{ws_id}/tickets",
                json={
                    "customer_id": str(uuid.uuid4()),
                    "subject": "Unauthorized Creation",
                    "category": "damaged_item",
                    "sla_deadline": datetime.now(UTC).isoformat(),
                },
            )
            assert res_create.status_code == status.HTTP_403_FORBIDDEN

            res_patch = client.patch(
                f"/api/v1/workspaces/{ws_id}/tickets/{ticket_id}",
                json={"subject": "Unauthorized Update"},
            )
            assert res_patch.status_code == status.HTTP_403_FORBIDDEN

            res_msg = client.post(
                f"/api/v1/workspaces/{ws_id}/tickets/{ticket_id}/messages",
                json={"content": "Unauthorized note"},
            )
            assert res_msg.status_code == status.HTTP_403_FORBIDDEN
        finally:
            app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. Endpoint Functionality & Error Mapping Tests
# ---------------------------------------------------------------------------


class TestTicketEndpoints:
    """Verifies route handling, query validation, and domain exception mapping."""

    def test_list_tickets_success(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """GET /workspaces/{id}/tickets passes filters and returns TicketListResponse."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        try:
            with patch(
                "app.api.tickets.list_tickets", new_callable=AsyncMock
            ) as mock_list:
                mock_list.return_value = ([sample_ticket], 1)
                res = client.get(
                    f"/api/v1/workspaces/{ws_id}/tickets?status=open&priority=high&limit=25&offset=0"
                )
                assert res.status_code == status.HTTP_200_OK
                data = res.json()
                assert data["total"] == 1
                assert data["limit"] == 25
                assert data["offset"] == 0
                assert len(data["items"]) == 1
                assert data["items"][0]["display_id"] == "TKT-1001"
                assert "deleted_at" not in data["items"][0]
                assert "workspace_id" not in data["items"][0]
        finally:
            app.dependency_overrides.clear()

    def test_list_tickets_invalid_pagination(
        self, agent_context: WorkspaceContext, mock_db: AsyncMock
    ) -> None:
        """Invalid limit (0 or >100) or negative offset returns 422 Unprocessable Entity."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        try:
            res_zero = client.get(f"/api/v1/workspaces/{ws_id}/tickets?limit=0")
            assert res_zero.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

            res_high = client.get(f"/api/v1/workspaces/{ws_id}/tickets?limit=101")
            assert res_high.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

            res_neg = client.get(f"/api/v1/workspaces/{ws_id}/tickets?offset=-1")
            assert res_neg.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        finally:
            app.dependency_overrides.clear()

    def test_get_ticket_detail_success(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
        sample_message: TicketMessage,
    ) -> None:
        """GET /workspaces/{id}/tickets/{id} returns TicketDetailResponse with messages."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id
        sample_ticket.messages = [sample_message]

        try:
            with patch(
                "app.api.tickets.get_ticket", new_callable=AsyncMock
            ) as mock_get:
                mock_get.return_value = sample_ticket
                res = client.get(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}"
                )
                assert res.status_code == status.HTTP_200_OK
                data = res.json()
                assert data["id"] == str(sample_ticket.id)
                assert data["display_id"] == "TKT-1001"
                assert len(data["messages"]) == 1
                assert data["messages"][0]["content"] == sample_message.content
                assert mock_get.call_args.kwargs["can_read_internal"] is True
        finally:
            app.dependency_overrides.clear()

    def test_get_ticket_not_found(
        self, agent_context: WorkspaceContext, mock_db: AsyncMock
    ) -> None:
        """Ticket not found returns 404 without tenant leaks."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        try:
            with patch(
                "app.api.tickets.get_ticket", new_callable=AsyncMock
            ) as mock_get:
                mock_get.side_effect = TicketNotFoundError("Ticket missing")
                res = client.get(f"/api/v1/workspaces/{ws_id}/tickets/{uuid.uuid4()}")
                assert res.status_code == status.HTTP_404_NOT_FOUND
                assert _extract_error_detail(res) == "Ticket not found"
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_success(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """POST /workspaces/{id}/tickets creates, commits, and returns 201 TicketResponse."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "order_id": str(sample_ticket.order_id),
            "subject": "Missing Delivery Item",
            "priority": "high",
            "category": "delivery_delay",
            "channel": "email",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=6)).isoformat(),
        }

        try:
            with (
                patch(
                    "app.api.tickets.create_ticket", new_callable=AsyncMock
                ) as mock_create,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_create.return_value = sample_ticket
                mock_get.return_value = sample_ticket
                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_201_CREATED
                data = res.json()
                assert data["display_id"] == "TKT-1001"
                assert mock_db.commit.call_count == 1
                mock_get.assert_awaited_once_with(
                    mock_db,
                    workspace_id=ws_id,
                    ticket_id=sample_ticket.id,
                )
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_customer_not_found(
        self, agent_context: WorkspaceContext, mock_db: AsyncMock
    ) -> None:
        """Customer not found maps to 404."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "customer_id": str(uuid.uuid4()),
            "subject": "Test Ticket",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

        try:
            with patch(
                "app.api.tickets.create_ticket", new_callable=AsyncMock
            ) as mock_create:
                mock_create.side_effect = CustomerNotFoundError("Customer not found")
                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_404_NOT_FOUND
                assert _extract_error_detail(res) == "Customer not found in workspace"
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_order_not_found_or_mismatched(
        self, agent_context: WorkspaceContext, mock_db: AsyncMock
    ) -> None:
        """Order not matching customer maps to 400."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "customer_id": str(uuid.uuid4()),
            "order_id": str(uuid.uuid4()),
            "subject": "Test Ticket",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

        try:
            with patch(
                "app.api.tickets.create_ticket", new_callable=AsyncMock
            ) as mock_create:
                mock_create.side_effect = OrderNotFoundError("Order mismatched")
                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_400_BAD_REQUEST
                assert "Order not found" in _extract_error_detail(res)
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_update_ticket_success(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """PATCH /workspaces/{id}/tickets/{id} applies updates, commits, and returns TicketResponse."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {"status": "resolved", "priority": "urgent"}

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                sample_ticket.status = TicketStatus.RESOLVED
                sample_ticket.priority = TicketPriority.URGENT
                mock_update.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json=payload,
                )
                assert res.status_code == status.HTTP_200_OK
                data = res.json()
                assert data["status"] == "resolved"
                assert data["priority"] == "urgent"
                assert mock_db.commit.call_count == 1
                mock_get.assert_awaited_once_with(
                    mock_db,
                    workspace_id=ws_id,
                    ticket_id=sample_ticket.id,
                )
        finally:
            app.dependency_overrides.clear()

    def test_post_ticket_returns_customer_summary(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """POST ticket returns customer summary from reloaded ticket."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        customer = Customer(
            workspace_id=ws_id,
            full_name="Sarah Connor",
            email="sarah.connor@example.com",
            phone="+15550192834",
            tier="vip",
        )
        customer.id = sample_ticket.customer_id
        sample_ticket.customer = customer
        sample_ticket.order = None
        sample_ticket.assigned_agent = None

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "subject": "Inquiry about delivery schedule",
            "category": "delivery_delay",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=4)).isoformat(),
        }

        try:
            with (
                patch(
                    "app.api.tickets.create_ticket", new_callable=AsyncMock
                ) as mock_create,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_create.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_201_CREATED
                data = res.json()
                assert data["customer"] is not None
                assert data["customer"]["id"] == str(customer.id)
                assert data["customer"]["full_name"] == "Sarah Connor"
                assert data["customer"]["email"] == "sarah.connor@example.com"
                assert data["customer"]["phone"] == "+15550192834"
                assert data["customer"]["tier"] == "vip"
                assert data["order"] is None
                assert data["assigned_agent"] is None
        finally:
            app.dependency_overrides.clear()

    def test_post_ticket_returns_order_summary_and_items(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """POST ticket returns order summary and nested items when order is associated."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        customer = Customer(
            workspace_id=ws_id,
            full_name="David Kim",
            email="david.kim@example.com",
        )
        customer.id = sample_ticket.customer_id

        order = Order(
            workspace_id=ws_id,
            customer_id=customer.id,
            order_number="ORD-2026-7788",
            order_date=datetime.now(UTC),
            status="shipped",
            total_minor=8999,
            currency="USD",
            tracking_number="TRK-990011",
            carrier="fedex",
        )
        order.id = sample_ticket.order_id
        item = OrderItem(
            order_id=order.id,
            sku="SKU-CHAIR-ERG",
            title="Ergonomic Desk Chair",
            quantity=1,
            unit_price_minor=8999,
            return_eligible=True,
        )
        item.id = uuid.uuid4()
        order.items = [item]

        sample_ticket.customer = customer
        sample_ticket.order = order

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "order_id": str(sample_ticket.order_id),
            "subject": "Armrest broken on arrival",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=3)).isoformat(),
        }

        try:
            with (
                patch(
                    "app.api.tickets.create_ticket", new_callable=AsyncMock
                ) as mock_create,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_create.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_201_CREATED
                data = res.json()
                assert data["order"] is not None
                assert data["order"]["order_number"] == "ORD-2026-7788"
                assert data["order"]["status"] == "shipped"
                assert data["order"]["tracking_number"] == "TRK-990011"
                assert data["order"]["carrier"] == "fedex"
                assert len(data["order"]["items"]) == 1
                assert data["order"]["items"][0]["sku"] == "SKU-CHAIR-ERG"
                assert data["order"]["items"][0]["quantity"] == 1
                assert data["order"]["items"][0]["unit_price_minor"] == 8999
        finally:
            app.dependency_overrides.clear()

    def test_patch_ticket_returns_updated_customer_order_data(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """PATCH ticket returns updated customer and order data."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        customer = Customer(
            workspace_id=ws_id,
            full_name="Elena Rostova",
            email="elena.r@example.com",
            phone="+15559876543",
        )
        customer.id = sample_ticket.customer_id
        order = Order(
            workspace_id=ws_id,
            customer_id=customer.id,
            order_number="ORD-2026-4433",
            order_date=datetime.now(UTC),
            status="delivered",
            total_minor=4500,
            currency="USD",
            tracking_number="TRK-4433",
            carrier="ups",
        )
        order.id = uuid.uuid4()
        order.items = []

        sample_ticket.customer = customer
        sample_ticket.order = order
        sample_ticket.order_id = order.id

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_update.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"order_id": str(order.id)},
                )
                assert res.status_code == status.HTTP_200_OK
                data = res.json()
                assert data["customer"]["full_name"] == "Elena Rostova"
                assert data["order"]["order_number"] == "ORD-2026-4433"
                assert data["order"]["carrier"] == "ups"
        finally:
            app.dependency_overrides.clear()

    def test_patch_ticket_assignment_returns_agent_summary(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
        agent_user: User,
    ) -> None:
        """PATCH ticket assignment returns assigned agent summary."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        sample_ticket.assigned_agent = agent_user
        sample_ticket.assigned_agent_id = agent_user.id

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_update.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"assigned_agent_id": str(agent_user.id)},
                )
                assert res.status_code == status.HTTP_200_OK
                data = res.json()
                assert data["assigned_agent"] is not None
                assert data["assigned_agent"]["id"] == str(agent_user.id)
                assert data["assigned_agent"]["full_name"] == agent_user.full_name
                assert data["assigned_agent"]["email"] == agent_user.email
        finally:
            app.dependency_overrides.clear()

    def test_patch_ticket_clear_associations_returns_none(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """Explicitly clearing order_id and assigned_agent_id returns None for both summaries."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        customer = Customer(
            workspace_id=ws_id,
            full_name="Bob Miller",
            email="bob@example.com",
        )
        customer.id = sample_ticket.customer_id
        sample_ticket.customer = customer
        sample_ticket.order = None
        sample_ticket.order_id = None
        sample_ticket.assigned_agent = None
        sample_ticket.assigned_agent_id = None

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_update.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"order_id": None, "assigned_agent_id": None},
                )
                assert res.status_code == status.HTTP_200_OK
                data = res.json()
                assert data["customer"] is not None
                assert data["customer"]["full_name"] == "Bob Miller"
                assert data["order"] is None
                assert data["assigned_agent"] is None
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_reloading_failure_rolls_back(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """If reloading the ticket fails after commit, transaction is rolled back and error returned."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "subject": "Test Ticket",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

        try:
            with (
                patch(
                    "app.api.tickets.create_ticket", new_callable=AsyncMock
                ) as mock_create,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_create.return_value = sample_ticket
                mock_get.side_effect = TicketNotFoundError("Ticket missing on reload")

                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_404_NOT_FOUND
                assert mock_db.commit.call_count == 0
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_update_ticket_reloading_failure_rolls_back(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """If reloading the ticket fails before commit, transaction is rolled back without committing."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_update.return_value = sample_ticket
                mock_get.side_effect = TicketNotFoundError("Ticket missing on reload")

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"status": "resolved"},
                )
                assert res.status_code == status.HTTP_404_NOT_FOUND
                assert mock_db.commit.call_count == 0
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_order_reload_serialize_before_commit(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """Verify POST ticket executes create -> reload -> serialize -> commit strictly in order."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        call_order: list[str] = []

        async def _mock_create(*args: Any, **kwargs: Any) -> Ticket:
            call_order.append("create")
            return sample_ticket

        async def _mock_get(*args: Any, **kwargs: Any) -> Ticket:
            call_order.append("reload")
            return sample_ticket

        async def _mock_commit(*args: Any, **kwargs: Any) -> None:
            call_order.append("commit")

        orig_validate = TicketResponse.model_validate

        def _mock_validate(*args: Any, **kwargs: Any) -> TicketResponse:
            call_order.append("serialize")
            return orig_validate(*args, **kwargs)

        mock_db.commit.side_effect = _mock_commit

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "subject": "Execution Order Test",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        }

        try:
            with (
                patch("app.api.tickets.create_ticket", side_effect=_mock_create),
                patch("app.api.tickets.get_ticket", side_effect=_mock_get),
                patch.object(
                    TicketResponse, "model_validate", side_effect=_mock_validate
                ),
            ):
                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_201_CREATED
                assert call_order == ["create", "reload", "serialize", "commit"]
        finally:
            app.dependency_overrides.clear()

    def test_update_ticket_order_reload_serialize_before_commit(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """Verify PATCH ticket executes update -> reload -> serialize -> commit strictly in order."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        call_order: list[str] = []

        async def _mock_update(*args: Any, **kwargs: Any) -> Ticket:
            call_order.append("update")
            return sample_ticket

        async def _mock_get(*args: Any, **kwargs: Any) -> Ticket:
            call_order.append("reload")
            return sample_ticket

        async def _mock_commit(*args: Any, **kwargs: Any) -> None:
            call_order.append("commit")

        orig_validate = TicketResponse.model_validate

        def _mock_validate(*args: Any, **kwargs: Any) -> TicketResponse:
            call_order.append("serialize")
            return orig_validate(*args, **kwargs)

        mock_db.commit.side_effect = _mock_commit

        try:
            with (
                patch("app.api.tickets.update_ticket", side_effect=_mock_update),
                patch("app.api.tickets.get_ticket", side_effect=_mock_get),
                patch.object(
                    TicketResponse, "model_validate", side_effect=_mock_validate
                ),
            ):
                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"status": "resolved"},
                )
                assert res.status_code == status.HTTP_200_OK
                assert call_order == ["update", "reload", "serialize", "commit"]
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_serialization_failure_rolls_back_before_commit(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """If response serialization fails, transaction is rolled back and commit is never called."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "subject": "Serialization Failure Test",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

        try:
            with (
                patch(
                    "app.api.tickets.create_ticket", new_callable=AsyncMock
                ) as mock_create,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
                patch.object(
                    TicketResponse,
                    "model_validate",
                    side_effect=ValueError("Corrupt serialization"),
                ),
            ):
                mock_create.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
                assert mock_db.commit.call_count == 0
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_update_ticket_serialization_failure_rolls_back_before_commit(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """If response serialization fails on PATCH, transaction rolls back and commit is never called."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
                patch.object(
                    TicketResponse,
                    "model_validate",
                    side_effect=ValueError("Corrupt serialization"),
                ),
            ):
                mock_update.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"status": "resolved"},
                )
                assert res.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
                assert mock_db.commit.call_count == 0
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_create_ticket_commit_failure_rolls_back(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """If db.commit() fails, transaction is rolled back and conflict/error returned."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        mock_db.commit.side_effect = IntegrityError(
            "Deferred unique violation", params=None, orig=Exception()
        )

        payload = {
            "customer_id": str(sample_ticket.customer_id),
            "subject": "Commit Failure Test",
            "category": "damaged_item",
            "sla_deadline": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }

        try:
            with (
                patch(
                    "app.api.tickets.create_ticket", new_callable=AsyncMock
                ) as mock_create,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_create.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.post(f"/api/v1/workspaces/{ws_id}/tickets", json=payload)
                assert res.status_code == status.HTTP_409_CONFLICT
                assert mock_db.commit.call_count == 1
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_update_ticket_commit_failure_rolls_back(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
    ) -> None:
        """If db.commit() fails on update, transaction is rolled back and conflict/error returned."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        mock_db.commit.side_effect = IntegrityError(
            "Commit constraint failed", params=None, orig=Exception()
        )

        try:
            with (
                patch(
                    "app.api.tickets.update_ticket", new_callable=AsyncMock
                ) as mock_update,
                patch("app.api.tickets.get_ticket", new_callable=AsyncMock) as mock_get,
            ):
                mock_update.return_value = sample_ticket
                mock_get.return_value = sample_ticket

                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}",
                    json={"status": "resolved"},
                )
                assert res.status_code == status.HTTP_409_CONFLICT
                assert mock_db.commit.call_count == 1
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_update_ticket_invalid_agent_assignment(
        self, agent_context: WorkspaceContext, mock_db: AsyncMock
    ) -> None:
        """Ineligible agent assignment maps to 400 Bad Request."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        try:
            with patch(
                "app.api.tickets.update_ticket", new_callable=AsyncMock
            ) as mock_update:
                mock_update.side_effect = InvalidAssignmentError("Ineligible agent")
                res = client.patch(
                    f"/api/v1/workspaces/{ws_id}/tickets/{uuid.uuid4()}",
                    json={"assigned_agent_id": str(uuid.uuid4())},
                )
                assert res.status_code == status.HTTP_400_BAD_REQUEST
                assert (
                    "Assigned agent must be an active workspace member"
                    in _extract_error_detail(res)
                )
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_create_message_success(
        self,
        agent_context: WorkspaceContext,
        mock_db: AsyncMock,
        sample_ticket: Ticket,
        sample_message: TicketMessage,
    ) -> None:
        """POST /workspaces/{id}/tickets/{id}/messages creates message and commits."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "content": "Follow-up note for customer",
            "visibility": "public",
        }

        try:
            with patch(
                "app.api.tickets.create_message", new_callable=AsyncMock
            ) as mock_msg:
                mock_msg.return_value = sample_message
                res = client.post(
                    f"/api/v1/workspaces/{ws_id}/tickets/{sample_ticket.id}/messages",
                    json=payload,
                )
                assert res.status_code == status.HTTP_201_CREATED
                data = res.json()
                assert data["content"] == sample_message.content
                assert data["author_name"] == agent_context.user.full_name
                assert mock_db.commit.call_count == 1
                assert mock_db.refresh.call_count == 1
        finally:
            app.dependency_overrides.clear()

    def test_create_message_unauthorized_visibility(
        self, agent_context: WorkspaceContext, mock_db: AsyncMock
    ) -> None:
        """Unauthorized message visibility maps to 403 Forbidden."""
        app.dependency_overrides[get_current_workspace_context] = lambda: agent_context
        app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(app)
        ws_id = agent_context.workspace.id

        payload = {
            "content": "Private internal note",
            "visibility": "internal",
        }

        try:
            with patch(
                "app.api.tickets.create_message", new_callable=AsyncMock
            ) as mock_msg:
                mock_msg.side_effect = InvalidVisibilityError("Forbidden visibility")
                res = client.post(
                    f"/api/v1/workspaces/{ws_id}/tickets/{uuid.uuid4()}/messages",
                    json=payload,
                )
                assert res.status_code == status.HTTP_403_FORBIDDEN
                assert "Insufficient permissions" in _extract_error_detail(res)
                assert mock_db.rollback.call_count == 1
        finally:
            app.dependency_overrides.clear()
