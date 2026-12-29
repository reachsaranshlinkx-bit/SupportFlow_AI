"""SupportFlow Ticket and TicketMessage Pydantic Schemas.

Defines request and response schemas for customer support tickets, lifecycle updates,
conversation messages, and paginated queue listings.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.ticket import (
    CommunicationChannel,
    MessageAuthorType,
    MessageVisibility,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)

# Constraints aligned with Ticket domain models
MAX_SUBJECT_LENGTH = 255
MAX_MESSAGE_CONTENT_LENGTH = 20000


def _validate_subject(v: Any) -> str:
    """Normalize and validate ticket subject line."""
    if not isinstance(v, str):
        raise TypeError("Subject must be a string.")
    trimmed = v.strip()
    if not trimmed:
        raise ValueError("Subject cannot be empty or whitespace.")
    if len(trimmed) > MAX_SUBJECT_LENGTH:
        raise ValueError(
            f"Subject cannot exceed {MAX_SUBJECT_LENGTH} characters: {len(trimmed)}"
        )
    return trimmed


def _validate_content(v: Any) -> str:
    """Normalize and validate message text content."""
    if not isinstance(v, str):
        raise TypeError("Message content must be a string.")
    trimmed = v.strip()
    if not trimmed:
        raise ValueError("Message content cannot be empty or whitespace.")
    if len(trimmed) > MAX_MESSAGE_CONTENT_LENGTH:
        raise ValueError(
            f"Message content cannot exceed {MAX_MESSAGE_CONTENT_LENGTH} characters: {len(trimmed)}"
        )
    return trimmed


def _validate_timezone_aware(v: datetime, field_name: str = "sla_deadline") -> datetime:
    """Ensure datetime has timezone information."""
    if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime.")
    return v


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------


class TicketCreateRequest(BaseModel):
    """Request schema for creating a new customer support ticket."""

    customer_id: uuid.UUID = Field(
        ...,
        description="Customer UUID associated with the inquiry",
    )
    order_id: uuid.UUID | None = Field(
        default=None,
        description="Optional associated e-commerce order UUID",
    )
    subject: str = Field(
        ...,
        max_length=MAX_SUBJECT_LENGTH,
        description="Ticket subject line describing the customer issue",
    )
    priority: TicketPriority = Field(
        default=TicketPriority.NORMAL,
        description="Ticket urgency priority (default: normal)",
    )
    category: TicketCategory = Field(
        ...,
        description="E-commerce support classification",
    )
    channel: CommunicationChannel = Field(
        default=CommunicationChannel.EMAIL,
        description="Intake communication channel (default: email)",
    )
    sla_deadline: datetime = Field(
        ...,
        description="Required timezone-aware SLA resolution deadline",
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: Any) -> str:
        return _validate_subject(v)

    @field_validator("sla_deadline")
    @classmethod
    def validate_sla_deadline(cls, v: datetime) -> datetime:
        return _validate_timezone_aware(v, "sla_deadline")


class TicketUpdateRequest(BaseModel):
    """Request schema for updating an existing support ticket.

    Requires at least one field to be provided.
    Explicit null is permitted ONLY for order_id and assigned_agent_id to clear relationships.
    Explicit null is strictly rejected for all other fields.
    """

    subject: str | None = Field(
        default=None,
        max_length=MAX_SUBJECT_LENGTH,
        description="Updated ticket subject line",
    )
    status: TicketStatus | None = Field(
        default=None,
        description="Updated lifecycle status",
    )
    priority: TicketPriority | None = Field(
        default=None,
        description="Updated urgency priority",
    )
    category: TicketCategory | None = Field(
        default=None,
        description="Updated inquiry category",
    )
    channel: CommunicationChannel | None = Field(
        default=None,
        description="Updated communication channel",
    )
    order_id: uuid.UUID | None = Field(
        default=None,
        description="Updated order UUID or null to detach order",
    )
    assigned_agent_id: uuid.UUID | None = Field(
        default=None,
        description="Updated agent user UUID or null to unassign",
    )
    sla_deadline: datetime | None = Field(
        default=None,
        description="Updated timezone-aware SLA resolution deadline",
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("subject", mode="before")
    @classmethod
    def validate_subject(cls, v: Any) -> str | None:
        if v is None:
            return None
        return _validate_subject(v)

    @field_validator("sla_deadline")
    @classmethod
    def validate_sla_deadline(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        return _validate_timezone_aware(v, "sla_deadline")

    @model_validator(mode="after")
    def validate_update_payload(self) -> Self:
        """Enforce at-least-one-field and non-nullable field rules."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")

        non_nullable_fields = {
            "subject",
            "status",
            "priority",
            "category",
            "channel",
            "sla_deadline",
        }
        for field_name in non_nullable_fields:
            if (
                field_name in self.model_fields_set
                and getattr(self, field_name) is None
            ):
                raise ValueError(f"Field '{field_name}' cannot be null.")

        return self


