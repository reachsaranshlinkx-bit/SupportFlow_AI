"""SupportFlow Ticket Management Service.

Provides core business logic for customer support ticket workflows, multi-tenant
isolation, SLA tracking, display ID sequencing, and conversation message threads.

All database queries are workspace-scoped to ensure strict tenant boundaries.
Transaction management remains the responsibility of the caller; service functions
flush pending changes via `session.flush()` but never commit.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_loader_criteria

from app.models.customer import Customer
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.order import Order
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
    TicketMessageCreateRequest,
    TicketUpdateRequest,
)

logger = logging.getLogger("supportflow.ticket")

# System author label for automated/platform messages
SYSTEM_AUTHOR_NAME: Final[str] = "SupportFlow System"
BASE_DISPLAY_NUMBER: Final[int] = 1000
MAX_PAGE_LIMIT: Final[int] = 100
DEFAULT_PAGE_LIMIT: Final[int] = 50

# Eligible staff roles for ticket assignments and agent messaging
ELIGIBLE_STAFF_ROLES: Final[frozenset[WorkspaceRole]] = frozenset(
    {
        WorkspaceRole.AGENT,
        WorkspaceRole.ADMIN,
        WorkspaceRole.OWNER,
    }
)


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class TicketServiceError(Exception):
    """Base exception for all ticket service domain operations."""


class TicketNotFoundError(TicketServiceError):
    """Raised when a ticket is not found in the target workspace or is soft-deleted."""


class InvalidRelationError(TicketServiceError):
    """Raised when an associated entity does not exist or does not belong to the workspace/customer."""


class CustomerNotFoundError(InvalidRelationError):
    """Raised when a customer is not found in the workspace or has been soft-deleted."""


class OrderNotFoundError(InvalidRelationError):
    """Raised when an order is not found, does not belong to the workspace, or belongs to another customer."""


class InvalidAssignmentError(TicketServiceError):
    """Raised when an assigned agent is not an active workspace member with an eligible role."""


class InvalidAuthorError(TicketServiceError):
    """Raised when message author identity or authorization fails validation."""


class InvalidVisibilityError(TicketServiceError):
    """Raised when a caller attempts an unauthorized message visibility transition."""


class WorkspaceNotFoundError(TicketServiceError):
    """Raised when the target tenant workspace does not exist or has been soft-deleted."""


class TicketConflictError(TicketServiceError):
    """Raised on concurrent display ID collision or unique constraint violation."""


# ---------------------------------------------------------------------------
# Service Operations
# ---------------------------------------------------------------------------


async def list_tickets(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    status: TicketStatus | str | None = None,
    priority: TicketPriority | str | None = None,
    category: TicketCategory | str | None = None,
    channel: CommunicationChannel | str | None = None,
    customer_id: uuid.UUID | None = None,
    assigned_agent_id: uuid.UUID | None = None,
    search: str | None = None,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> tuple[list[Ticket], int]:
    """Retrieve a paginated list of tickets for a workspace with multi-attribute filtering.

    Always excludes soft-deleted tickets (`deleted_at IS NULL`) and enforces
    strict tenant isolation (`workspace_id == workspace_id`). Orders records
    in stable newest-first order (`created_at DESC, id DESC`).

    Args:
        db: Active asynchronous SQLAlchemy database session.
        workspace_id: UUID of the target tenant workspace.
        status: Optional filter by TicketStatus enum or string value.
        priority: Optional filter by TicketPriority enum or string value.
        category: Optional filter by TicketCategory enum or string value.
        channel: Optional filter by CommunicationChannel enum or string value.
        customer_id: Optional filter by Customer UUID.
        assigned_agent_id: Optional filter by assigned User UUID.
        search: Optional case-insensitive substring search across subject and display_id.
        limit: Number of records to return (bounded between 1 and 100, default: 50).
        offset: Number of records to skip (non-negative, default: 0).

    Returns:
        A tuple of `(tickets, total_count)` matching the specified filter criteria.
    """
    conditions: list[Any] = [
        Ticket.workspace_id == workspace_id,
        Ticket.deleted_at.is_(None),
    ]

    if status is not None:
        status_val = (
            status.value
            if isinstance(status, TicketStatus)
            else str(status).strip().lower()
        )
        conditions.append(Ticket.status == status_val)

    if priority is not None:
        priority_val = (
            priority.value
            if isinstance(priority, TicketPriority)
            else str(priority).strip().lower()
        )
        conditions.append(Ticket.priority == priority_val)

    if category is not None:
        category_val = (
            category.value
            if isinstance(category, TicketCategory)
            else str(category).strip().lower()
        )
        conditions.append(Ticket.category == category_val)

    if channel is not None:
        channel_val = (
            channel.value
            if isinstance(channel, CommunicationChannel)
            else str(channel).strip().lower()
        )
        conditions.append(Ticket.channel == channel_val)

    if customer_id is not None:
        conditions.append(Ticket.customer_id == customer_id)

    if assigned_agent_id is not None:
        conditions.append(Ticket.assigned_agent_id == assigned_agent_id)

    if search is not None:
        clean_search = search.strip()
        if clean_search:
            search_pattern = f"%{clean_search}%"
            conditions.append(
                or_(
                    Ticket.subject.ilike(search_pattern),
                    Ticket.display_id.ilike(search_pattern),
                )
            )

    # Calculate total matching count
    count_stmt = select(func.count(Ticket.id)).where(*conditions)
    total_count = (await db.execute(count_stmt)).scalar() or 0

    # Apply pagination bounds
    effective_limit = max(1, min(limit, MAX_PAGE_LIMIT))
    effective_offset = max(0, offset)

    # Fetch ordered records with eager-loaded contextual relations
    fetch_stmt = (
        select(Ticket)
        .where(*conditions)
        .options(
            selectinload(Ticket.customer),
            selectinload(Ticket.order).selectinload(Order.items),
            selectinload(Ticket.assigned_agent),
        )
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
        .limit(effective_limit)
        .offset(effective_offset)
    )
    result = await db.execute(fetch_stmt)
    tickets = list(result.scalars().all())

    return tickets, total_count


async def get_ticket(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    ticket_id: uuid.UUID,
    load_messages: bool = False,
    can_read_internal: bool = False,
) -> Ticket:
    """Fetch an active ticket by UUID within the specified workspace.

    Guarantees tenant isolation: returns a consistent `TicketNotFoundError` if the
    ticket does not exist, belongs to another tenant workspace, or has been soft-deleted.

    Args:
        db: Active asynchronous SQLAlchemy database session.
        workspace_id: UUID of the target tenant workspace.
        ticket_id: Unique UUID of the requested ticket.
        load_messages: Whether to explicitly load associated ticket messages.
        can_read_internal: Whether internal messages are included when loading messages.

    Returns:
        The matching Ticket model instance.

    Raises:
        TicketNotFoundError: If the ticket is not found in the workspace or is soft-deleted.
    """
    stmt = (
        select(Ticket)
        .where(
            Ticket.id == ticket_id,
            Ticket.workspace_id == workspace_id,
            Ticket.deleted_at.is_(None),
        )
        .options(
            selectinload(Ticket.customer),
            selectinload(Ticket.order).selectinload(Order.items),
            selectinload(Ticket.assigned_agent),
        )
    )

    if load_messages:
        if can_read_internal:
            stmt = stmt.options(selectinload(Ticket.messages))
        else:
            stmt = stmt.options(
                selectinload(Ticket.messages),
                with_loader_criteria(
                    TicketMessage,
                    TicketMessage.visibility == MessageVisibility.PUBLIC,
                    include_aliases=True,
                ),
            )

    result = await db.execute(stmt)
    ticket = result.scalar_one_or_none()

    if ticket is None:
        raise TicketNotFoundError(f"Ticket '{ticket_id}' not found in workspace.")

    if load_messages and hasattr(ticket, "messages"):
        ticket.messages.sort(key=lambda m: (m.created_at, m.id))

    return ticket


async def create_ticket(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    request: TicketCreateRequest | None = None,
    customer_id: uuid.UUID | None = None,
    subject: str | None = None,
    category: TicketCategory | str | None = None,
    sla_deadline: datetime | None = None,
    order_id: uuid.UUID | None = None,
    priority: TicketPriority | str = TicketPriority.NORMAL,
    channel: CommunicationChannel | str = CommunicationChannel.EMAIL,
) -> Ticket:
    """Create and persist a new customer support ticket in a tenant workspace.

    PostgreSQL Concurrency Requirement:
    The caller must invoke this function inside an active database transaction.
    This function acquires a pessimistic row-level lock (`SELECT ... FOR UPDATE`)
    on the target active `Workspace` row before computing the next sequential display
    identifier. This serializes ticket creation per workspace, preventing duplicate
    display IDs and unique constraint collisions across concurrent requests.

    Validation rules:
    - Target workspace must exist and not be soft-deleted.
    - Customer must exist, belong to the target workspace, and not be soft-deleted.
    - If `order_id` is supplied, the order must exist, belong to the target workspace,
      and belong to the specified customer.
    - Status is initialized to `TicketStatus.OPEN`.
    - Flushes changes to verify constraints but does not commit.

    Args:
        db: Active asynchronous SQLAlchemy database session.
        workspace_id: UUID of the target tenant workspace.
        request: Optional Pydantic TicketCreateRequest providing input fields.
        customer_id: Customer UUID (if request not provided).
        subject: Ticket subject line (if request not provided).
        category: E-commerce category (if request not provided).
        sla_deadline: Timezone-aware SLA deadline (if request not provided).
        order_id: Optional associated order UUID.
        priority: Urgency priority (default: NORMAL).
        channel: Intake channel (default: EMAIL).

    Returns:
        The newly created and flushed Ticket model instance.

    Raises:
        WorkspaceNotFoundError: If workspace does not exist or is soft-deleted.
        CustomerNotFoundError: If customer does not exist in workspace or is soft-deleted.
        OrderNotFoundError: If order does not exist or does not match workspace/customer.
        TicketConflictError: On concurrency collision or unique constraint violation.
        ValueError: If mandatory parameters are missing or invalid.
    """
    if request is not None:
        eff_customer_id = request.customer_id
        eff_order_id = request.order_id
        eff_subject = request.subject
        eff_priority = request.priority
        eff_category = request.category
        eff_channel = request.channel
        eff_sla_deadline = request.sla_deadline
    else:
        if customer_id is None:
            raise ValueError("customer_id is required to create a ticket.")
        if not subject or not subject.strip():
            raise ValueError("subject is required to create a ticket.")
        if category is None:
            raise ValueError("category is required to create a ticket.")
        if sla_deadline is None:
            raise ValueError("sla_deadline is required to create a ticket.")
        eff_customer_id = customer_id
        eff_order_id = order_id
        eff_subject = subject.strip()
        eff_priority = priority
        eff_category = category
        eff_channel = channel
        eff_sla_deadline = sla_deadline

    # 1. Acquire per-workspace pessimistic lock to serialize display ID generation
    ws_stmt = (
        select(Workspace)
        .where(
            Workspace.id == workspace_id,
            Workspace.deleted_at.is_(None),
        )
        .with_for_update()
    )
    workspace = (await db.execute(ws_stmt)).scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(
            f"Workspace '{workspace_id}' not found or inactive."
        )

    # 2. Validate Customer exists, is active, and belongs to this workspace
    cust_stmt = select(Customer).where(
        Customer.id == eff_customer_id,
        Customer.workspace_id == workspace_id,
        Customer.deleted_at.is_(None),
    )
    customer = (await db.execute(cust_stmt)).scalar_one_or_none()
    if customer is None:
        raise CustomerNotFoundError("Customer not found in workspace.")

    # 3. Validate Order if supplied: must belong to same workspace and customer
    if eff_order_id is not None:
        order_stmt = select(Order).where(
            Order.id == eff_order_id,
            Order.workspace_id == workspace_id,
            Order.customer_id == eff_customer_id,
        )
        order = (await db.execute(order_stmt)).scalar_one_or_none()
        if order is None:
            raise OrderNotFoundError("Order not found or does not belong to customer.")

    # 4. Compute next display ID considering ALL tickets in this workspace (including soft-deleted)
    display_ids_stmt = select(Ticket.display_id).where(
        Ticket.workspace_id == workspace_id
    )
    existing_display_ids = set((await db.execute(display_ids_stmt)).scalars().all())

    max_sequence = BASE_DISPLAY_NUMBER
    for did in existing_display_ids:
        match = re.search(r"(\d+)$", did)
        if match:
            num = int(match.group(1))
            max_sequence = max(max_sequence, num)

    next_sequence = max(
        max_sequence + 1, BASE_DISPLAY_NUMBER + len(existing_display_ids) + 1
    )
    candidate_display_id = f"TKT-{next_sequence}"
    while candidate_display_id in existing_display_ids:
        next_sequence += 1
        candidate_display_id = f"TKT-{next_sequence}"

    # 5. Normalize enum values
    priority_str = (
        eff_priority.value
        if isinstance(eff_priority, TicketPriority)
        else str(eff_priority).strip().lower()
    )
    category_str = (
        eff_category.value
        if isinstance(eff_category, TicketCategory)
        else str(eff_category).strip().lower()
    )
    channel_str = (
        eff_channel.value
        if isinstance(eff_channel, CommunicationChannel)
        else str(eff_channel).strip().lower()
    )

    ticket = Ticket(
        workspace_id=workspace_id,
        customer_id=eff_customer_id,
        order_id=eff_order_id,
        assigned_agent_id=None,
        display_id=candidate_display_id,
        subject=eff_subject,
        status=TicketStatus.OPEN,
        priority=priority_str,
        category=category_str,
        channel=channel_str,
        sla_deadline=eff_sla_deadline,
    )
    db.add(ticket)

    try:
        await db.flush()
    except IntegrityError as exc:
        raise TicketConflictError(
            "Failed to create ticket due to unique constraint or concurrency conflict."
        ) from exc

    logger.info(
        "Created ticket id=%s display_id=%s in workspace_id=%s",
        ticket.id,
        ticket.display_id,
        workspace_id,
    )
    return ticket


async def update_ticket(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    ticket_id: uuid.UUID,
    request: TicketUpdateRequest,
) -> Ticket:
    """Apply partial updates to an active ticket in the specified workspace.

    Respects Pydantic `model_fields_set` semantics:
    - Omitted fields are not altered.
    - Explicit `None` is allowed for nullable relations (`order_id`, `assigned_agent_id`)
      to clear existing associations.
    - Setting `order_id` validates that the new order exists, belongs to the same
      workspace, and belongs to the ticket's customer.
    - Setting `assigned_agent_id` validates that the target User exists, is active,
      not soft-deleted, and possesses an ACTIVE `WorkspaceMembership` in this workspace
      with an eligible role (`AGENT`, `ADMIN`, or `OWNER`).
      Rejects VIEWER, invited, suspended, inactive, or cross-workspace users.
    - Flushes pending updates to verify constraints but does not commit.

    Args:
        db: Active asynchronous SQLAlchemy database session.
        workspace_id: UUID of the target tenant workspace.
        ticket_id: UUID of the target ticket to update.
        request: Validated TicketUpdateRequest containing supplied update fields.

    Returns:
        The updated and flushed Ticket model instance.

    Raises:
        TicketNotFoundError: If ticket does not exist in workspace or is soft-deleted.
        OrderNotFoundError: If updated order is invalid or belongs to another customer.
        InvalidAssignmentError: If assigned agent does not meet membership or role requirements.
        TicketConflictError: On database constraint or concurrency error.
    """
    stmt = select(Ticket).where(
        Ticket.id == ticket_id,
        Ticket.workspace_id == workspace_id,
        Ticket.deleted_at.is_(None),
    )
    ticket = (await db.execute(stmt)).scalar_one_or_none()
    if ticket is None:
        raise TicketNotFoundError(f"Ticket '{ticket_id}' not found in workspace.")

    fields_set = request.model_fields_set

    if "subject" in fields_set and request.subject is not None:
        ticket.subject = request.subject

    if "status" in fields_set and request.status is not None:
        ticket.status = (
            request.status.value
            if isinstance(request.status, TicketStatus)
            else str(request.status).strip().lower()
        )

    if "priority" in fields_set and request.priority is not None:
        ticket.priority = (
            request.priority.value
            if isinstance(request.priority, TicketPriority)
            else str(request.priority).strip().lower()
        )

    if "category" in fields_set and request.category is not None:
        ticket.category = (
            request.category.value
            if isinstance(request.category, TicketCategory)
            else str(request.category).strip().lower()
        )

    if "channel" in fields_set and request.channel is not None:
        ticket.channel = (
            request.channel.value
            if isinstance(request.channel, CommunicationChannel)
            else str(request.channel).strip().lower()
        )

    if "sla_deadline" in fields_set and request.sla_deadline is not None:
        ticket.sla_deadline = request.sla_deadline

    # Handle order association / dissociation
    if "order_id" in fields_set:
        if request.order_id is None:
            ticket.order_id = None
        else:
            order_stmt = select(Order).where(
                Order.id == request.order_id,
                Order.workspace_id == workspace_id,
                Order.customer_id == ticket.customer_id,
            )
            order = (await db.execute(order_stmt)).scalar_one_or_none()
            if order is None:
                raise OrderNotFoundError(
                    "Order not found or does not belong to customer."
                )
            ticket.order_id = request.order_id

    # Handle agent assignment / unassignment
    if "assigned_agent_id" in fields_set:
        if request.assigned_agent_id is None:
            ticket.assigned_agent_id = None
        else:
            agent_stmt = (
                select(User)
                .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
                .where(
                    User.id == request.assigned_agent_id,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.status == MembershipStatus.ACTIVE,
                    WorkspaceMembership.role.in_(
                        [r.value for r in ELIGIBLE_STAFF_ROLES]
                    ),
                )
            )
            agent_user = (await db.execute(agent_stmt)).scalar_one_or_none()
            if agent_user is None:
                raise InvalidAssignmentError(
                    "Assigned agent must be an active user with an active agent, admin, or owner role in this workspace."
                )
            ticket.assigned_agent_id = request.assigned_agent_id

    try:
        await db.flush()
    except IntegrityError as exc:
        raise TicketConflictError(
            "Failed to update ticket due to database constraint violation."
        ) from exc

    logger.info("Updated ticket id=%s in workspace_id=%s", ticket.id, workspace_id)
    return ticket


async def list_messages(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    ticket_id: uuid.UUID,
    can_read_internal: bool = False,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> tuple[list[TicketMessage], int]:
    """Retrieve chronologically ordered messages for an active ticket.

    Internal messages are included if and only if `can_read_internal=True` is explicitly
    provided by the trusted calling layer (e.g., verified agent/staff endpoint dependency).
    Never infers internal read permission from client input.

    Args:
        db: Active asynchronous SQLAlchemy database session.
        workspace_id: UUID of the target tenant workspace.
        ticket_id: UUID of the parent ticket.
        can_read_internal: Trusted flag indicating if internal staff messages are exposed.
        limit: Number of records to return (bounded between 1 and 100, default: 50).
        offset: Number of records to skip (non-negative, default: 0).

    Returns:
        A tuple of `(messages, total_count)` ordered chronologically (`created_at ASC, id ASC`).

    Raises:
        TicketNotFoundError: If ticket does not exist in workspace or is soft-deleted.
    """
    ticket_stmt = select(Ticket.id).where(
        Ticket.id == ticket_id,
        Ticket.workspace_id == workspace_id,
        Ticket.deleted_at.is_(None),
    )
    if (await db.execute(ticket_stmt)).scalar_one_or_none() is None:
        raise TicketNotFoundError(f"Ticket '{ticket_id}' not found in workspace.")

    conditions: list[Any] = [
        TicketMessage.workspace_id == workspace_id,
        TicketMessage.ticket_id == ticket_id,
    ]

    if not can_read_internal:
        conditions.append(TicketMessage.visibility == MessageVisibility.PUBLIC)

    count_stmt = select(func.count(TicketMessage.id)).where(*conditions)
    total_count = (await db.execute(count_stmt)).scalar() or 0

    effective_limit = max(1, min(limit, MAX_PAGE_LIMIT))
    effective_offset = max(0, offset)

    fetch_stmt = (
        select(TicketMessage)
        .where(*conditions)
        .order_by(TicketMessage.created_at.asc(), TicketMessage.id.asc())
        .limit(effective_limit)
        .offset(effective_offset)
    )
    result = await db.execute(fetch_stmt)
    messages = list(result.scalars().all())

    return messages, total_count


async def create_message(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    ticket_id: uuid.UUID,
    author_type: MessageAuthorType | str,
    content: str,
    visibility: MessageVisibility | str = MessageVisibility.PUBLIC,
    caller_user: User | None = None,
    caller_user_id: uuid.UUID | None = None,
    caller_customer_id: uuid.UUID | None = None,
    can_write_internal: bool = False,
    request: TicketMessageCreateRequest | None = None,
) -> TicketMessage:
    """Append a new conversation message to an active ticket thread.

    Author identity is derived strictly from trusted caller arguments:
    - `AGENT`: requires an authenticated active `User` possessing an ACTIVE `WorkspaceMembership`
      with an eligible staff role (`AGENT`, `ADMIN`, `OWNER`). Author name is derived from `User.full_name`.
    - `CUSTOMER`: verifies that `caller_customer_id` matches the ticket's associated `customer_id`,
      and that the customer exists and is not soft-deleted. Author name is derived from `Customer.full_name`.
    - `SYSTEM`: uses the fixed server-generated author label `SupportFlow System` and sets both
      foreign key IDs to None.

    Visibility enforcement:
    - Internal messages require `can_write_internal=True`.
    - Customer messages are strictly forbidden from having internal visibility.
    - Flushes pending changes to verify check constraints but does not commit.

    Args:
        db: Active asynchronous SQLAlchemy database session.
        workspace_id: UUID of the target tenant workspace.
        ticket_id: UUID of the parent ticket.
        author_type: MessageAuthorType enum or string ("customer", "agent", "system").
        content: Text content of the message (1 to 20,000 characters).
        visibility: MessageVisibility enum or string ("public", "internal").
        caller_user: Optional authenticated User model for agent messages.
        caller_user_id: Optional authenticated User UUID for agent messages.
        caller_customer_id: Optional Customer UUID for customer messages.
        can_write_internal: Trusted caller permission to author internal notes.
        request: Optional TicketMessageCreateRequest providing content and visibility.

    Returns:
        The newly created and flushed TicketMessage model instance.

    Raises:
        TicketNotFoundError: If ticket does not exist in workspace or is soft-deleted.
        InvalidAuthorError: If author identity fails validation or role eligibility checks.
        InvalidVisibilityError: If caller lacks internal permission or customer attempts internal post.
        TicketConflictError: On database constraint violation.
        ValueError: If message content is invalid.
    """
    if request is not None:
        eff_content = request.content
        eff_visibility = request.visibility
    else:
        if not content or not content.strip():
            raise ValueError("Message content cannot be empty or whitespace.")
        eff_content = content.strip()
        eff_visibility = visibility

    author_type_str = (
        author_type.value
        if isinstance(author_type, MessageAuthorType)
        else str(author_type).strip().lower()
    )
    visibility_str = (
        eff_visibility.value
        if isinstance(eff_visibility, MessageVisibility)
        else str(eff_visibility).strip().lower()
    )

    # Validate ticket exists and is active
    ticket_stmt = select(Ticket).where(
        Ticket.id == ticket_id,
        Ticket.workspace_id == workspace_id,
        Ticket.deleted_at.is_(None),
    )
    ticket = (await db.execute(ticket_stmt)).scalar_one_or_none()
    if ticket is None:
        raise TicketNotFoundError(f"Ticket '{ticket_id}' not found in workspace.")

    # Enforce visibility rules
    if visibility_str == MessageVisibility.INTERNAL:
        if not can_write_internal:
            raise InvalidVisibilityError(
                "Caller is not authorized to create internal messages."
            )
        if author_type_str == MessageAuthorType.CUSTOMER:
            raise InvalidVisibilityError(
                "Customer messages cannot have internal visibility."
            )

    # Derive and validate author identity
    author_customer_id: uuid.UUID | None = None
    author_user_id: uuid.UUID | None = None
    author_name: str
    author_avatar: str | None = None

    if author_type_str == MessageAuthorType.AGENT:
        resolved_user_id = caller_user_id or (caller_user.id if caller_user else None)
        if resolved_user_id is None:
            raise InvalidAuthorError(
                "Agent messages require an authenticated caller user."
            )

        agent_stmt = (
            select(User)
            .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
            .where(
                User.id == resolved_user_id,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.status == MembershipStatus.ACTIVE,
                WorkspaceMembership.role.in_([r.value for r in ELIGIBLE_STAFF_ROLES]),
            )
        )
        agent_user = (await db.execute(agent_stmt)).scalar_one_or_none()
        if agent_user is None:
            raise InvalidAuthorError(
                "Agent author must be an active workspace member with an agent, admin, or owner role."
            )

        author_name = agent_user.full_name
        author_user_id = agent_user.id

    elif author_type_str == MessageAuthorType.CUSTOMER:
        if caller_customer_id is None:
            raise InvalidAuthorError(
                "Customer messages require a verified caller_customer_id."
            )
        if caller_customer_id != ticket.customer_id:
            raise InvalidAuthorError(
                "Customer author is not authorized for this ticket."
            )

        cust_stmt = select(Customer).where(
            Customer.id == caller_customer_id,
            Customer.workspace_id == workspace_id,
            Customer.deleted_at.is_(None),
        )
        customer = (await db.execute(cust_stmt)).scalar_one_or_none()
        if customer is None:
            raise InvalidAuthorError("Customer not found or inactive in workspace.")

        author_name = customer.full_name
        author_customer_id = customer.id

    elif author_type_str == MessageAuthorType.SYSTEM:
        author_name = SYSTEM_AUTHOR_NAME

    else:
        raise InvalidAuthorError(f"Unknown message author type: '{author_type_str}'")

    message = TicketMessage(
        workspace_id=workspace_id,
        ticket_id=ticket.id,
        author_type=author_type_str,
        visibility=visibility_str,
        author_name=author_name,
        author_avatar=author_avatar,
        author_customer_id=author_customer_id,
        author_user_id=author_user_id,
        content=eff_content,
    )
    db.add(message)

    try:
        await db.flush()
    except IntegrityError as exc:
        raise TicketConflictError(
            "Failed to append message due to database constraint violation."
        ) from exc

    logger.info(
        "Created ticket message id=%s on ticket_id=%s in workspace_id=%s",
        message.id,
        ticket.id,
        workspace_id,
    )
    return message


__all__ = [
    "BASE_DISPLAY_NUMBER",
    "DEFAULT_PAGE_LIMIT",
    "ELIGIBLE_STAFF_ROLES",
    "MAX_PAGE_LIMIT",
    "SYSTEM_AUTHOR_NAME",
    "CustomerNotFoundError",
    "InvalidAssignmentError",
    "InvalidAuthorError",
    "InvalidRelationError",
    "InvalidVisibilityError",
    "OrderNotFoundError",
    "TicketConflictError",
    "TicketNotFoundError",
    "TicketServiceError",
    "WorkspaceNotFoundError",
    "create_message",
    "create_ticket",
    "get_ticket",
    "list_messages",
    "list_tickets",
    "update_ticket",
]
