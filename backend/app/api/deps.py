"""SupportFlow API Dependencies.

Provides authentication and authorization dependencies for FastAPI endpoints,
including HTTP Bearer token extraction, user resolution, active account validation,
and email verification enforcement.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

import redis.asyncio as aioredis
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import WorkspacePermission, has_workspace_permission
from app.core.token import (
    TokenExpiredError,
    TokenInvalidError,
    verify_access_token,
)
from app.db.session import get_db_session
from app.models.membership import MembershipStatus, WorkspaceMembership
from app.models.platform_operator import (
    PlatformOperatorGrant,
    PlatformOperatorIdentity,
    PlatformOperatorPermission,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.security.oidc import (
    OIDCConfigurationError,
    OIDCDiscoveryError,
)
from app.security.oidc_tokens import OIDCTokenError

logger = logging.getLogger("supportflow.deps")

# HTTP Bearer scheme with auto_error=False to provide custom 401 and WWW-Authenticate headers
http_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="HTTPBearer",
    description="JWT Bearer token",
)


async def get_current_user(
    auth_credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(http_bearer)
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    """Extract and validate the JWT Bearer token, resolving the authenticated User.

    Args:
        auth_credentials: Extracted HTTP Bearer credentials (or None if missing).
        db: Scoped database session.

    Returns:
        The authenticated User model instance.

    Raises:
        HTTPException: 401 Unauthorized with WWW-Authenticate header if credentials
                       are missing, expired, invalid, malformed, or if the user
                       account does not exist or has been soft-deleted.
    """
    if (
        auth_credentials is None
        or not auth_credentials.credentials
        or not auth_credentials.credentials.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = auth_credentials.credentials.strip()

    try:
        payload = verify_access_token(token)
    except TokenExpiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except TokenInvalidError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    sub_raw = payload.get("sub")
    if not sub_raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = uuid.UUID(str(sub_raw))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    stmt = select(User).where(
        User.id == user_id,
        User.deleted_at.is_(None),
    )
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if user is None or user.deleted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


async def get_current_active_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Verify that the authenticated user account is active.

    Args:
        current_user: Authenticated user from get_current_user.

    Returns:
        The active User model instance.

    Raises:
        HTTPException: 403 Forbidden if the user account is inactive.
    """
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user account",
        )
    return current_user


async def get_current_verified_user(
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> User:
    """Verify that the authenticated user account has verified their email address.

    Args:
        current_user: Authenticated and active user from get_current_active_user.

    Returns:
        The active and verified User model instance.

    Raises:
        HTTPException: 403 Forbidden if email verification is pending.
    """
    if not current_user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email verification required",
        )
    return current_user


@dataclass(frozen=True)
class PlatformOperatorContext:
    """Authenticated SupportFlow platform operator."""

    identity: PlatformOperatorIdentity
    user: User
    claims: dict[str, Any]


@dataclass(frozen=True)
class WorkspaceContext:
    """Immutable context encapsulating an authenticated user's active workspace tenant."""

    workspace: Workspace
    membership: WorkspaceMembership
    user: User


async def get_current_workspace_context(
    workspace_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_verified_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkspaceContext:
    """Resolve and validate the workspace tenant context for the verified caller.

    Requirements:
    1. Extracts workspace_id as UUID from the path.
    2. Depends on get_current_verified_user (email verification mandatory).
    3. Scopes lookup to workspace_id and current_user.id.
    4. Excludes soft-deleted workspaces.
    5. Returns 404 for nonexistent, soft-deleted, or non-member requests without
       disclosing tenant existence.
    6. Returns 403 for invited or suspended memberships.
    7. Returns WorkspaceContext only for active memberships.

    Args:
        workspace_id: UUID of the target workspace from path parameter.
        current_user: Authenticated, active, and verified user.
        db: Scoped database session.

    Returns:
        WorkspaceContext with verified user, workspace, and active membership.

    Raises:
        HTTPException: 404 Not Found if workspace does not exist, is soft-deleted,
                       or if the user has no membership record.
        HTTPException: 403 Forbidden if membership is invited or suspended.
    """
    stmt = (
        select(WorkspaceMembership, Workspace)
        .join(Workspace, Workspace.id == WorkspaceMembership.workspace_id)
        .where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == current_user.id,
            Workspace.deleted_at.is_(None),
        )
    )
    result = await db.execute(stmt)
    row = result.first()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    membership, workspace = row[0], row[1]

    if workspace.deleted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    if membership.status == MembershipStatus.INVITED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invitation must be accepted before accessing workspace",
        )

    if membership.status == MembershipStatus.SUSPENDED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace membership is suspended",
        )

    if membership.status != MembershipStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace membership is not active",
        )

    return WorkspaceContext(
        workspace=workspace,
        membership=membership,
        user=current_user,
    )


