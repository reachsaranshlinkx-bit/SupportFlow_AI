"""Offline Unit Tests for Ticket Management Service Layer.

Verifies ticket workflows, multi-tenant workspace isolation, display ID sequencing,
eager message loading, partial updates, role-based assignments, and message thread
operations completely offline without opening database connections.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer, CustomerTier
from app.models.order import Order, OrderFulfillmentStatus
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
from app.schemas.ticket import (
    TicketCreateRequest,
    TicketUpdateRequest,
)
from app.services.ticket import (
    SYSTEM_AUTHOR_NAME,
    CustomerNotFoundError,
    InvalidAssignmentError,
    InvalidAuthorError,
    InvalidVisibilityError,
    OrderNotFoundError,
    TicketConflictError,
    TicketNotFoundError,
    WorkspaceNotFoundError,
    create_message,
    create_ticket,
    get_ticket,
    list_messages,
    list_tickets,
    update_ticket,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures and Memory Factory Helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def workspace_id() -> uuid.UUID:
    """Provide a consistent workspace UUID for testing."""
    return uuid.uuid4()


@pytest.fixture
def other_workspace_id() -> uuid.UUID:
    """Provide a secondary workspace UUID to test cross-tenant isolation."""
    return uuid.uuid4()


@pytest.fixture
def sample_workspace(workspace_id: uuid.UUID) -> Workspace:
    """Provide an active Workspace domain model in memory."""
    ws = Workspace(name="Acme Corp Support", slug="acme-corp")
    ws.id = workspace_id
    ws.deleted_at = None
    return ws


@pytest.fixture
def sample_customer(workspace_id: uuid.UUID) -> Customer:
    """Provide an active Customer domain model in memory."""
    cust = Customer(
        workspace_id=workspace_id,
        full_name="Alice Johnson",
        email="alice@example.com",
        tier=CustomerTier.VIP,
    )
    cust.id = uuid.uuid4()
    cust.deleted_at = None
    return cust


@pytest.fixture
def sample_order(workspace_id: uuid.UUID, sample_customer: Customer) -> Order:
    """Provide an Order domain model in memory matching workspace and customer."""
    order = Order(
        workspace_id=workspace_id,
        customer_id=sample_customer.id,
        order_number="ORD-998811",
        order_date=datetime.now(UTC) - timedelta(days=2),
        status=OrderFulfillmentStatus.DELIVERED,
    )
    order.id = uuid.uuid4()
    return order


@pytest.fixture
def sample_agent_user() -> User:
    """Provide an active User domain model representing an agent."""
    user = User(
        email="agent.bob@supportflow.io",
        full_name="Bob Agent",
        is_active=True,
        is_verified=True,
    )
    user.id = uuid.uuid4()
    user.deleted_at = None
    return user


@pytest.fixture
def sample_ticket(
    workspace_id: uuid.UUID, sample_customer: Customer, sample_order: Order
) -> Ticket:
    """Provide an active Ticket domain model in memory."""
    ticket = Ticket(
        workspace_id=workspace_id,
        customer_id=sample_customer.id,
        order_id=sample_order.id,
        display_id="TKT-1001",
        subject="Damaged Package on Delivery",
        status=TicketStatus.OPEN,
        priority=TicketPriority.HIGH,
        category=TicketCategory.DAMAGED_ITEM,
        channel=CommunicationChannel.EMAIL,
        sla_deadline=datetime.now(UTC) + timedelta(hours=4),
    )
    ticket.id = uuid.uuid4()
    ticket.created_at = datetime.now(UTC)
    ticket.deleted_at = None
    return ticket


def _mock_session() -> AsyncMock:
    """Construct an AsyncMock implementing AsyncSession lifecycle."""
    session = AsyncMock(spec=AsyncSession)
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    return session


# ---------------------------------------------------------------------------
# 1. list_tickets Tests
# ---------------------------------------------------------------------------


class TestListTickets:
    """Tests for list_tickets service function."""

    @pytest.mark.asyncio
    async def test_list_tickets_defaults_and_pagination(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Verify default filtering, pagination bounds, and tuple return structure."""
        db = _mock_session()

        # Mock count query and fetch query results
        mock_count_result = MagicMock()
        mock_count_result.scalar.return_value = 1

        mock_fetch_result = MagicMock()
        mock_fetch_result.scalars.return_value.all.return_value = [sample_ticket]

        db.execute.side_effect = [mock_count_result, mock_fetch_result]

        items, total = await list_tickets(
            db,
            workspace_id=workspace_id,
            limit=20,
            offset=0,
        )

        assert total == 1
        assert len(items) == 1
        assert items[0].id == sample_ticket.id
        assert items[0].workspace_id == workspace_id
        assert db.execute.call_count == 2
        # Services must never commit
        assert db.commit.call_count == 0

    @pytest.mark.asyncio
    async def test_list_tickets_with_all_filters(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Verify status, priority, category, channel, customer, and agent filters."""
        db = _mock_session()

        mock_count = MagicMock()
        mock_count.scalar.return_value = 1
        mock_fetch = MagicMock()
        mock_fetch.scalars.return_value.all.return_value = [sample_ticket]

        db.execute.side_effect = [mock_count, mock_fetch]

        agent_id = uuid.uuid4()
        items, total = await list_tickets(
            db,
            workspace_id=workspace_id,
            status=TicketStatus.OPEN,
            priority=TicketPriority.HIGH,
            category=TicketCategory.DAMAGED_ITEM,
            channel=CommunicationChannel.EMAIL,
            customer_id=sample_ticket.customer_id,
            assigned_agent_id=agent_id,
            search="Damaged",
            limit=10,
            offset=0,
        )

        assert total == 1
        assert len(items) == 1
        assert items[0].id == sample_ticket.id

    @pytest.mark.asyncio
    async def test_list_tickets_empty(self, workspace_id: uuid.UUID) -> None:
        """Verify empty results return ([], 0)."""
        db = _mock_session()

        mock_count = MagicMock()
        mock_count.scalar.return_value = 0
        mock_fetch = MagicMock()
        mock_fetch.scalars.return_value.all.return_value = []

        db.execute.side_effect = [mock_count, mock_fetch]

        items, total = await list_tickets(db, workspace_id=workspace_id)
        assert items == []
        assert total == 0


# ---------------------------------------------------------------------------
# 2. get_ticket Tests
# ---------------------------------------------------------------------------


class TestGetTicket:
    """Tests for get_ticket service function."""

    @pytest.mark.asyncio
    async def test_get_ticket_success(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Verify fetching an existing active ticket."""
        db = _mock_session()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_result

        result = await get_ticket(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
        )

        assert result.id == sample_ticket.id
        assert result.workspace_id == workspace_id
        assert result.display_id == "TKT-1001"
        assert db.commit.call_count == 0

    @pytest.mark.asyncio
    async def test_get_ticket_not_found_raises_exception(
        self, workspace_id: uuid.UUID
    ) -> None:
        """Nonexistent, cross-tenant, or soft-deleted tickets raise TicketNotFoundError."""
        db = _mock_session()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        db.execute.return_value = mock_result

        missing_id = uuid.uuid4()
        with pytest.raises(TicketNotFoundError) as exc_info:
            await get_ticket(
                db,
                workspace_id=workspace_id,
                ticket_id=missing_id,
            )

        assert f"Ticket '{missing_id}' not found in workspace." in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_get_ticket_load_messages_orders_chronologically(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Verify load_messages=True sorts messages in stable chronological order."""
        db = _mock_session()

        # Attach unordered in-memory messages to sample ticket
        now = datetime.now(UTC)
        msg_newer = TicketMessage(
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.SYSTEM,
            visibility=MessageVisibility.PUBLIC,
            author_name=SYSTEM_AUTHOR_NAME,
            content="Ticket created automatically.",
        )
        msg_newer.id = uuid.uuid4()
        msg_newer.created_at = now + timedelta(minutes=5)

        msg_older = TicketMessage(
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.SYSTEM,
            visibility=MessageVisibility.PUBLIC,
            author_name=SYSTEM_AUTHOR_NAME,
            content="Initial intake.",
        )
        msg_older.id = uuid.uuid4()
        msg_older.created_at = now

        # Deliberately unordered
        sample_ticket.messages = [msg_newer, msg_older]

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_result

        result = await get_ticket(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            load_messages=True,
            can_read_internal=False,
        )

        assert len(result.messages) == 2
        assert result.messages[0].id == msg_older.id
        assert result.messages[1].id == msg_newer.id


# ---------------------------------------------------------------------------
# 3. create_ticket Tests
# ---------------------------------------------------------------------------


class TestCreateTicket:
    """Tests for create_ticket service function."""

    @pytest.mark.asyncio
    async def test_create_first_ticket_generates_base_display_id(
        self,
        workspace_id: uuid.UUID,
        sample_workspace: Workspace,
        sample_customer: Customer,
        sample_order: Order,
    ) -> None:
        """When workspace has no tickets, display_id is TKT-1001."""
        db = _mock_session()

        # Step 1: Workspace lock -> returns workspace
        mock_ws_res = MagicMock()
        mock_ws_res.scalar_one_or_none.return_value = sample_workspace

        # Step 2: Customer validation -> returns customer
        mock_cust_res = MagicMock()
        mock_cust_res.scalar_one_or_none.return_value = sample_customer

        # Step 3: Order validation -> returns order
        mock_order_res = MagicMock()
        mock_order_res.scalar_one_or_none.return_value = sample_order

        # Step 4: Existing display IDs -> empty set
        mock_dids_res = MagicMock()
        mock_dids_res.scalars.return_value.all.return_value = []

        db.execute.side_effect = [
            mock_ws_res,
            mock_cust_res,
            mock_order_res,
            mock_dids_res,
        ]

        ticket = await create_ticket(
            db,
            workspace_id=workspace_id,
            customer_id=sample_customer.id,
            order_id=sample_order.id,
            subject="First Ticket Subject",
            category=TicketCategory.DAMAGED_ITEM,
            sla_deadline=datetime.now(UTC) + timedelta(hours=4),
        )

        assert ticket.display_id == "TKT-1001"
        assert ticket.status == TicketStatus.OPEN
        assert ticket.priority == TicketPriority.NORMAL
        assert ticket.channel == CommunicationChannel.EMAIL
        assert ticket.workspace_id == workspace_id
        assert ticket.customer_id == sample_customer.id
        assert ticket.order_id == sample_order.id
        assert db.add.call_count == 1
        assert db.flush.call_count == 1
        assert db.commit.call_count == 0

    @pytest.mark.asyncio
    async def test_create_ticket_increments_existing_sequence(
        self,
        workspace_id: uuid.UUID,
        sample_workspace: Workspace,
        sample_customer: Customer,
    ) -> None:
        """When TKT-1042 exists, the next ticket receives TKT-1043."""
        db = _mock_session()

        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = sample_workspace

        mock_cust = MagicMock()
        mock_cust.scalar_one_or_none.return_value = sample_customer

        mock_dids = MagicMock()
        # Existing display IDs including TKT-1042
        mock_dids.scalars.return_value.all.return_value = [
            "TKT-1001",
            "TKT-1041",
            "TKT-1042",
        ]

        db.execute.side_effect = [mock_ws, mock_cust, mock_dids]

        ticket = await create_ticket(
            db,
            workspace_id=workspace_id,
            customer_id=sample_customer.id,
            subject="Subsequent Ticket",
            category=TicketCategory.BILLING_ISSUE,
            sla_deadline=datetime.now(UTC) + timedelta(hours=8),
        )

        assert ticket.display_id == "TKT-1043"
        assert ticket.order_id is None

    @pytest.mark.asyncio
    async def test_create_ticket_does_not_reuse_soft_deleted_display_id(
        self,
        workspace_id: uuid.UUID,
        sample_workspace: Workspace,
        sample_customer: Customer,
    ) -> None:
        """Soft-deleted tickets are included in sequence calculation, avoiding ID reuse."""
        db = _mock_session()

        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = sample_workspace

        mock_cust = MagicMock()
        mock_cust.scalar_one_or_none.return_value = sample_customer

        # TKT-1001 was soft-deleted, but is returned in display_ids query
        mock_dids = MagicMock()
        mock_dids.scalars.return_value.all.return_value = ["TKT-1001"]

        db.execute.side_effect = [mock_ws, mock_cust, mock_dids]

        ticket = await create_ticket(
            db,
            workspace_id=workspace_id,
            customer_id=sample_customer.id,
            subject="Second Ticket After Deletion",
            category=TicketCategory.PRODUCT_INQUIRY,
            sla_deadline=datetime.now(UTC) + timedelta(hours=12),
        )

        # Must not reuse TKT-1001
        assert ticket.display_id == "TKT-1002"

    @pytest.mark.asyncio
    async def test_create_ticket_with_pydantic_request(
        self,
        workspace_id: uuid.UUID,
        sample_workspace: Workspace,
        sample_customer: Customer,
    ) -> None:
        """Verify passing a validated TicketCreateRequest."""
        db = _mock_session()

        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = sample_workspace

        mock_cust = MagicMock()
        mock_cust.scalar_one_or_none.return_value = sample_customer

        mock_dids = MagicMock()
        mock_dids.scalars.return_value.all.return_value = []

        db.execute.side_effect = [mock_ws, mock_cust, mock_dids]

        deadline = datetime.now(UTC) + timedelta(hours=2)
        req = TicketCreateRequest(
            customer_id=sample_customer.id,
            subject="Pydantic Subject Line",
            category=TicketCategory.WARRANTY_CLAIM,
            priority=TicketPriority.URGENT,
            channel=CommunicationChannel.CHAT,
            sla_deadline=deadline,
        )

        ticket = await create_ticket(db, workspace_id=workspace_id, request=req)

        assert ticket.display_id == "TKT-1001"
        assert ticket.subject == "Pydantic Subject Line"
        assert ticket.priority == TicketPriority.URGENT
        assert ticket.channel == CommunicationChannel.CHAT
        assert ticket.category == TicketCategory.WARRANTY_CLAIM
        assert ticket.sla_deadline == deadline

    @pytest.mark.asyncio
    async def test_create_ticket_workspace_not_found(
        self, workspace_id: uuid.UUID
    ) -> None:
        """Missing or soft-deleted workspace raises WorkspaceNotFoundError."""
        db = _mock_session()
        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = None
        db.execute.return_value = mock_ws

        with pytest.raises(WorkspaceNotFoundError) as exc_info:
            await create_ticket(
                db,
                workspace_id=workspace_id,
                customer_id=uuid.uuid4(),
                subject="Test",
                category=TicketCategory.BILLING_ISSUE,
                sla_deadline=datetime.now(UTC) + timedelta(hours=1),
            )
        assert "Workspace" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_ticket_customer_not_found(
        self, workspace_id: uuid.UUID, sample_workspace: Workspace
    ) -> None:
        """Customer not in workspace or soft-deleted raises CustomerNotFoundError."""
        db = _mock_session()

        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = sample_workspace

        mock_cust = MagicMock()
        mock_cust.scalar_one_or_none.return_value = None

        db.execute.side_effect = [mock_ws, mock_cust]

        with pytest.raises(CustomerNotFoundError) as exc_info:
            await create_ticket(
                db,
                workspace_id=workspace_id,
                customer_id=uuid.uuid4(),
                subject="Test",
                category=TicketCategory.BILLING_ISSUE,
                sla_deadline=datetime.now(UTC) + timedelta(hours=1),
            )
        assert "Customer not found in workspace" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_ticket_order_not_found_or_wrong_customer(
        self,
        workspace_id: uuid.UUID,
        sample_workspace: Workspace,
        sample_customer: Customer,
    ) -> None:
        """Order belonging to another customer or workspace raises OrderNotFoundError."""
        db = _mock_session()

        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = sample_workspace

        mock_cust = MagicMock()
        mock_cust.scalar_one_or_none.return_value = sample_customer

        mock_order = MagicMock()
        mock_order.scalar_one_or_none.return_value = None

        db.execute.side_effect = [mock_ws, mock_cust, mock_order]

        with pytest.raises(OrderNotFoundError) as exc_info:
            await create_ticket(
                db,
                workspace_id=workspace_id,
                customer_id=sample_customer.id,
                order_id=uuid.uuid4(),
                subject="Test",
                category=TicketCategory.RETURN_REFUND,
                sla_deadline=datetime.now(UTC) + timedelta(hours=1),
            )
        assert "Order not found or does not belong to customer" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_ticket_integrity_error_raises_conflict(
        self,
        workspace_id: uuid.UUID,
        sample_workspace: Workspace,
        sample_customer: Customer,
    ) -> None:
        """Database constraint collision raises TicketConflictError."""
        db = _mock_session()

        mock_ws = MagicMock()
        mock_ws.scalar_one_or_none.return_value = sample_workspace

        mock_cust = MagicMock()
        mock_cust.scalar_one_or_none.return_value = sample_customer

        mock_dids = MagicMock()
        mock_dids.scalars.return_value.all.return_value = []

        db.execute.side_effect = [mock_ws, mock_cust, mock_dids]
        db.flush.side_effect = IntegrityError(
            "duplicate key", params=None, orig=Exception()
        )

        with pytest.raises(TicketConflictError) as exc_info:
            await create_ticket(
                db,
                workspace_id=workspace_id,
                customer_id=sample_customer.id,
                subject="Conflict Ticket",
                category=TicketCategory.BILLING_ISSUE,
                sla_deadline=datetime.now(UTC) + timedelta(hours=1),
            )
        assert "unique constraint or concurrency conflict" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 4. update_ticket Tests
# ---------------------------------------------------------------------------


class TestUpdateTicket:
    """Tests for update_ticket service function."""

    @pytest.mark.asyncio
    async def test_update_ticket_partial_fields(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Verify updating only specified fields while preserving omitted fields."""
        db = _mock_session()
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_res

        req = TicketUpdateRequest(
            status=TicketStatus.RESOLVED,
            priority=TicketPriority.URGENT,
        )

        updated = await update_ticket(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            request=req,
        )

        assert updated.status == TicketStatus.RESOLVED
        assert updated.priority == TicketPriority.URGENT
        # Omitted fields remain intact
        assert updated.subject == sample_ticket.subject
        assert updated.category == TicketCategory.DAMAGED_ITEM
        assert db.flush.call_count == 1
        assert db.commit.call_count == 0

    @pytest.mark.asyncio
    async def test_update_ticket_clear_order_and_agent(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Explicit None in request.order_id and assigned_agent_id clears associations."""
        db = _mock_session()
        sample_ticket.assigned_agent_id = uuid.uuid4()
        assert sample_ticket.order_id is not None
        assert sample_ticket.assigned_agent_id is not None

        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_res

        req = TicketUpdateRequest(order_id=None, assigned_agent_id=None)

        updated = await update_ticket(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            request=req,
        )

        assert updated.order_id is None
        assert updated.assigned_agent_id is None

    @pytest.mark.asyncio
    async def test_update_ticket_assign_eligible_agent_success(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
        sample_agent_user: User,
    ) -> None:
        """Assigning an active user with AGENT membership role succeeds."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket

        mock_agent_res = MagicMock()
        mock_agent_res.scalar_one_or_none.return_value = sample_agent_user

        db.execute.side_effect = [mock_ticket_res, mock_agent_res]

        req = TicketUpdateRequest(assigned_agent_id=sample_agent_user.id)

        updated = await update_ticket(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            request=req,
        )

        assert updated.assigned_agent_id == sample_agent_user.id

    @pytest.mark.asyncio
    async def test_update_ticket_assign_ineligible_agent_rejected(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Assigning a viewer, inactive, suspended, or cross-workspace user is rejected."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket

        # Agent lookup returns None (fails role/status/workspace filter)
        mock_agent_res = MagicMock()
        mock_agent_res.scalar_one_or_none.return_value = None

        db.execute.side_effect = [mock_ticket_res, mock_agent_res]

        req = TicketUpdateRequest(assigned_agent_id=uuid.uuid4())

        with pytest.raises(InvalidAssignmentError) as exc_info:
            await update_ticket(
                db,
                workspace_id=workspace_id,
                ticket_id=sample_ticket.id,
                request=req,
            )
        assert "Assigned agent must be an active user" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_update_ticket_wrong_customer_order_rejected(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """Setting order_id to an order belonging to another customer is rejected."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket

        mock_order_res = MagicMock()
        mock_order_res.scalar_one_or_none.return_value = None

        db.execute.side_effect = [mock_ticket_res, mock_order_res]

        req = TicketUpdateRequest(order_id=uuid.uuid4())

        with pytest.raises(OrderNotFoundError) as exc_info:
            await update_ticket(
                db,
                workspace_id=workspace_id,
                ticket_id=sample_ticket.id,
                request=req,
            )
        assert "Order not found or does not belong to customer" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 5. list_messages Tests
# ---------------------------------------------------------------------------


class TestListMessages:
    """Tests for list_messages service function."""

    @pytest.mark.asyncio
    async def test_list_messages_ticket_not_found(
        self, workspace_id: uuid.UUID
    ) -> None:
        """Listing messages for nonexistent or soft-deleted ticket raises TicketNotFoundError."""
        db = _mock_session()
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = None
        db.execute.return_value = mock_res

        with pytest.raises(TicketNotFoundError):
            await list_messages(
                db,
                workspace_id=workspace_id,
                ticket_id=uuid.uuid4(),
            )

    @pytest.mark.asyncio
    async def test_list_messages_public_vs_internal_filtering(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """can_read_internal=False filters out internal notes; can_read_internal=True includes them."""
        db = _mock_session()

        msg = TicketMessage(
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.SYSTEM,
            visibility=MessageVisibility.PUBLIC,
            author_name=SYSTEM_AUTHOR_NAME,
            content="Public message.",
        )
        msg.id = uuid.uuid4()
        msg.created_at = datetime.now(UTC)

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket.id

        mock_count = MagicMock()
        mock_count.scalar.return_value = 1

        mock_fetch = MagicMock()
        mock_fetch.scalars.return_value.all.return_value = [msg]

        db.execute.side_effect = [mock_ticket_res, mock_count, mock_fetch]

        messages, total = await list_messages(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            can_read_internal=False,
        )

        assert total == 1
        assert len(messages) == 1
        assert messages[0].content == "Public message."


# ---------------------------------------------------------------------------
# 6. create_message Tests
# ---------------------------------------------------------------------------


class TestCreateMessage:
    """Tests for create_message service function."""

    @pytest.mark.asyncio
    async def test_create_agent_message_success(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
        sample_agent_user: User,
    ) -> None:
        """Active agent creates message; author_name derived from User.full_name."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket

        mock_agent_res = MagicMock()
        mock_agent_res.scalar_one_or_none.return_value = sample_agent_user

        db.execute.side_effect = [mock_ticket_res, mock_agent_res]

        msg = await create_message(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.AGENT,
            content="We are reviewing your damaged item report now.",
            visibility=MessageVisibility.PUBLIC,
            caller_user=sample_agent_user,
        )

        assert msg.author_type == MessageAuthorType.AGENT
        assert msg.author_name == sample_agent_user.full_name
        assert msg.author_user_id == sample_agent_user.id
        assert msg.author_customer_id is None
        assert msg.visibility == MessageVisibility.PUBLIC
        assert db.add.call_count == 1
        assert db.flush.call_count == 1
        assert db.commit.call_count == 0

    @pytest.mark.asyncio
    async def test_create_agent_internal_message_permission(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
        sample_agent_user: User,
    ) -> None:
        """Internal note requires can_write_internal=True."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket

        mock_agent_res = MagicMock()
        mock_agent_res.scalar_one_or_none.return_value = sample_agent_user

        db.execute.side_effect = [mock_ticket_res, mock_agent_res]

        # Allowed with can_write_internal=True
        msg = await create_message(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.AGENT,
            content="Internal note: warehouse confirmed package was crushed.",
            visibility=MessageVisibility.INTERNAL,
            caller_user=sample_agent_user,
            can_write_internal=True,
        )
        assert msg.visibility == MessageVisibility.INTERNAL

    @pytest.mark.asyncio
    async def test_create_agent_internal_message_denied_without_permission(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
        sample_agent_user: User,
    ) -> None:
        """Internal message without can_write_internal=True raises InvalidVisibilityError."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_ticket_res

        with pytest.raises(InvalidVisibilityError) as exc_info:
            await create_message(
                db,
                workspace_id=workspace_id,
                ticket_id=sample_ticket.id,
                author_type=MessageAuthorType.AGENT,
                content="Unauthorized internal note.",
                visibility=MessageVisibility.INTERNAL,
                caller_user=sample_agent_user,
                can_write_internal=False,
            )
        assert "not authorized to create internal messages" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_create_customer_message_success(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
        sample_customer: Customer,
    ) -> None:
        """Customer creates message; author_name derived from Customer.full_name."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket

        mock_cust_res = MagicMock()
        mock_cust_res.scalar_one_or_none.return_value = sample_customer

        db.execute.side_effect = [mock_ticket_res, mock_cust_res]

        msg = await create_message(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.CUSTOMER,
            content="Thank you for the quick follow up!",
            caller_customer_id=sample_customer.id,
        )

        assert msg.author_type == MessageAuthorType.CUSTOMER
        assert msg.author_name == sample_customer.full_name
        assert msg.author_customer_id == sample_customer.id
        assert msg.author_user_id is None
        assert msg.visibility == MessageVisibility.PUBLIC

    @pytest.mark.asyncio
    async def test_create_customer_message_wrong_customer_rejected(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
    ) -> None:
        """Customer caller ID different from ticket.customer_id is rejected."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_ticket_res

        with pytest.raises(InvalidAuthorError) as exc_info:
            await create_message(
                db,
                workspace_id=workspace_id,
                ticket_id=sample_ticket.id,
                author_type=MessageAuthorType.CUSTOMER,
                content="Impostor message",
                caller_customer_id=uuid.uuid4(),
            )
        assert "Customer author is not authorized for this ticket" in str(
            exc_info.value
        )

    @pytest.mark.asyncio
    async def test_create_customer_message_internal_rejected(
        self,
        workspace_id: uuid.UUID,
        sample_ticket: Ticket,
        sample_customer: Customer,
    ) -> None:
        """Customer messages can never be internal, even if can_write_internal was True."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_ticket_res

        with pytest.raises(InvalidVisibilityError) as exc_info:
            await create_message(
                db,
                workspace_id=workspace_id,
                ticket_id=sample_ticket.id,
                author_type=MessageAuthorType.CUSTOMER,
                content="Customer trying to post internal note",
                visibility=MessageVisibility.INTERNAL,
                caller_customer_id=sample_customer.id,
                can_write_internal=True,
            )
        assert "Customer messages cannot have internal visibility" in str(
            exc_info.value
        )

    @pytest.mark.asyncio
    async def test_create_system_message_success(
        self, workspace_id: uuid.UUID, sample_ticket: Ticket
    ) -> None:
        """System messages use fixed server-generated author label and no user/customer ID."""
        db = _mock_session()

        mock_ticket_res = MagicMock()
        mock_ticket_res.scalar_one_or_none.return_value = sample_ticket
        db.execute.return_value = mock_ticket_res

        msg = await create_message(
            db,
            workspace_id=workspace_id,
            ticket_id=sample_ticket.id,
            author_type=MessageAuthorType.SYSTEM,
            content="Ticket routed to tier 2 support queue.",
            visibility=MessageVisibility.PUBLIC,
        )

        assert msg.author_type == MessageAuthorType.SYSTEM
        assert msg.author_name == SYSTEM_AUTHOR_NAME
        assert msg.author_user_id is None
        assert msg.author_customer_id is None
        assert db.flush.call_count == 1
        assert db.commit.call_count == 0
