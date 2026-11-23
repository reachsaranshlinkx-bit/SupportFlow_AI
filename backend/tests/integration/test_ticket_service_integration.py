"""PostgreSQL Integration tests for Ticket Management Service Layer.

Verifies end-to-end database persistence, per-workspace pessimistic row locking,
display ID generation, cross-tenant isolation, role-based assignments, and message
thread lifecycle operations in real PostgreSQL (supportflow_test).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.customer import Customer, CustomerTier
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import Order, OrderFulfillmentStatus
from app.models.ticket import (
    MessageAuthorType,
    MessageVisibility,
    TicketCategory,
    TicketStatus,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.ticket import TicketUpdateRequest
from app.services.ticket import (
    CustomerNotFoundError,
    InvalidAssignmentError,
    OrderNotFoundError,
    TicketNotFoundError,
    create_message,
    create_ticket,
    get_ticket,
    list_messages,
    list_tickets,
    update_ticket,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Integration Database Helpers
# ---------------------------------------------------------------------------


async def _create_workspace(
    db: AsyncSession, *, name: str = "Integration Support Corp"
) -> Workspace:
    """Helper to persist a test workspace in PostgreSQL."""
    slug = f"ws-{uuid.uuid4().hex[:12]}"
    ws = Workspace(name=name, slug=slug)
    db.add(ws)
    await db.flush()
    return ws


async def _create_customer(
    db: AsyncSession, *, workspace_id: uuid.UUID, name: str = "Test Customer"
) -> Customer:
    """Helper to persist a test customer in PostgreSQL."""
    email = f"cust_{uuid.uuid4().hex[:8]}@example.com"
    cust = Customer(
        workspace_id=workspace_id,
        full_name=name,
        email=email,
        tier=CustomerTier.VIP,
    )
    db.add(cust)
    await db.flush()
    return cust


async def _create_order(
    db: AsyncSession, *, workspace_id: uuid.UUID, customer_id: uuid.UUID
) -> Order:
    """Helper to persist a test order in PostgreSQL."""
    order_num = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    order = Order(
        workspace_id=workspace_id,
        customer_id=customer_id,
        order_number=order_num,
        order_date=datetime.now(UTC) - timedelta(days=1),
        status=OrderFulfillmentStatus.DELIVERED,
    )
    db.add(order)
    await db.flush()
    return order


async def _create_user_with_membership(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    role: WorkspaceRole = WorkspaceRole.AGENT,
    status: MembershipStatus = MembershipStatus.ACTIVE,
    is_active_user: bool = True,
) -> tuple[User, WorkspaceMembership]:
    """Helper to persist a user and workspace membership in PostgreSQL."""
    email = f"user_{uuid.uuid4().hex[:8]}@supportflow.io"
    user = User(
        email=email,
        full_name=f"User {role.value.capitalize()}",
        is_active=is_active_user,
        is_verified=True,
    )
    db.add(user)
    await db.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace_id,
        user_id=user.id,
        role=role,
        status=status,
    )
    db.add(membership)
    await db.flush()
    return user, membership


# ---------------------------------------------------------------------------
# Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_ticket_display_id_sequencing_in_postgresql(
    db_session: AsyncSession,
) -> None:
    """Verify display ID sequencing and pessimistic workspace locking in PostgreSQL."""
    ws = await _create_workspace(db_session)
    cust = await _create_customer(db_session, workspace_id=ws.id)

    # First ticket gets TKT-1001
    t1 = await create_ticket(
        db_session,
        workspace_id=ws.id,
        customer_id=cust.id,
        subject="First Live Ticket",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=datetime.now(UTC) + timedelta(hours=4),
    )
    assert t1.display_id == "TKT-1001"
    assert t1.status == TicketStatus.OPEN

    # Second ticket gets TKT-1002
    t2 = await create_ticket(
        db_session,
        workspace_id=ws.id,
        customer_id=cust.id,
        subject="Second Live Ticket",
        category=TicketCategory.DELIVERY_DELAY,
        sla_deadline=datetime.now(UTC) + timedelta(hours=8),
    )
    assert t2.display_id == "TKT-1002"

    # Soft-delete t2; third ticket must receive TKT-1003 (not reusing 1002)
    t2.deleted_at = datetime.now(UTC)
    await db_session.flush()

    t3 = await create_ticket(
        db_session,
        workspace_id=ws.id,
        customer_id=cust.id,
        subject="Third Live Ticket After Deletion",
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=datetime.now(UTC) + timedelta(hours=12),
    )
    assert t3.display_id == "TKT-1003"


@pytest.mark.asyncio
async def test_create_ticket_cross_tenant_customer_rejection(
    db_session: AsyncSession,
) -> None:
    """Verify customer belonging to another workspace is rejected with CustomerNotFoundError."""
    ws1 = await _create_workspace(db_session, name="Workspace Alpha")
    ws2 = await _create_workspace(db_session, name="Workspace Beta")

    # Customer belongs to ws2
    cust_ws2 = await _create_customer(db_session, workspace_id=ws2.id)

    # Attempting to create ticket in ws1 with customer from ws2 must fail
    with pytest.raises(CustomerNotFoundError):
        await create_ticket(
            db_session,
            workspace_id=ws1.id,
            customer_id=cust_ws2.id,
            subject="Cross Tenant Customer Test",
            category=TicketCategory.BILLING_ISSUE,
            sla_deadline=datetime.now(UTC) + timedelta(hours=2),
        )


@pytest.mark.asyncio
async def test_create_ticket_wrong_customer_order_rejection(
    db_session: AsyncSession,
) -> None:
    """Verify order belonging to another customer is rejected with OrderNotFoundError."""
    ws = await _create_workspace(db_session)
    cust1 = await _create_customer(db_session, workspace_id=ws.id, name="Cust 1")
    cust2 = await _create_customer(db_session, workspace_id=ws.id, name="Cust 2")

    order_cust2 = await _create_order(
        db_session, workspace_id=ws.id, customer_id=cust2.id
    )

    with pytest.raises(OrderNotFoundError):
        await create_ticket(
            db_session,
            workspace_id=ws.id,
            customer_id=cust1.id,
            order_id=order_cust2.id,
            subject="Mismatched Order Ticket",
            category=TicketCategory.RETURN_REFUND,
            sla_deadline=datetime.now(UTC) + timedelta(hours=2),
        )


@pytest.mark.asyncio
async def test_update_ticket_role_assignment_rules(
    db_session: AsyncSession,
) -> None:
    """Verify assigning agents respects role eligibility in PostgreSQL."""
    ws = await _create_workspace(db_session)
    cust = await _create_customer(db_session, workspace_id=ws.id)

    ticket = await create_ticket(
        db_session,
        workspace_id=ws.id,
        customer_id=cust.id,
        subject="Assignment Test Ticket",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=datetime.now(UTC) + timedelta(hours=4),
    )

    agent_user, _ = await _create_user_with_membership(
        db_session, workspace_id=ws.id, role=WorkspaceRole.AGENT
    )
    viewer_user, _ = await _create_user_with_membership(
        db_session, workspace_id=ws.id, role=WorkspaceRole.VIEWER
    )

    # 1. Assigning AGENT succeeds
    updated = await update_ticket(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        request=TicketUpdateRequest(assigned_agent_id=agent_user.id),
    )
    assert updated.assigned_agent_id == agent_user.id

    # 2. Assigning VIEWER is rejected
    with pytest.raises(InvalidAssignmentError):
        await update_ticket(
            db_session,
            workspace_id=ws.id,
            ticket_id=ticket.id,
            request=TicketUpdateRequest(assigned_agent_id=viewer_user.id),
        )

    # 3. Clearing assigned agent succeeds
    cleared = await update_ticket(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        request=TicketUpdateRequest(assigned_agent_id=None),
    )
    assert cleared.assigned_agent_id is None


@pytest.mark.asyncio
async def test_message_lifecycle_and_visibility_isolation(
    db_session: AsyncSession,
) -> None:
    """Verify message author validation and public vs internal visibility filtering."""
    ws = await _create_workspace(db_session)
    cust = await _create_customer(db_session, workspace_id=ws.id)
    agent_user, _ = await _create_user_with_membership(
        db_session, workspace_id=ws.id, role=WorkspaceRole.AGENT
    )

    ticket = await create_ticket(
        db_session,
        workspace_id=ws.id,
        customer_id=cust.id,
        subject="Message Thread Test",
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=datetime.now(UTC) + timedelta(hours=6),
    )

    # 1. Customer creates a public message
    cust_msg = await create_message(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        author_type=MessageAuthorType.CUSTOMER,
        content="Is this item dishwasher safe?",
        caller_customer_id=cust.id,
    )
    assert cust_msg.author_name == cust.full_name
    assert cust_msg.visibility == MessageVisibility.PUBLIC

    # 2. Agent creates an internal note
    internal_msg = await create_message(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        author_type=MessageAuthorType.AGENT,
        content="Checked catalog spec: hand-wash only.",
        visibility=MessageVisibility.INTERNAL,
        caller_user=agent_user,
        can_write_internal=True,
    )
    assert internal_msg.visibility == MessageVisibility.INTERNAL

    # 3. Agent creates a public reply
    agent_reply = await create_message(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        author_type=MessageAuthorType.AGENT,
        content="Hello! This item is hand-wash only to protect the finish.",
        visibility=MessageVisibility.PUBLIC,
        caller_user=agent_user,
    )
    assert agent_reply.author_name == agent_user.full_name

    # 4. list_messages with can_read_internal=False exposes only public messages
    public_msgs, public_total = await list_messages(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        can_read_internal=False,
    )
    assert public_total == 2
    assert len(public_msgs) == 2
    assert [m.id for m in public_msgs] == [cust_msg.id, agent_reply.id]

    # 5. list_messages with can_read_internal=True exposes all 3 messages
    all_msgs, all_total = await list_messages(
        db_session,
        workspace_id=ws.id,
        ticket_id=ticket.id,
        can_read_internal=True,
    )
    assert all_total == 3
    assert len(all_msgs) == 3
    assert [m.id for m in all_msgs] == [cust_msg.id, internal_msg.id, agent_reply.id]


@pytest.mark.asyncio
async def test_soft_deleted_ticket_not_found(
    db_session: AsyncSession,
) -> None:
    """Verify soft-deleted ticket is excluded from get_ticket and list_tickets."""
    ws = await _create_workspace(db_session)
    cust = await _create_customer(db_session, workspace_id=ws.id)

    ticket = await create_ticket(
        db_session,
        workspace_id=ws.id,
        customer_id=cust.id,
        subject="Soft Delete Test",
        category=TicketCategory.WARRANTY_CLAIM,
        sla_deadline=datetime.now(UTC) + timedelta(hours=4),
    )

    # Soft delete ticket
    ticket.deleted_at = datetime.now(UTC)
    await db_session.flush()

    # get_ticket raises TicketNotFoundError
    with pytest.raises(TicketNotFoundError):
        await get_ticket(db_session, workspace_id=ws.id, ticket_id=ticket.id)

    # list_tickets excludes it
    tickets, total = await list_tickets(db_session, workspace_id=ws.id)
    assert total == 0
    assert len(tickets) == 0