def require_workspace_permission(
    permission: WorkspacePermission,
) -> Callable[..., WorkspaceContext]:
    """Dependency factory requiring a specific WorkspacePermission for endpoint access.

    Args:
        permission: The required WorkspacePermission.

    Returns:
        A FastAPI dependency function that validates the caller's active role possesses
        the required permission and returns the WorkspaceContext.

    Raises:
        HTTPException: 403 Forbidden if the caller lacks the required permission.
    """

    def permission_checker(
        context: Annotated[WorkspaceContext, Depends(get_current_workspace_context)],
    ) -> WorkspaceContext:
        if not has_workspace_permission(context.membership.role, permission):
            from app.core.audit import (
                AuditEventType,
                AuditOutcome,
                log_audit_event,
            )

            role_str = (
                context.membership.role.value
                if hasattr(context.membership.role, "value")
                else str(context.membership.role)
            )

            log_audit_event(
                AuditEventType.AUTHZ_PERMISSION_DENIED,
                AuditOutcome.DENIED,
                actor_id=context.user.id,
                workspace_id=context.workspace.id,
                reason_code="insufficient_permissions",
                metadata={
                    "role": role_str,
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient workspace permissions",
            )
        return context

    return permission_checker


def get_redis(request: Request) -> aioredis.Redis:
    """FastAPI dependency to retrieve shared Redis client from request app state or manager."""
    from app.core.redis import get_redis_client

    return get_redis_client(request)


__all__ = [
    "PlatformOperatorContext",
    "WorkspaceContext",
    "get_current_active_user",
    "get_current_platform_operator",
    "get_current_user",
    "get_current_verified_user",
    "get_current_workspace_context",
    "get_redis",
    "http_bearer",
    "require_platform_permission",
    "require_workspace_permission",
]


async def get_current_platform_operator(
    request: Request,
    auth_credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(http_bearer),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> PlatformOperatorContext:
    """Authenticate an Auth0 access token and resolve its platform operator."""

    if (
        auth_credentials is None
        or not auth_credentials.credentials
        or not auth_credentials.credentials.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    verifier = getattr(
        request.app.state,
        "platform_oidc_verifier",
        None,
    )

    if verifier is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Platform authentication is unavailable",
        )

    token = auth_credentials.credentials.strip()

    try:
        claims = await verifier.verify_access_token_profile(token)

    except OIDCTokenError as exc:
        logger.warning(
            "Platform token validation failed: %s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate platform credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    except (OIDCConfigurationError, OIDCDiscoveryError) as exc:
        logger.error(
            "Platform OIDC verification unavailable: %s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Platform authentication is temporarily unavailable",
        ) from exc

    issuer = claims.get("iss")
    subject = claims.get("sub")

    if (
        not isinstance(issuer, str)
        or not issuer
        or issuer != issuer.strip()
        or len(issuer) > 512
        or not isinstance(subject, str)
        or not subject
        or subject != subject.strip()
        or len(subject) > 255
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid platform identity claims",
            headers={"WWW-Authenticate": "Bearer"},
        )

    stmt = (
        select(PlatformOperatorIdentity, User)
        .join(
            User,
            User.id == PlatformOperatorIdentity.user_id,
        )
        .where(
            PlatformOperatorIdentity.issuer == issuer,
            PlatformOperatorIdentity.subject == subject,
        )
    )

    result = await db.execute(stmt)
    row = result.one_or_none()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform operator access is not provisioned",
        )

    identity, user = row

    if identity.disabled_at is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform operator identity is disabled",
        )

    if user.deleted_at is not None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform operator account is unavailable",
        )

    return PlatformOperatorContext(
        identity=identity,
        user=user,
        claims=claims,
    )


def require_platform_permission(
    permission: PlatformOperatorPermission,
) -> Callable[..., Awaitable[PlatformOperatorContext]]:
    """Require an active database grant for a platform permission."""

    async def permission_checker(
        context: Annotated[
            PlatformOperatorContext,
            Depends(get_current_platform_operator),
        ],
        db: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> PlatformOperatorContext:
        now = datetime.now(UTC)

        stmt = select(PlatformOperatorGrant).where(
            PlatformOperatorGrant.user_id == context.user.id,
            PlatformOperatorGrant.permission == permission.value,
            PlatformOperatorGrant.granted_at <= now,
            PlatformOperatorGrant.expires_at > now,
            PlatformOperatorGrant.revoked_at.is_(None),
        )

        result = await db.execute(stmt)
        grant = result.scalar_one_or_none()

        # Defensive validation in addition to the SQL filters.
        if (
            grant is None
            or grant.revoked_at is not None
            or grant.granted_at > now
            or grant.expires_at <= now
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient platform permissions",
            )

        return context

    return permission_checker
