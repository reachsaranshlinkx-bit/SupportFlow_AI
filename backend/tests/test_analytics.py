"""Unit tests for workspace analytics API and service."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.analytics import get_workspace_analytics_endpoint
from app.schemas.analytics import (
    CategoryDistributionPoint,
    DailyTicketVolumePoint,
    WorkspaceAnalyticsResponse,
)
from app.services.analytics import get_workspace_analytics


@pytest.mark.asyncio
async def test_analytics_endpoint_rejects_invalid_date_range() -> None:
    context = SimpleNamespace(workspace=SimpleNamespace(id=uuid4()))

    with pytest.raises(HTTPException) as exc_info:
        await get_workspace_analytics_endpoint(
            context=context,  # type: ignore[arg-type]
            db=SimpleNamespace(),  # type: ignore[arg-type]
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 10),
        )

    assert exc_info.value.status_code == 422


@pytest.mark.asyncio
async def test_analytics_endpoint_rejects_unauthenticated_request() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    ws_id = uuid4()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(f"/api/v1/workspaces/{ws_id}/analytics")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_get_workspace_analytics_returns_empty_when_no_tickets() -> None:
    class _EmptyDb:
        async def execute(self, stmt):
            sql = str(stmt)
            if "total_tickets" in sql:
                return SimpleNamespace(
                    one=lambda: SimpleNamespace(
                        total_tickets=0,
                        open_tickets=0,
                        resolved_tickets=0,
                    )
                )
            return SimpleNamespace(all=list)

        async def scalar(self, _stmt):
            return None

    res = await get_workspace_analytics(
        _EmptyDb(),  # type: ignore[arg-type]
        workspace_id=uuid4(),
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 28),
    )

    assert res == WorkspaceAnalyticsResponse(
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 28),
        total_tickets=0,
        open_tickets=0,
        resolved_tickets=0,
        avg_first_response_seconds=None,
        daily_volume=[],
        category_distribution=[],
    )


@pytest.mark.asyncio
async def test_get_workspace_analytics_aggregates_counts_and_avg_response() -> None:
    class _PopulatedDb:
        async def execute(self, stmt):
            sql = str(stmt)
            if "total_tickets" in sql:
                return SimpleNamespace(
                    one=lambda: SimpleNamespace(
                        total_tickets=5,
                        open_tickets=2,
                        resolved_tickets=2,
                    )
                )
            if "day" in sql:
                return SimpleNamespace(
                    all=lambda: [
                        SimpleNamespace(day=date(2026, 12, 27), cnt=3),
                        SimpleNamespace(day=date(2026, 12, 28), cnt=2),
                    ]
                )
            return SimpleNamespace(
                all=lambda: [
                    SimpleNamespace(category="billing", cnt=3),
                    SimpleNamespace(category="technical", cnt=2),
                ]
            )

        async def scalar(self, _stmt):
            return 125.5

    res = await get_workspace_analytics(
        _PopulatedDb(),  # type: ignore[arg-type]
        workspace_id=uuid4(),
        start_date=date(2026, 12, 27),
        end_date=date(2026, 12, 28),
    )

    assert res.total_tickets == 5
    assert res.open_tickets == 2
    assert res.resolved_tickets == 2
    assert res.avg_first_response_seconds == 125.5
    assert res.daily_volume == [
        DailyTicketVolumePoint(date=date(2026, 12, 27), count=3),
        DailyTicketVolumePoint(date=date(2026, 12, 28), count=2),
    ]
    assert res.category_distribution == [
        CategoryDistributionPoint(category="billing", count=3),
        CategoryDistributionPoint(category="technical", count=2),
    ]


@pytest.mark.asyncio
async def test_get_workspace_analytics_sql_enforces_utc_isolation_and_filters() -> None:
    """Verify generated SQL enforces UTC grouping, workspace isolation, soft-delete, and public agent filters."""
    captured_sql: list[str] = []

    class _CapturingDb:
        async def execute(self, stmt):
            sql = str(stmt)
            captured_sql.append(sql)
            if "total_tickets" in sql:
                return SimpleNamespace(
                    one=lambda: SimpleNamespace(
                        total_tickets=0,
                        open_tickets=0,
                        resolved_tickets=0,
                    )
                )
            return SimpleNamespace(all=list)

        async def scalar(self, stmt):
            captured_sql.append(str(stmt))

    await get_workspace_analytics(
        _CapturingDb(),  # type: ignore[arg-type]
        workspace_id=uuid4(),
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 28),
    )

    joined_sql = "\n".join(captured_sql).lower()
    assert "timezone(" in joined_sql
    assert "tickets.workspace_id =" in joined_sql
    assert "tickets.deleted_at is null" in joined_sql
    assert "ticket_messages.workspace_id =" in joined_sql
    assert "ticket_messages.author_type =" in joined_sql
    assert "ticket_messages.visibility =" in joined_sql
    assert "ticket_messages.created_at >= tickets.created_at" in joined_sql
    assert "greatest(" not in joined_sql
