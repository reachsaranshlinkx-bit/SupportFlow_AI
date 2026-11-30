"""SupportFlow Workspace & Membership Management Endpoints.

Implements REST endpoints adhering to Phase 3 Milestone 5 specifications:
- POST   /workspaces: Workspace creation with auto-assigned active owner.
- GET    /workspaces/{workspace_id}: Workspace profile retrieval.
- PATCH  /workspaces/{workspace_id}: Workspace name and/or slug update.
- DELETE /workspaces/{workspace_id}: Soft-delete workspace (owner-only).
- GET    /workspaces/{workspace_id}/members: List workspace members.
- POST   /workspaces/{workspace_id}/invitations: Invite registered users.
- PATCH  /workspaces/{workspace_id}/members/{user_id}: Update member roles & serialized owner transfer.
- DELETE /workspaces/{workspace_id}/members/{user_id}: Remove member or self-leave.
- POST   /invitations/{membership_id}/accept: Accept pending invitation.
- POST   /invitations/{membership_id}/reject: Reject pending invitation.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import (
    WorkspaceContext,
    get_current_verified_user,
    get_current_workspace_context,
    get_redis,
    require_workspace_permission,
)
from app.core.audit import (
    AuditEventType,
    AuditOutcome,
    log_audit_event,
    mask_ip_address,
)
from app.core.permissions import WorkspacePermission, has_workspace_permission
from app.core.rate_limit import (
    RateLimiter,
    RateLimitExceededException,
    RateLimitPolicy,
    TrustedProxyResolver,
    hash_account_identifier,
)
from app.db.session import get_db_session
from app.models.knowledge import KnowledgeBase
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.auth import MessageResponse
from app.schemas.workspace import (
    MemberInviteRequest,
    MemberUpdateRoleRequest,
    WorkspaceCreateRequest,
    WorkspaceMemberListResponse,
    WorkspaceMemberResponse,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)

logger = logging.getLogger("supportflow.workspaces")

workspaces_router = APIRouter()
invitations_router = APIRouter()

proxy_resolver = TrustedProxyResolver()


def _get_role_str(role: Any) -> str:
    """Extract role string safely from WorkspaceRole or plain string."""
    return role.value if hasattr(role, "value") else str(role)


# Approved architecture value: 20 requests / 60s for invitations
workspace_invite_limiter = RateLimiter(
    policy=RateLimitPolicy(limit=20, window=60),
    namespace="workspace:invitations",
    proxy_resolver=proxy_resolver,
)

PG_UNIQUE_VIOLATION_CODE = "23505"


def is_pg_unique_violation(exc: IntegrityError, constraint_name: str) -> bool:
    """Check whether an IntegrityError represents a specific unique constraint violation.

    Inspects structured PostgreSQL diagnostics from SQLAlchemy / asyncpg / psycopg:
    - SQLSTATE must equal "23505" (UNIQUE_VIOLATION).
    - Constraint name must exactly match the expected constraint name.
    - Supports asyncpg orig.constraint_name, driver_exception, __cause__, and orig.diag.constraint_name.
    - Returns False if structured diagnostics are missing or do not match.
    """
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False

    diag = getattr(orig, "diag", None)
    driver_exc = getattr(orig, "driver_exception", None) or getattr(
        orig, "__cause__", None
    )
    if diag is None and driver_exc is not None:
        diag = getattr(driver_exc, "diag", None)

    # Extract SQLSTATE from driver diagnostics
    sqlstate = (
        getattr(orig, "sqlstate", None)
        or getattr(orig, "pgcode", None)
        or (getattr(diag, "sqlstate", None) if diag is not None else None)
        or (getattr(driver_exc, "sqlstate", None) if driver_exc is not None else None)
        or (getattr(driver_exc, "pgcode", None) if driver_exc is not None else None)
    )

    if sqlstate != PG_UNIQUE_VIOLATION_CODE:
        return False

    # Extract constraint name from driver diagnostics
    cname = (
        getattr(orig, "constraint_name", None)
        or (getattr(diag, "constraint_name", None) if diag is not None else None)
        or (
            getattr(driver_exc, "constraint_name", None)
            if driver_exc is not None
            else None
        )
    )

    return cname == constraint_name


# ---------------------------------------------------------------------------
# Workspace Endpoints
# ---------------------------------------------------------------------------


@workspaces_router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new workspace",
)
async def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: Annotated[User, Depends(get_current_verified_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceResponse:
    """Create a new workspace tenant with the caller assigned as active owner."""
    now = datetime.now(UTC)
    workspace = Workspace(
        name=payload.name,
        slug=payload.slug,
    )

    try:
        db.add(workspace)
        await db.flush()  # Populates workspace.id

        membership = WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=current_user.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
            joined_at=now,
        )
        db.add(membership)

        # Create the workspace's default Knowledge Base
        default_knowledge_base = KnowledgeBase(
            workspace_id=workspace.id,
            name="Default Knowledge Base",
            slug="default",
            description="Primary workspace knowledge base.",
            is_default=True,
        )
        db.add(default_knowledge_base)

        # Commit workspace, owner membership and default KB atomically
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_pg_unique_violation(exc, "uq_workspaces_lower_slug"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace slug already taken",
            ) from exc
        raise

    await db.refresh(workspace)
    return WorkspaceResponse.model_validate(workspace)


@workspaces_router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Retrieve workspace details",
)
async def get_workspace(
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.WORKSPACE_READ)),
    ],
) -> WorkspaceResponse:
    """Retrieve public profile details for a workspace."""
    return WorkspaceResponse.model_validate(context.workspace)


@workspaces_router.patch(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Update workspace details",
)
async def update_workspace(
    payload: WorkspaceUpdateRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.WORKSPACE_UPDATE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceResponse:
    """Update workspace name and/or slug."""
    workspace = context.workspace
    if payload.name is not None:
        workspace.name = payload.name
    if payload.slug is not None:
        workspace.slug = payload.slug

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_pg_unique_violation(exc, "uq_workspaces_lower_slug"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace slug already taken",
            ) from exc
        raise

    await db.refresh(workspace)
    return WorkspaceResponse.model_validate(workspace)


@workspaces_router.delete(
    "/{workspace_id}",
    response_model=MessageResponse,
    summary="Soft-delete a workspace",
)
async def delete_workspace(
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.WORKSPACE_DELETE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> MessageResponse:
    """Soft-delete a workspace. Only the Owner possesses WORKSPACE_DELETE."""
    workspace = context.workspace
    workspace.deleted_at = datetime.now(UTC)
    await db.commit()
    return MessageResponse(message="Workspace deleted successfully")


# ---------------------------------------------------------------------------
# Membership Management Endpoints
# ---------------------------------------------------------------------------


@workspaces_router.get(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberListResponse,
    summary="List workspace members",
)
async def list_workspace_members(
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.MEMBER_READ)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceMemberListResponse:
    """List all members of the workspace, including pending and suspended users."""
    stmt = (
        select(WorkspaceMembership)
        .where(WorkspaceMembership.workspace_id == context.workspace.id)
        .options(selectinload(WorkspaceMembership.user))
        .order_by(WorkspaceMembership.created_at.asc())
    )
    result = await db.execute(stmt)
    memberships = result.scalars().all()

    members_response = [WorkspaceMemberResponse.model_validate(m) for m in memberships]
    return WorkspaceMemberListResponse(
        members=members_response,
        total=len(members_response),
    )


@workspaces_router.post(
    "/{workspace_id}/invitations",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Invite a user to the workspace",
)
async def invite_workspace_member(
    payload: MemberInviteRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.MEMBER_INVITE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    redis_client: Annotated[aioredis.Redis, Depends(get_redis)],
    request: Request = None,
) -> WorkspaceMemberResponse:
    """Invite an existing registered user to join the workspace."""
    client_ip = proxy_resolver.resolve(request) if request is not None else "127.0.0.1"
    masked_ip = mask_ip_address(client_ip)

    # 1. Rate limiting check on workspace invitations
    res = await workspace_invite_limiter.check_ip(client_ip, redis_client=redis_client)
    if not res.allowed:
        log_audit_event(
            AuditEventType.RATE_LIMIT_EXCEEDED,
            AuditOutcome.RATE_LIMITED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            metadata={
                "scope": "workspace.invitations",
                "limit": res.limit,
                "window": workspace_invite_limiter.policy.window,
                "remaining": res.remaining,
                "retry_after": res.retry_after,
                "client_ip_masked": masked_ip,
            },
        )
        raise RateLimitExceededException(res)

    # 2. Role assignment permissions check
    if payload.role == WorkspaceRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot invite another user as workspace owner",
        )

    if (
        context.membership.role == WorkspaceRole.ADMIN
        and payload.role == WorkspaceRole.ADMIN
    ):
        log_audit_event(
            AuditEventType.AUTHZ_PERMISSION_DENIED,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="admin_hierarchy_restriction",
            metadata={
                "client_ip_masked": masked_ip,
                "role": _get_role_str(context.membership.role),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admins cannot invite users as administrator or owner",
        )

    # 3. Lookup existing registered, non-deleted user
    user_stmt = select(User).where(
        func.lower(User.email) == func.lower(payload.email),
        User.deleted_at.is_(None),
    )
    user_res = await db.execute(user_stmt)
    target_user = user_res.scalar_one_or_none()
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # 4. Check for existing membership (active, invited, or suspended)
    existing_stmt = select(WorkspaceMembership).where(
        WorkspaceMembership.workspace_id == context.workspace.id,
        WorkspaceMembership.user_id == target_user.id,
    )
    existing_res = await db.execute(existing_stmt)
    if existing_res.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member or has a pending invitation",
        )

    # 5. Insert new invited membership
    new_membership = WorkspaceMembership(
        workspace_id=context.workspace.id,
        user_id=target_user.id,
        role=payload.role,
        status=MembershipStatus.INVITED,
        invited_by_id=context.user.id,
        joined_at=None,
    )
    db.add(new_membership)

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if is_pg_unique_violation(exc, "uq_workspace_memberships_workspace_id_user_id"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User is already a member or has a pending invitation",
            ) from exc
        raise

    await db.refresh(new_membership)
    new_membership.user = target_user

    # 6. Audit successful invitation strictly after database commit
    target_email_hash = hash_account_identifier(target_user.email)
    log_audit_event(
        AuditEventType.WORKSPACE_MEMBER_INVITED,
        AuditOutcome.SUCCESS,
        actor_id=context.user.id,
        workspace_id=context.workspace.id,
        metadata={
            "client_ip_masked": masked_ip,
            "target_user_id": str(target_user.id),
            "target_identifier_hash": target_email_hash,
            "role": _get_role_str(payload.role),
        },
    )

    return WorkspaceMemberResponse.model_validate(new_membership)


@workspaces_router.patch(
    "/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberResponse,
    summary="Update a workspace member's role",
)
async def update_member_role(
    user_id: uuid.UUID,
    payload: MemberUpdateRoleRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(require_workspace_permission(WorkspacePermission.MEMBER_UPDATE_ROLE)),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    request: Request = None,
) -> WorkspaceMemberResponse:
    """Update a member's role or transfer workspace ownership."""
    client_ip = proxy_resolver.resolve(request) if request is not None else "127.0.0.1"
    masked_ip = mask_ip_address(client_ip)

    # 1. Prevent owner from directly demoting self without transferring ownership
    if (
        user_id == context.user.id
        and context.membership.role == WorkspaceRole.OWNER
        and payload.role != WorkspaceRole.OWNER
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace owner cannot demote themselves; ownership must be transferred to another member",
        )

    # 2. Resolve and validate target membership within the current workspace (Anti-IDOR)
    target_stmt = (
        select(WorkspaceMembership)
        .where(
            WorkspaceMembership.workspace_id == context.workspace.id,
            WorkspaceMembership.user_id == user_id,
        )
        .options(selectinload(WorkspaceMembership.user))
        .execution_options(populate_existing=True)
    )
    target_res = await db.execute(target_stmt)
    target_mem = target_res.scalar_one_or_none()
    if target_mem is None:
        log_audit_event(
            AuditEventType.AUTHZ_IDOR_ATTEMPT,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="member_not_found",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    # 3. Apply Admin caller restrictions before entering ownership transfer
    if context.membership.role == WorkspaceRole.ADMIN:
        # Admin cannot assign ADMIN or OWNER
        if payload.role in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
            log_audit_event(
                AuditEventType.AUTHZ_PERMISSION_DENIED,
                AuditOutcome.DENIED,
                actor_id=context.user.id,
                workspace_id=context.workspace.id,
                reason_code="admin_hierarchy_restriction",
                metadata={
                    "client_ip_masked": masked_ip,
                    "target_user_id": str(user_id),
                    "role": _get_role_str(context.membership.role),
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admins can only assign agent or viewer roles",
            )
        # Admin cannot modify existing Owner or Admin
        if target_mem.role in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
            log_audit_event(
                AuditEventType.AUTHZ_PERMISSION_DENIED,
                AuditOutcome.DENIED,
                actor_id=context.user.id,
                workspace_id=context.workspace.id,
                reason_code="admin_hierarchy_restriction",
                metadata={
                    "client_ip_masked": masked_ip,
                    "target_user_id": str(user_id),
                    "role": _get_role_str(context.membership.role),
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admins cannot modify administrators or the workspace owner",
            )

    # 4. Ownership transfer branch (Owner-only)
    if payload.role == WorkspaceRole.OWNER:
        if context.membership.role != WorkspaceRole.OWNER:
            log_audit_event(
                AuditEventType.AUTHZ_PERMISSION_DENIED,
                AuditOutcome.DENIED,
                actor_id=context.user.id,
                workspace_id=context.workspace.id,
                reason_code="owner_transfer_restriction",
                metadata={
                    "client_ip_masked": masked_ip,
                    "target_user_id": str(user_id),
                    "role": _get_role_str(context.membership.role),
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the workspace owner can transfer ownership",
            )
        if user_id == context.user.id:
            # Self-assigning owner is an idempotent no-op
            return WorkspaceMemberResponse.model_validate(target_mem)

        try:
            # Step 1: Lock parent workspace row
            ws_stmt = (
                select(Workspace)
                .where(
                    Workspace.id == context.workspace.id,
                    Workspace.deleted_at.is_(None),
                )
                .with_for_update()
            )
            ws_res = await db.execute(ws_stmt)
            locked_ws = ws_res.scalar_one_or_none()
            if locked_ws is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Workspace not found",
                )

            # Step 2: Lock current owner's membership with populate_existing=True
            owner_stmt = (
                select(WorkspaceMembership)
                .where(
                    WorkspaceMembership.workspace_id == context.workspace.id,
                    WorkspaceMembership.user_id == context.user.id,
                )
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            owner_res = await db.execute(owner_stmt)
            locked_owner_mem = owner_res.scalar_one_or_none()

            # Revalidate actor role after acquiring lock to prevent race condition
            # if caller was demoted while waiting for the lock
            if (
                locked_owner_mem is None
                or locked_owner_mem.role != WorkspaceRole.OWNER
                or locked_owner_mem.status != MembershipStatus.ACTIVE
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Caller is no longer the active workspace owner",
                )

            # Step 3: Lock target membership with populate_existing=True
            target_lock_stmt = (
                select(WorkspaceMembership)
                .where(
                    WorkspaceMembership.workspace_id == context.workspace.id,
                    WorkspaceMembership.user_id == user_id,
                )
                .options(selectinload(WorkspaceMembership.user))
                .execution_options(populate_existing=True)
                .with_for_update()
            )
            target_lock_res = await db.execute(target_lock_stmt)
            locked_target_mem = target_lock_res.scalar_one_or_none()
            if locked_target_mem is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Member not found",
                )

            # Step 4 & 5: Verify target belongs to workspace and is ACTIVE
            if locked_target_mem.status != MembershipStatus.ACTIVE:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Ownership can only be transferred to an active member",
                )

            if locked_target_mem.role == WorkspaceRole.OWNER:
                return WorkspaceMemberResponse.model_validate(locked_target_mem)

            # Step 6 & 7: Atomic swap - demote current owner first and flush so
            # PostgreSQL partial unique index uq_workspace_memberships_single_active_owner
            # is never violated regardless of row ordering during flush.
            locked_owner_mem.role = WorkspaceRole.ADMIN
            await db.flush()
            locked_target_mem.role = WorkspaceRole.OWNER

            # Step 8: Commit transaction
            await db.commit()
            await db.refresh(locked_target_mem)

            # Audit ownership transfer strictly after database commit
            log_audit_event(
                AuditEventType.WORKSPACE_OWNERSHIP_TRANSFERRED,
                AuditOutcome.SUCCESS,
                actor_id=context.user.id,
                workspace_id=context.workspace.id,
                metadata={
                    "client_ip_masked": masked_ip,
                    "target_user_id": str(user_id),
                    "role": WorkspaceRole.OWNER.value,
                    "previous_role": WorkspaceRole.ADMIN.value,
                },
            )

            return WorkspaceMemberResponse.model_validate(locked_target_mem)
        except Exception:
            await db.rollback()
            raise

    # 5. Standard role update branch (Admin, Agent, Viewer)
    target_lock_stmt = (
        select(WorkspaceMembership)
        .where(
            WorkspaceMembership.workspace_id == context.workspace.id,
            WorkspaceMembership.user_id == user_id,
        )
        .options(selectinload(WorkspaceMembership.user))
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    target_lock_res = await db.execute(target_lock_stmt)
    locked_target_mem = target_lock_res.scalar_one_or_none()
    if locked_target_mem is None:
        log_audit_event(
            AuditEventType.AUTHZ_IDOR_ATTEMPT,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="member_not_found",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    # Re-verify admin restrictions under lock if caller is Admin
    if context.membership.role == WorkspaceRole.ADMIN and locked_target_mem.role in (
        WorkspaceRole.OWNER,
        WorkspaceRole.ADMIN,
    ):
        log_audit_event(
            AuditEventType.AUTHZ_PERMISSION_DENIED,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="admin_hierarchy_restriction",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
                "role": _get_role_str(context.membership.role),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admins cannot modify administrators or the workspace owner",
        )

    previous_role = locked_target_mem.role
    locked_target_mem.role = payload.role
    await db.commit()
    await db.refresh(locked_target_mem)

    # Audit role change strictly after database commit
    log_audit_event(
        AuditEventType.WORKSPACE_MEMBER_ROLE_UPDATED,
        AuditOutcome.SUCCESS,
        actor_id=context.user.id,
        workspace_id=context.workspace.id,
        metadata={
            "client_ip_masked": masked_ip,
            "target_user_id": str(user_id),
            "role": _get_role_str(payload.role),
            "previous_role": _get_role_str(previous_role),
        },
    )

    return WorkspaceMemberResponse.model_validate(locked_target_mem)


@workspaces_router.delete(
    "/{workspace_id}/members/{user_id}",
    response_model=MessageResponse,
    summary="Remove a member or leave the workspace",
)
async def remove_workspace_member(
    user_id: uuid.UUID,
    context: Annotated[WorkspaceContext, Depends(get_current_workspace_context)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    request: Request = None,
) -> MessageResponse:
    """Remove a member from the workspace or allow an active member to self-leave."""
    client_ip = proxy_resolver.resolve(request) if request is not None else "127.0.0.1"
    masked_ip = mask_ip_address(client_ip)

    # 1. Branch: Self-Leave
    if user_id == context.user.id:
        if context.membership.role == WorkspaceRole.OWNER:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Workspace owner cannot leave without transferring ownership",
            )
        leaving_role = context.membership.role
        await db.delete(context.membership)
        await db.commit()

        log_audit_event(
            AuditEventType.WORKSPACE_MEMBER_REMOVED,
            AuditOutcome.SUCCESS,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="self_leave",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
                "role": _get_role_str(leaving_role),
            },
        )
        return MessageResponse(message="Successfully left workspace")

    # 2. Branch: Removing Another Member
    if not has_workspace_permission(
        context.membership.role, WorkspacePermission.MEMBER_REMOVE
    ):
        log_audit_event(
            AuditEventType.AUTHZ_PERMISSION_DENIED,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="insufficient_permissions",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
                "role": _get_role_str(context.membership.role),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient workspace permissions",
        )

    target_stmt = select(WorkspaceMembership).where(
        WorkspaceMembership.workspace_id == context.workspace.id,
        WorkspaceMembership.user_id == user_id,
    )
    target_res = await db.execute(target_stmt)
    target_mem = target_res.scalar_one_or_none()
    if target_mem is None:
        log_audit_event(
            AuditEventType.AUTHZ_IDOR_ATTEMPT,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="member_not_found",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found",
        )

    if context.membership.role == WorkspaceRole.ADMIN and target_mem.role in (
        WorkspaceRole.OWNER,
        WorkspaceRole.ADMIN,
    ):
        log_audit_event(
            AuditEventType.AUTHZ_PERMISSION_DENIED,
            AuditOutcome.DENIED,
            actor_id=context.user.id,
            workspace_id=context.workspace.id,
            reason_code="admin_hierarchy_restriction",
            metadata={
                "client_ip_masked": masked_ip,
                "target_user_id": str(user_id),
                "role": _get_role_str(context.membership.role),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admins cannot remove administrators or the workspace owner",
        )

    target_role = target_mem.role
    await db.delete(target_mem)
    await db.commit()

    log_audit_event(
        AuditEventType.WORKSPACE_MEMBER_REMOVED,
        AuditOutcome.SUCCESS,
        actor_id=context.user.id,
        workspace_id=context.workspace.id,
        reason_code="member_removed",
        metadata={
            "client_ip_masked": masked_ip,
            "target_user_id": str(user_id),
            "role": _get_role_str(target_role),
        },
    )
    return MessageResponse(message="Member removed from workspace successfully")


# ---------------------------------------------------------------------------
# Invitation Action Endpoints
# ---------------------------------------------------------------------------


@invitations_router.post(
    "/{membership_id}/accept",
    response_model=WorkspaceMemberResponse,
    summary="Accept a workspace invitation",
)
async def accept_invitation(
    membership_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_verified_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceMemberResponse:
    """Accept a pending workspace invitation for the authenticated user."""
    stmt = (
        select(WorkspaceMembership, Workspace)
        .join(Workspace, Workspace.id == WorkspaceMembership.workspace_id)
        .where(
            WorkspaceMembership.id == membership_id,
            WorkspaceMembership.user_id == current_user.id,
            Workspace.deleted_at.is_(None),
        )
        .options(selectinload(WorkspaceMembership.user))
    )
    res = await db.execute(stmt)
    row = res.first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    membership = row[0]
    if membership.status != MembershipStatus.INVITED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation is no longer pending",
        )

    membership.status = MembershipStatus.ACTIVE
    membership.joined_at = datetime.now(UTC)
    membership.user = current_user

    await db.commit()
    await db.refresh(membership)
    return WorkspaceMemberResponse.model_validate(membership)


@invitations_router.post(
    "/{membership_id}/reject",
    response_model=MessageResponse,
    summary="Reject a workspace invitation",
)
async def reject_invitation(
    membership_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_verified_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> MessageResponse:
    """Reject and delete a pending workspace invitation for the authenticated user."""
    stmt = select(WorkspaceMembership).where(
        WorkspaceMembership.id == membership_id,
        WorkspaceMembership.user_id == current_user.id,
    )
    res = await db.execute(stmt)
    membership = res.scalar_one_or_none()
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    if membership.status != MembershipStatus.INVITED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation is no longer pending",
        )

    await db.delete(membership)
    await db.commit()
    return MessageResponse(message="Invitation rejected successfully")


__all__ = [
    "PG_UNIQUE_VIOLATION_CODE",
    "invitations_router",
    "is_pg_unique_violation",
    "workspaces_router",
]