class TicketMessageCreateRequest(BaseModel):
    """Request schema for creating a new conversation message in a ticket."""

    content: str = Field(
        ...,
        max_length=MAX_MESSAGE_CONTENT_LENGTH,
        description="Message text body",
    )
    visibility: MessageVisibility = Field(
        default=MessageVisibility.PUBLIC,
        description="Visibility scope (public or internal, default: public)",
    )

    model_config = ConfigDict(extra="forbid")

    @field_validator("content", mode="before")
    @classmethod
    def validate_content(cls, v: Any) -> str:
        return _validate_content(v)


# ---------------------------------------------------------------------------
# Response Schemas
# ---------------------------------------------------------------------------


class TicketCustomerSummary(BaseModel):
    """Customer profile summary for ticket listings and details."""

    id: uuid.UUID = Field(..., description="Customer unique identifier")
    full_name: str = Field(..., description="Customer full name")
    email: str = Field(..., description="Customer email address")
    tier: str = Field(default="standard", description="Customer membership tier")
    lifetime_orders: int = Field(
        default=0, ge=0, description="Customer total lifetime orders"
    )
    lifetime_spend_minor: int = Field(
        default=0,
        ge=0,
        description="Customer total lifetime spend in integer minor units",
    )
    currency: str = Field(default="USD", description="Customer default currency")
    phone: str | None = Field(default=None, description="Customer contact phone number")

    model_config = ConfigDict(from_attributes=True)


class TicketOrderItemSummary(BaseModel):
    """Order item line summary for ticket context."""

    id: uuid.UUID = Field(..., description="Order item unique identifier")
    sku: str = Field(..., description="Product SKU code")
    title: str = Field(..., description="Product title")
    variant: str | None = Field(default=None, description="Product variant details")
    quantity: int = Field(default=1, ge=1, description="Purchased item quantity")
    unit_price_minor: int = Field(
        default=0, ge=0, description="Item unit price in integer minor units"
    )
    return_eligible: bool = Field(
        default=False, description="Whether this item is eligible for return"
    )
    image_url: str | None = Field(default=None, description="Product image preview URL")

    model_config = ConfigDict(from_attributes=True)


class TicketOrderSummary(BaseModel):
    """Order summary for ticket listings and details."""

    id: uuid.UUID = Field(..., description="Order unique identifier")
    order_number: str = Field(..., description="Human-readable order tracking number")
    status: str = Field(..., description="Order fulfillment status")
    order_date: datetime = Field(..., description="Order placement timestamp")
    delivered_date: datetime | None = Field(
        default=None, description="Order delivery timestamp if delivered"
    )
    currency: str = Field(default="USD", description="Order currency")
    total_minor: int = Field(
        default=0, ge=0, description="Order total in integer minor units"
    )
    tracking_number: str | None = Field(
        default=None, description="Shipment tracking number if dispatched"
    )
    carrier: str | None = Field(default=None, description="Logistics shipping carrier")
    items: list[TicketOrderItemSummary] = Field(
        default_factory=list, description="Associated order items"
    )

    model_config = ConfigDict(from_attributes=True)


class TicketAgentSummary(BaseModel):
    """Assigned agent user summary for ticket listings and details."""

    id: uuid.UUID = Field(..., description="Agent user unique identifier")
    email: str = Field(..., description="Agent corporate email address")
    full_name: str = Field(..., description="Agent full name")

    model_config = ConfigDict(from_attributes=True)


