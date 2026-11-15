"""SupportFlow API Dependencies.

Provides authentication and authorization dependencies for FastAPI endpoints,
including HTTP Bearer token extraction, user resolution, active account validation,
and email verification enforcement.
"""

from __future__ import annotations

import logging
from typing import Annotated
import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.token import (
    TokenExpiredError,
    TokenInvalidError,
    verify_access_token,
)
from app.db.session import get_db_session
from app.models.user import User

logger = logging.getLogger("supportflow.deps")

# HTTP Bearer scheme with auto_error=False to provide custom 401 and WWW-Authenticate headers
http_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="HTTPBearer",
    description="JWT Bearer token",
)


async def get_current_user(
    auth_credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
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


__all__ = [
    "http_bearer",
    "get_current_user",
    "get_current_active_user",
    "get_current_verified_user",
]

