"""Workspace-scoped ticket analytics service using SQL aggregates."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ticket import (
    MessageAuthorType,
    MessageVisibility,
    Ticket,
    TicketMessage,
    TicketStatus,
)
from app.schemas.analytics import (
    CategoryDistributionPoint,
    DailyTicketVolumePoint,
    WorkspaceAnalyticsResponse,
)


async def get_workspace_analytics(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    start_date: date,
    end_date: date,
) -> WorkspaceAnalyticsResponse:
    """Compute workspace-scoped ticket analytics for tickets created in [start_date, end_date]."""
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date.")

    start_dt = datetime.combine(start_date, time.min, tzinfo=UTC)
    end_exclusive_dt = datetime.combine(
        end_date + timedelta(days=1), time.min, tzinfo=UTC
    )

    cohort_filter = (
        Ticket.workspace_id == workspace_id,
        Ticket.deleted_at.is_(None),
        Ticket.created_at >= start_dt,
        Ticket.created_at < end_exclusive_dt,
    )

    # 1. Cohort counts: total, currently open, currently resolved
    counts_stmt = select(
        func.count(Ticket.id).label("total_tickets"),
        func.coalesce(
            func.sum(
                case(
                    (Ticket.status == TicketStatus.OPEN.value, 1),
                    else_=0,
                )
            ),
            0,
        ).label("open_tickets"),
        func.coalesce(
            func.sum(
                case(
                    (Ticket.status == TicketStatus.RESOLVED.value, 1),
                    else_=0,
                )
            ),
            0,
        ).label("resolved_tickets"),
    ).where(*cohort_filter)
    counts_row = (await db.execute(counts_stmt)).one()

    # 2. Average first public agent response time in seconds (excluding tickets without one)
    first_reply_sq = (
        select(
            TicketMessage.ticket_id.label("ticket_id"),
            func.min(TicketMessage.created_at).label("first_reply_at"),
        )
        .select_from(TicketMessage)
        .join(Ticket, Ticket.id == TicketMessage.ticket_id)
        .where(
            TicketMessage.workspace_id == workspace_id,
            TicketMessage.author_type == MessageAuthorType.AGENT.value,
            TicketMessage.visibility == MessageVisibility.PUBLIC.value,
            TicketMessage.created_at >= Ticket.created_at,
        )
        .group_by(TicketMessage.ticket_id)
        .subquery()
    )

    response_seconds_expr = func.extract(
        "epoch",
        first_reply_sq.c.first_reply_at - Ticket.created_at,
    )
    avg_resp_stmt = (
        select(func.avg(response_seconds_expr))
        .select_from(Ticket)
        .join(first_reply_sq, first_reply_sq.c.ticket_id == Ticket.id)
        .where(*cohort_filter)
    )
    raw_avg = await db.scalar(avg_resp_stmt)
    avg_first_response_seconds = float(raw_avg) if raw_avg is not None else None

    # 3. Daily ticket creation volume (explicitly grouped in UTC)
    day_col = cast(func.timezone("UTC", Ticket.created_at), Date).label("day")
    daily_stmt = (
        select(day_col, func.count(Ticket.id).label("cnt"))
        .where(*cohort_filter)
        .group_by(day_col)
        .order_by(day_col.asc())
    )
    daily_rows = (await db.execute(daily_stmt)).all()
    daily_volume = [
        DailyTicketVolumePoint(date=row.day, count=int(row.cnt)) for row in daily_rows
    ]

    # 4. Category distribution
    cat_stmt = (
        select(Ticket.category, func.count(Ticket.id).label("cnt"))
        .where(*cohort_filter)
        .group_by(Ticket.category)
        .order_by(func.count(Ticket.id).desc(), Ticket.category.asc())
    )
    cat_rows = (await db.execute(cat_stmt)).all()
    category_distribution = [
        CategoryDistributionPoint(category=str(row.category), count=int(row.cnt))
        for row in cat_rows
    ]

    return WorkspaceAnalyticsResponse(
        start_date=start_date,
        end_date=end_date,
        total_tickets=int(counts_row.total_tickets or 0),
        open_tickets=int(counts_row.open_tickets or 0),
        resolved_tickets=int(counts_row.resolved_tickets or 0),
        avg_first_response_seconds=avg_first_response_seconds,
        daily_volume=daily_volume,
        category_distribution=category_distribution,
    )
