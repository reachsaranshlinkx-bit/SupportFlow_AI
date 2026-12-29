"""Workspace analytics API endpoints."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceContext, require_workspace_permission
from app.core.permissions import WorkspacePermission
from app.db.session import get_db_session
from app.schemas.analytics import WorkspaceAnalyticsResponse
from app.services.analytics import get_workspace_analytics

router = APIRouter()


@router.get(
    "/{workspace_id}/analytics",
    response_model=WorkspaceAnalyticsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get workspace ticket analytics",
    description=(
        "Returns workspace-scoped ticket cohort counts, average first public agent "
        "response time, daily creation volume, and category distribution."
    ),
)
async def get_workspace_analytics_endpoint(
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_READ)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    start_date: Annotated[date | None, Query()] = None,
    end_date: Annotated[date | None, Query()] = None,
) -> WorkspaceAnalyticsResponse:
    """Return analytics for tickets created in [start_date, end_date]."""
    today = datetime.now(UTC).date()
    resolved_end = end_date if end_date is not None else today
    resolved_start = (
        start_date if start_date is not None else resolved_end - timedelta(days=29)
    )

    if resolved_start > resolved_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="start_date must be on or before end_date.",
        )

    return await get_workspace_analytics(
        db,
        workspace_id=context.workspace.id,
        start_date=resolved_start,
        end_date=resolved_end,
    )
