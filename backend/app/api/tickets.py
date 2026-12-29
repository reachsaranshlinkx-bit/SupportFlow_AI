"""SupportFlow Customer Support Ticket & Message Management Endpoints.

Implements REST API endpoints for customer support ticket operations:
- GET   /workspaces/{workspace_id}/tickets: List and filter tickets.
- GET   /workspaces/{workspace_id}/tickets/{ticket_id}: Retrieve ticket details with messages.
- POST  /workspaces/{workspace_id}/tickets: Create a new support ticket.
- PATCH /workspaces/{workspace_id}/tickets/{ticket_id}: Update an existing support ticket.
- GET   /workspaces/{workspace_id}/tickets/{ticket_id}/messages: List ticket message thread.
- POST  /workspaces/{workspace_id}/tickets/{ticket_id}/messages: Add a message to the conversation.

All endpoints require verified user authentication and active workspace membership
with granular permissions enforced via `require_workspace_permission`.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceContext, require_workspace_permission
from app.core.permissions import WorkspacePermission, has_workspace_permission
from app.db.session import get_db_session
from app.models.ticket import (
    CommunicationChannel,
    MessageAuthorType,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from app.schemas.ticket import (
    TicketCreateRequest,
    TicketDetailResponse,
    TicketListResponse,
    TicketMessageCreateRequest,
    TicketMessageListResponse,
    TicketMessageResponse,
    TicketResponse,
    TicketUpdateRequest,
)
from app.services.ticket import (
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

logger = logging.getLogger("supportflow.tickets")

router = APIRouter()


# ---------------------------------------------------------------------------
# Error Translation Helper
# ---------------------------------------------------------------------------


def _map_service_exception(exc: Exception) -> HTTPException:
    """Translate domain exceptions into standardized FastAPI HTTPExceptions.

    Guarantees privacy-safe responses: does not disclose cross-tenant existence
    or internal implementation details.
    """
    if isinstance(exc, (TicketNotFoundError, WorkspaceNotFoundError)):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found",
        )
    if isinstance(exc, CustomerNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found in workspace",
        )
    if isinstance(exc, OrderNotFoundError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order not found or does not belong to customer",
        )
    if isinstance(exc, InvalidAssignmentError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Assigned agent must be an active workspace member with agent, admin, or owner role.",
        )
    if isinstance(exc, InvalidAuthorError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Author is not authorized to post this message.",
        )
    if isinstance(exc, InvalidVisibilityError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to set requested message visibility.",
        )
    if isinstance(exc, (TicketConflictError, IntegrityError)):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A conflict occurred while processing the ticket.",
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="An unexpected error occurred.",
    )


# ---------------------------------------------------------------------------
# 1. GET /{workspace_id}/tickets
# ---------------------------------------------------------------------------


@router.get(
    "/{workspace_id}/tickets",
    response_model=TicketListResponse,
    summary="List workspace support tickets",
    description="Retrieve a paginated queue of active support tickets with multi-criteria filtering.",
)
async def list_workspace_tickets(
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_READ)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    status_filter: Annotated[
        TicketStatus | None,
        Query(alias="status", description="Filter by lifecycle status"),
    ] = None,
    priority: Annotated[
        TicketPriority | None,
        Query(description="Filter by urgency priority"),
    ] = None,
    category: Annotated[
        TicketCategory | None,
        Query(description="Filter by inquiry category"),
    ] = None,
    channel: Annotated[
        CommunicationChannel | None,
        Query(description="Filter by communication channel"),
    ] = None,
    customer_id: Annotated[
        uuid.UUID | None,
        Query(description="Filter by customer UUID"),
    ] = None,
    assigned_agent_id: Annotated[
        uuid.UUID | None,
        Query(description="Filter by assigned agent user UUID"),
    ] = None,
    search: Annotated[
        str | None,
        Query(max_length=255, description="Search subject or display ID"),
    ] = None,
    limit: Annotated[
        int,
        Query(ge=1, le=100, description="Page limit (1 to 100)"),
    ] = 50,
    offset: Annotated[
        int,
        Query(ge=0, description="Page offset"),
    ] = 0,
) -> TicketListResponse:
    """Retrieve filtered tickets for the active tenant workspace."""
    tickets, total = await list_tickets(
        db,
        workspace_id=context.workspace.id,
        status=status_filter,
        priority=priority,
        category=category,
        channel=channel,
        customer_id=customer_id,
        assigned_agent_id=assigned_agent_id,
        search=search,
        limit=limit,
        offset=offset,
    )
    return TicketListResponse(
        items=[TicketResponse.model_validate(t) for t in tickets],
        total=total,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# 2. GET /{workspace_id}/tickets/{ticket_id}
# ---------------------------------------------------------------------------


@router.get(
    "/{workspace_id}/tickets/{ticket_id}",
    response_model=TicketDetailResponse,
    summary="Retrieve support ticket details",
    description="Fetch a support ticket by UUID including its conversation thread.",
)
async def get_workspace_ticket(
    ticket_id: uuid.UUID,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_READ)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TicketDetailResponse:
    """Retrieve ticket details with messages filtered by caller role."""
    can_read_internal = has_workspace_permission(
        context.membership.role, WorkspacePermission.TICKET_UPDATE
    )

    try:
        ticket = await get_ticket(
            db,
            workspace_id=context.workspace.id,
            ticket_id=ticket_id,
            load_messages=True,
            can_read_internal=can_read_internal,
        )
        return TicketDetailResponse.model_validate(ticket)
    except Exception as exc:
        raise _map_service_exception(exc) from exc


# ---------------------------------------------------------------------------
# 3. POST /{workspace_id}/tickets
# ---------------------------------------------------------------------------


@router.post(
    "/{workspace_id}/tickets",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new support ticket",
    description="Create and persist a new customer inquiry in the workspace queue.",
)
async def create_workspace_ticket(
    payload: TicketCreateRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_CREATE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TicketResponse:
    """Create a new support ticket and commit the transaction."""
    try:
        created = await create_ticket(
            db,
            workspace_id=context.workspace.id,
            request=payload,
        )
        loaded = await get_ticket(
            db,
            workspace_id=context.workspace.id,
            ticket_id=created.id,
        )
        response = TicketResponse.model_validate(loaded)
        await db.commit()
        return response
    except Exception as exc:
        await db.rollback()
        raise _map_service_exception(exc) from exc


# ---------------------------------------------------------------------------
# 4. PATCH /{workspace_id}/tickets/{ticket_id}
# ---------------------------------------------------------------------------


@router.patch(
    "/{workspace_id}/tickets/{ticket_id}",
    response_model=TicketResponse,
    summary="Update support ticket details",
    description="Apply partial updates to ticket status, priority, category, order, or assigned agent.",
)
async def update_workspace_ticket(
    ticket_id: uuid.UUID,
    payload: TicketUpdateRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_UPDATE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TicketResponse:
    """Update ticket fields and commit the transaction."""
    try:
        updated = await update_ticket(
            db,
            workspace_id=context.workspace.id,
            ticket_id=ticket_id,
            request=payload,
        )
        loaded = await get_ticket(
            db,
            workspace_id=context.workspace.id,
            ticket_id=updated.id,
        )
        response = TicketResponse.model_validate(loaded)
        await db.commit()
        return response
    except Exception as exc:
        await db.rollback()
        raise _map_service_exception(exc) from exc


# ---------------------------------------------------------------------------
# 5. GET /{workspace_id}/tickets/{ticket_id}/messages
# ---------------------------------------------------------------------------


@router.get(
    "/{workspace_id}/tickets/{ticket_id}/messages",
    response_model=TicketMessageListResponse,
    summary="List ticket conversation messages",
    description="Retrieve chronological messages for a ticket. Internal notes are visible only to staff.",
)
async def list_ticket_conversation_messages(
    ticket_id: uuid.UUID,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_READ)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[
        int,
        Query(ge=1, le=100, description="Page limit (1 to 100)"),
    ] = 50,
    offset: Annotated[
        int,
        Query(ge=0, description="Page offset"),
    ] = 0,
) -> TicketMessageListResponse:
    """Retrieve message thread for the specified ticket."""
    can_read_internal = has_workspace_permission(
        context.membership.role, WorkspacePermission.TICKET_UPDATE
    )

    try:
        messages, total = await list_messages(
            db,
            workspace_id=context.workspace.id,
            ticket_id=ticket_id,
            can_read_internal=can_read_internal,
            limit=limit,
            offset=offset,
        )
        return TicketMessageListResponse(
            items=[TicketMessageResponse.model_validate(m) for m in messages],
            total=total,
            limit=limit,
            offset=offset,
        )
    except Exception as exc:
        raise _map_service_exception(exc) from exc


# ---------------------------------------------------------------------------
# 6. POST /{workspace_id}/tickets/{ticket_id}/messages
# ---------------------------------------------------------------------------


@router.post(
    "/{workspace_id}/tickets/{ticket_id}/messages",
    response_model=TicketMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add message to ticket conversation",
    description="Append a public response or internal staff note to the conversation thread.",
)
async def create_ticket_message(
    ticket_id: uuid.UUID,
    payload: TicketMessageCreateRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.TICKET_UPDATE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TicketMessageResponse:
    """Append a message authored by the authenticated workspace user."""
    can_write_internal = has_workspace_permission(
        context.membership.role, WorkspacePermission.TICKET_UPDATE
    )

    try:
        message = await create_message(
            db,
            workspace_id=context.workspace.id,
            ticket_id=ticket_id,
            author_type=MessageAuthorType.AGENT,
            content=payload.content,
            visibility=payload.visibility,
            caller_user=context.user,
            can_write_internal=can_write_internal,
            request=payload,
        )
        await db.commit()
        await db.refresh(message)
        return TicketMessageResponse.model_validate(message)
    except Exception as exc:
        await db.rollback()
        raise _map_service_exception(exc) from exc


__all__ = ["router"]
