"""SupportFlow Session and Refresh Token Management Service.

Handles secure session lifecycle: session creation, single-use refresh token rotation,
family-based token replay detection, revocation, and active session listing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings as default_settings
from app.core.token import (
    TokenExpiredError,
    TokenInvalidError,
    TokenReplayError,
    create_access_token,
    generate_refresh_token,
    hash_refresh_token,
)
from app.models.token import RefreshToken

logger = logging.getLogger("supportflow.session")


@dataclass(frozen=True)
class SessionTokenPair:
    """Pair of access and refresh tokens returned upon session creation or rotation."""

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int = 900
    family_id: uuid.UUID = uuid.UUID(int=0)


@dataclass(frozen=True)
class SessionInfo:
    """Public representation of an active session, omitting raw tokens and hashes."""

    id: uuid.UUID
    family_id: uuid.UUID
    user_id: uuid.UUID
    is_revoked: bool
    expires_at: datetime
    created_at: datetime
    updated_at: datetime
    user_agent: str | None
    ip_address: str | None


async def create_token_session(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_agent: str | None = None,
    ip_address: str | None = None,
    family_id: uuid.UUID | None = None,
    extra_claims: dict[str, Any] | None = None,
    settings_obj: Settings | None = None,
) -> SessionTokenPair:
    """Create a new authenticated token session for a user.

    Generates a cryptographically signed JWT access token and a high-entropy
    refresh token, persisting the SHA-256 hash of the refresh token to the database.

    Args:
        db: Active asynchronous database session.
        user_id: Unique UUID of the authenticated user.
        user_agent: Optional HTTP User-Agent string.
        ip_address: Optional client IP address.
        family_id: Optional existing family ID; generates a new UUID if not provided.
        extra_claims: Optional dictionary of additional claims for the access token.
        settings_obj: Optional Settings override; defaults to application settings.

    Returns:
        SessionTokenPair containing access and refresh tokens.
    """
    cfg = settings_obj or default_settings
    session_family_id = family_id or uuid.uuid4()

    # Generate raw refresh token and compute its SHA-256 storage hash
    raw_refresh = generate_refresh_token()
    token_hash = hash_refresh_token(raw_refresh)

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=cfg.REFRESH_TOKEN_EXPIRE_DAYS)

    clean_ua = user_agent[:512] if user_agent else None
    clean_ip = ip_address[:45] if ip_address else None

    token_record = RefreshToken(
        user_id=user_id,
        token_hash=token_hash,
        family_id=session_family_id,
        is_revoked=False,
        expires_at=expires_at,
        user_agent=clean_ua,
        ip_address=clean_ip,
    )
    db.add(token_record)
    await db.flush()

    access_token = create_access_token(
        user_id=user_id,
        extra_claims=extra_claims,
        settings_obj=cfg,
    )
    expires_in = int(cfg.ACCESS_TOKEN_EXPIRE_MINUTES * 60)

    return SessionTokenPair(
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="Bearer",
        expires_in=expires_in,
        family_id=session_family_id,
    )


async def rotate_refresh_token(
    db: AsyncSession,
    *,
    raw_refresh_token: str,
    user_agent: str | None = None,
    ip_address: str | None = None,
    extra_claims: dict[str, Any] | None = None,
    settings_obj: Settings | None = None,
) -> SessionTokenPair:
    """Rotate an existing single-use refresh token and issue a fresh token pair.

    Enforces single-use refresh tokens:
    - Atomically acquires a pessimistic row lock (`FOR UPDATE`) on the presented token.
    - If the token has already been revoked, detects replay attack and invalidates
      the entire session family immediately.
    - If the token has expired, marks it revoked and raises TokenExpiredError.
    - If valid, revokes the current token and inserts a replacement token with the
      same family_id in the same transaction.

    Transaction Semantics & Replay Invalidation Contract:
    When a replay attack is detected, this service revokes all tokens in the
    session family via `revoke_token_family()` and issues `await db.flush()` before
    raising `TokenReplayError`.
    The caller / transaction owner (such as future authentication API endpoints or
    request handlers) MUST commit the transaction when handling `TokenReplayError`
    so that the family-wide revocation is persisted to the database.
    Rolling back the transaction on `TokenReplayError` would discard the family revocation
    and leave other tokens in the compromised family active.
    Automatic commits are intentionally NOT performed inside this reusable service function
    to ensure the transaction boundary remains strictly controlled by the caller.

    Args:
        db: Active asynchronous database session.
        raw_refresh_token: The raw refresh token presented by the client.
        user_agent: Optional updated client User-Agent string.
        ip_address: Optional updated client IP address.
        extra_claims: Optional extra claims for the new access token.
        settings_obj: Optional Settings override.

    Returns:
        SessionTokenPair containing new access token and new single-use refresh token.

    Raises:
        TokenInvalidError: If token is malformed or not found.
        TokenReplayError: If token was already revoked (triggers family-wide revocation).
        TokenExpiredError: If token has expired.
    """
    if not raw_refresh_token or not isinstance(raw_refresh_token, str) or not raw_refresh_token.strip():
        raise TokenInvalidError("Refresh token must be a non-empty string.")

    cfg = settings_obj or default_settings
    token_hash = hash_refresh_token(raw_refresh_token)

    # Pessimistic row-level lock ensures atomic rotation and safe concurrency handling
    stmt = (
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    result = await db.execute(stmt)
    token_record = result.scalar_one_or_none()

    if token_record is None:
        raise TokenInvalidError("Invalid or unknown refresh token.")

    # Replay attack detection
    if token_record.is_revoked:
        logger.warning(
            "Security alert: Revoked refresh token reused for family_id=%s, user_id=%s. "
            "Invalidating entire token family.",
            token_record.family_id,
            token_record.user_id,
        )
        await revoke_token_family(db, family_id=token_record.family_id)
        await db.flush()
        raise TokenReplayError(
            "Refresh token has already been revoked. Entire token family invalidated."
        )

    # Expiry verification
    now = datetime.now(timezone.utc)
    if token_record.expires_at <= now:
        token_record.is_revoked = True
        await db.flush()
        raise TokenExpiredError("Refresh token has expired.")

    # Single-use revocation of current token
    token_record.is_revoked = True

    # Generate new replacement refresh token within same lineage family
    new_raw_refresh = generate_refresh_token()
    new_token_hash = hash_refresh_token(new_raw_refresh)
    new_expires_at = now + timedelta(days=cfg.REFRESH_TOKEN_EXPIRE_DAYS)

    clean_ua = (user_agent[:512] if user_agent else None) or token_record.user_agent
    clean_ip = (ip_address[:45] if ip_address else None) or token_record.ip_address

    new_token_record = RefreshToken(
        user_id=token_record.user_id,
        token_hash=new_token_hash,
        family_id=token_record.family_id,
        is_revoked=False,
        expires_at=new_expires_at,
        user_agent=clean_ua,
        ip_address=clean_ip,
    )
    db.add(new_token_record)
    await db.flush()

    new_access_token = create_access_token(
        user_id=token_record.user_id,
        extra_claims=extra_claims,
        settings_obj=cfg,
    )
    expires_in = int(cfg.ACCESS_TOKEN_EXPIRE_MINUTES * 60)

    return SessionTokenPair(
        access_token=new_access_token,
        refresh_token=new_raw_refresh,
        token_type="Bearer",
        expires_in=expires_in,
        family_id=token_record.family_id,
    )


async def revoke_token(
    db: AsyncSession,
    *,
    raw_refresh_token: str | None = None,
    token_hash: str | None = None,
    token_id: uuid.UUID | None = None,
) -> bool:
    """Revoke a specific refresh token by raw token, hash, or primary key.

    Args:
        db: Active asynchronous database session.
        raw_refresh_token: Raw token string to hash and revoke.
        token_hash: Pre-computed SHA-256 token hash.
        token_id: Primary key UUID of the RefreshToken record.

    Returns:
        True if token was found and marked revoked, False otherwise.

    Raises:
        ValueError: If none of raw_refresh_token, token_hash, or token_id are provided.
    """
    if raw_refresh_token is not None:
        target_hash = hash_refresh_token(raw_refresh_token)
        stmt = select(RefreshToken).where(RefreshToken.token_hash == target_hash)
    elif token_hash is not None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash.strip().lower())
    elif token_id is not None:
        stmt = select(RefreshToken).where(RefreshToken.id == token_id)
    else:
        raise ValueError("Must provide at least one of raw_refresh_token, token_hash, or token_id.")

    result = await db.execute(stmt)
    token_record = result.scalar_one_or_none()

    if token_record is None:
        return False

    if not token_record.is_revoked:
        token_record.is_revoked = True
        await db.flush()

    return True


async def revoke_token_family(
    db: AsyncSession,
    *,
    family_id: uuid.UUID,
) -> int:
    """Revoke all tokens belonging to a specific session family.

    Args:
        db: Active asynchronous database session.
        family_id: UUID of the session family to invalidate.

    Returns:
        Number of previously active tokens revoked.
    """
    stmt = (
        update(RefreshToken)
        .where(
            RefreshToken.family_id == family_id,
            RefreshToken.is_revoked.is_(False),
        )
        .values(is_revoked=True)
    )
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount


async def revoke_all_user_sessions(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
) -> int:
    """Revoke all active sessions and refresh tokens for a user (e.g., password reset).

    Args:
        db: Active asynchronous database session.
        user_id: UUID of the user whose sessions should be invalidated.

    Returns:
        Number of previously active tokens revoked.
    """
    stmt = (
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.is_revoked.is_(False),
        )
        .values(is_revoked=True)
    )
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount


async def list_active_sessions(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
) -> list[SessionInfo]:
    """Retrieve all non-revoked, unexpired sessions for a user.

    Does not reveal token hashes or raw secrets.

    Args:
        db: Active asynchronous database session.
        user_id: UUID of the user.

    Returns:
        List of SessionInfo instances representing active sessions.
    """
    now = datetime.now(timezone.utc)
    stmt = (
        select(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.is_revoked.is_(False),
            RefreshToken.expires_at > now,
        )
        .order_by(RefreshToken.created_at.desc())
    )
    result = await db.execute(stmt)
    records = result.scalars().all()

    return [
        SessionInfo(
            id=r.id,
            family_id=r.family_id,
            user_id=r.user_id,
            is_revoked=r.is_revoked,
            expires_at=r.expires_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
            user_agent=r.user_agent,
            ip_address=r.ip_address,
        )
        for r in records
    ]


async def cleanup_expired_tokens(
    db: AsyncSession,
    *,
    older_than: datetime | None = None,
) -> int:
    """Delete expired refresh tokens from the database to reclaim space.

    Replay-Detection Record Preservation:
    Revoked refresh-token records are strictly retained until their original
    expires_at timestamp. This guarantees that active replay detection remains
    enforceable if a revoked token is re-submitted before its intended expiration.
    Cleanup removes only records whose expires_at is at or before the requested cutoff.
    Once a token's expires_at has passed, it is no longer valid for rotation and
    can safely be purged.
    Only SHA-256 token hashes and family metadata are stored; raw tokens are never persisted.

    Args:
        db: Active asynchronous database session.
        older_than: Optional timestamp threshold; defaults to the current UTC time.

    Returns:
        Number of token records deleted.
    """
    cutoff = older_than or datetime.now(timezone.utc)
    stmt = delete(RefreshToken).where(RefreshToken.expires_at <= cutoff)
    result = await db.execute(stmt)
    await db.flush()
    return result.rowcount
