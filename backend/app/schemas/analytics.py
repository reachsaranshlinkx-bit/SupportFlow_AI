"""Pydantic schemas for workspace analytics."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class DailyTicketVolumePoint(BaseModel):
    """Daily ticket creation count."""

    date: date
    count: int = Field(..., ge=0)


class CategoryDistributionPoint(BaseModel):
    """Ticket count grouped by category."""

    category: str
    count: int = Field(..., ge=0)


class WorkspaceAnalyticsResponse(BaseModel):
    """Workspace-scoped analytics for tickets created in the requested period."""

    start_date: date
    end_date: date
    total_tickets: int = Field(..., ge=0)
    open_tickets: int = Field(..., ge=0)
    resolved_tickets: int = Field(..., ge=0)
    avg_first_response_seconds: float | None = Field(default=None, ge=0.0)
    daily_volume: list[DailyTicketVolumePoint] = Field(default_factory=list)
    category_distribution: list[CategoryDistributionPoint] = Field(default_factory=list)