class TicketResponse(BaseModel):
    """Public support ticket response schema."""

    id: uuid.UUID = Field(..., description="Ticket unique identifier")
    display_id: str = Field(
        ..., description="Human-readable ticket identifier (e.g. TKT-1042)"
    )
    customer_id: uuid.UUID = Field(..., description="Customer unique identifier")
    order_id: uuid.UUID | None = Field(
        default=None, description="Associated order identifier if linked"
    )
    assigned_agent_id: uuid.UUID | None = Field(
        default=None, description="Assigned agent user identifier if assigned"
    )
    subject: str = Field(..., description="Ticket subject line")
    status: TicketStatus = Field(..., description="Current lifecycle status")
    priority: TicketPriority = Field(..., description="Urgency priority level")
    category: TicketCategory = Field(..., description="E-commerce support category")
    channel: CommunicationChannel = Field(
        ..., description="Intake communication channel"
    )
    sla_deadline: datetime = Field(..., description="SLA resolution deadline timestamp")
    sla_remaining_minutes: int = Field(
        ..., description="Derived remaining SLA time in minutes"
    )
    created_at: datetime = Field(..., description="Ticket creation timestamp")
    updated_at: datetime = Field(..., description="Last modification timestamp")

    # Contextual relational summaries (backward-compatible; default to None when not loaded)
    customer: TicketCustomerSummary | None = Field(
        default=None, description="Associated customer profile summary if loaded"
    )
    order: TicketOrderSummary | None = Field(
        default=None, description="Associated order summary if linked and loaded"
    )
    assigned_agent: TicketAgentSummary | None = Field(
        default=None, description="Assigned staff agent summary if assigned and loaded"
    )

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def handle_unloaded_relationships(cls, data: Any) -> Any:
        """Safely handle SQLAlchemy models with lazy='raise' on relationships.

        If relationships are loaded, they are read; if unloaded (e.g. in minimal mocks),
        they resolve to None without raising InvalidRequestError.
        """
        if hasattr(data, "__table__"):
            from sqlalchemy import inspect
            from sqlalchemy.orm.base import NO_VALUE

            insp = inspect(data)
            if insp is not None and hasattr(insp, "attrs"):
                unloaded: set[str] = set()
                for rel in ("customer", "order", "assigned_agent"):
                    attr = insp.attrs.get(rel)
                    if attr is not None and attr.loaded_value is NO_VALUE:
                        unloaded.add(rel)
                if unloaded:

                    class _LazySafeProxy:
                        def __init__(self, target: Any, unloaded_fields: set[str]):
                            self._target = target
                            self._unloaded = unloaded_fields

                        def __getattr__(self, name: str) -> Any:
                            if name in self._unloaded:
                                return None
                            return getattr(self._target, name)

                    return _LazySafeProxy(data, unloaded)
        return data


class TicketMessageResponse(BaseModel):
    """Support ticket conversation message response schema."""

    id: uuid.UUID = Field(..., description="Message unique identifier")
    ticket_id: uuid.UUID = Field(..., description="Associated ticket identifier")
    author_type: MessageAuthorType = Field(
        ..., description="Message author classification"
    )
    author_name: str = Field(..., description="Snapshot of author display name")
    author_avatar: str | None = Field(
        default=None, description="Snapshot of author avatar initials/code"
    )
    visibility: MessageVisibility = Field(
        ..., description="Message visibility (public, internal)"
    )
    content: str = Field(..., description="Message text body content")
    created_at: datetime = Field(..., description="Message creation timestamp")

    model_config = ConfigDict(from_attributes=True)


class TicketDetailResponse(TicketResponse):
    """Comprehensive support ticket detail response including conversation messages."""

    messages: list[TicketMessageResponse] = Field(
        default_factory=list,
        description="Chronological conversation message thread",
    )

    model_config = ConfigDict(from_attributes=True)


class TicketListResponse(BaseModel):
    """Paginated list response of support tickets."""

    items: list[TicketResponse] = Field(
        default_factory=list, description="List of tickets"
    )
    total: int = Field(..., ge=0, description="Total matching tickets count")
    limit: int = Field(..., ge=1, le=100, description="Page size limit (1 to 100)")
    offset: int = Field(..., ge=0, description="Page offset")

    model_config = ConfigDict(from_attributes=True)


class TicketMessageListResponse(BaseModel):
    """Paginated list response of ticket messages."""

    items: list[TicketMessageResponse] = Field(
        default_factory=list, description="List of ticket messages"
    )
    total: int = Field(..., ge=0, description="Total matching messages count")
    limit: int = Field(..., ge=1, le=100, description="Page size limit (1 to 100)")
    offset: int = Field(..., ge=0, description="Page offset")

    model_config = ConfigDict(from_attributes=True)


__all__ = [
    "MAX_MESSAGE_CONTENT_LENGTH",
    "MAX_SUBJECT_LENGTH",
    "TicketAgentSummary",
    "TicketCreateRequest",
    "TicketCustomerSummary",
    "TicketDetailResponse",
    "TicketListResponse",
    "TicketMessageCreateRequest",
    "TicketMessageListResponse",
    "TicketMessageResponse",
    "TicketOrderItemSummary",
    "TicketOrderSummary",
    "TicketResponse",
    "TicketUpdateRequest",
]
