"""PostgreSQL integration tests for M3 workspace analytics."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.models.customer import Customer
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
from app.services.analytics import get_workspace_analytics


@pytest.mark.integration
@pytest.mark.asyncio
async def test_workspace_analytics_behavioral_in_postgres(
    test_engine: AsyncEngine,
) -> None:
    """Verify real PostgreSQL aggregation for first-response, isolation, and soft-delete."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_a_id = uuid4()
    ws_b_id = uuid4()
    cust_a_id = uuid4()
    cust_b_id = uuid4()
    agent_user_id = uuid4()
    base_time = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)

    async with session_factory() as session, session.begin():
        session.add_all(
            [
                User(
                    id=agent_user_id,
                    email=f"agent-{agent_user_id.hex[:8]}@example.com",
                    full_name="Test Agent",
                    is_active=True,
                    is_verified=True,
                ),
                Workspace(id=ws_a_id, name="Analytics A", slug=f"ana-a-{ws_a_id.hex[:8]}"),
                Workspace(id=ws_b_id, name="Analytics B", slug=f"ana-b-{ws_b_id.hex[:8]}"),
                Customer(
                    id=cust_a_id,
                    workspace_id=ws_a_id,
                    email=f"a-{cust_a_id.hex[:8]}@example.com",
                    full_name="Customer A",
                ),
                Customer(
                    id=cust_b_id,
                    workspace_id=ws_b_id,
                    email=f"b-{cust_b_id.hex[:8]}@example.com",
                    full_name="Customer B",
                ),
            ]
        )
        await session.flush()

        # T1: valid public agent reply at +120s (after an internal note at +30s)
        t1 = Ticket(
            id=uuid4(),
            workspace_id=ws_a_id,
            customer_id=cust_a_id,
            display_id="ANA-1",
            subject="Valid reply",
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.NORMAL.value,
            category=TicketCategory.BILLING_ISSUE.value,
            channel=CommunicationChannel.EMAIL.value,
            sla_deadline=base_time + timedelta(hours=24),
        )
        t1.created_at = base_time

        # T2: invalid pre-creation public agent reply at -60s, valid one at +60s
        t2 = Ticket(
            id=uuid4(),
            workspace_id=ws_a_id,
            customer_id=cust_a_id,
            display_id="ANA-2",
            subject="Pre-creation then valid",
            status=TicketStatus.RESOLVED.value,
            priority=TicketPriority.NORMAL.value,
            category=TicketCategory.PRODUCT_INQUIRY.value,
            channel=CommunicationChannel.EMAIL.value,
            sla_deadline=base_time + timedelta(hours=24),
        )
        t2.created_at = base_time

        # T3: no qualifying public agent reply (only pre-creation reply)
        t3 = Ticket(
            id=uuid4(),
            workspace_id=ws_a_id,
            customer_id=cust_a_id,
            display_id="ANA-3",
            subject="Only pre-creation",
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.NORMAL.value,
            category=TicketCategory.BILLING_ISSUE.value,
            channel=CommunicationChannel.EMAIL.value,
            sla_deadline=base_time + timedelta(hours=24),
        )
        t3.created_at = base_time

        # T4: soft-deleted ticket in ws_a (must be excluded)
        t4_deleted = Ticket(
            id=uuid4(),
            workspace_id=ws_a_id,
            customer_id=cust_a_id,
            display_id="ANA-4",
            subject="Deleted",
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.NORMAL.value,
            category=TicketCategory.BILLING_ISSUE.value,
            channel=CommunicationChannel.EMAIL.value,
            sla_deadline=base_time + timedelta(hours=24),
            deleted_at=base_time + timedelta(minutes=1),
        )
        t4_deleted.created_at = base_time

        # T5: ticket in ws_b (must be excluded from ws_a)
        t5_other_ws = Ticket(
            id=uuid4(),
            workspace_id=ws_b_id,
            customer_id=cust_b_id,
            display_id="ANA-5",
            subject="Other workspace",
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.NORMAL.value,
            category=TicketCategory.BILLING_ISSUE.value,
            channel=CommunicationChannel.EMAIL.value,
            sla_deadline=base_time + timedelta(hours=24),
        )
        t5_other_ws.created_at = base_time

        session.add_all([t1, t2, t3, t4_deleted, t5_other_ws])
        await session.flush()

        m1_internal = TicketMessage(
            workspace_id=ws_a_id,
            ticket_id=t1.id,
            author_type=MessageAuthorType.AGENT.value,
            visibility=MessageVisibility.INTERNAL.value,
            author_user_id=agent_user_id,
            author_name="Agent",
            content="Internal note",
        )
        m1_internal.created_at = base_time + timedelta(seconds=30)

        m1_public = TicketMessage(
            workspace_id=ws_a_id,
            ticket_id=t1.id,
            author_type=MessageAuthorType.AGENT.value,
            visibility=MessageVisibility.PUBLIC.value,
            author_user_id=agent_user_id,
            author_name="Agent",
            content="Public reply",
        )
        m1_public.created_at = base_time + timedelta(seconds=120)

        m2_invalid = TicketMessage(
            workspace_id=ws_a_id,
            ticket_id=t2.id,
            author_type=MessageAuthorType.AGENT.value,
            visibility=MessageVisibility.PUBLIC.value,
            author_user_id=agent_user_id,
            author_name="Agent",
            content="Pre-creation",
        )
        m2_invalid.created_at = base_time - timedelta(seconds=60)

        m2_valid = TicketMessage(
            workspace_id=ws_a_id,
            ticket_id=t2.id,
            author_type=MessageAuthorType.AGENT.value,
            visibility=MessageVisibility.PUBLIC.value,
            author_user_id=agent_user_id,
            author_name="Agent",
            content="Valid reply",
        )
        m2_valid.created_at = base_time + timedelta(seconds=60)

        m3_invalid = TicketMessage(
            workspace_id=ws_a_id,
            ticket_id=t3.id,
            author_type=MessageAuthorType.AGENT.value,
            visibility=MessageVisibility.PUBLIC.value,
            author_user_id=agent_user_id,
            author_name="Agent",
            content="Only pre-creation",
        )
        m3_invalid.created_at = base_time - timedelta(seconds=60)

        session.add_all([m1_internal, m1_public, m2_invalid, m2_valid, m3_invalid])

    try:
        async with session_factory() as read_session:
            res = await get_workspace_analytics(
                read_session,
                workspace_id=ws_a_id,
                start_date=date(2026, 12, 28),
                end_date=date(2026, 12, 28),
            )

        assert res.total_tickets == 3
        assert res.open_tickets == 2
        assert res.resolved_tickets == 1
        # Average of 120s (T1) and 60s (T2); T3 excluded -> 90.0s
        assert res.avg_first_response_seconds == pytest.approx(90.0)
    finally:
        async with session_factory() as cleanup_session, cleanup_session.begin():
            await cleanup_session.execute(
                delete(TicketMessage).where(TicketMessage.workspace_id.in_([ws_a_id, ws_b_id]))
            )
            await cleanup_session.execute(
                delete(Ticket).where(Ticket.workspace_id.in_([ws_a_id, ws_b_id]))
            )
            await cleanup_session.execute(
                delete(Customer).where(Customer.workspace_id.in_([ws_a_id, ws_b_id]))
            )
            await cleanup_session.execute(
                delete(Workspace).where(Workspace.id.in_([ws_a_id, ws_b_id]))
            )
            await cleanup_session.execute(
                delete(User).where(User.id == agent_user_id)
            )
