"""PostgreSQL integration tests for Session Management Service.

Tests real database persistence, pessimistic row locking, token rotation lineage,
replay attack detection, family revocation, and active session management.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.token import (
    TokenExpiredError,
    TokenInvalidError,
    TokenReplayError,
    hash_refresh_token,
    verify_access_token,
)
from app.models.token import RefreshToken
from app.models.user import User
from app.services.session import (
    cleanup_expired_tokens,
    create_token_session,
    list_active_sessions,
    revoke_all_user_sessions,
    revoke_token,
    revoke_token_family,
    rotate_refresh_token,
)

pytestmark = pytest.mark.integration


async def _create_test_user(db_session: AsyncSession, email_prefix: str = "user") -> User:
    """Helper to create and persist a test user in supportflow_test."""
    unique_email = f"{email_prefix}_{uuid.uuid4().hex[:8]}@supportflow.io"
    user = User(
        email=unique_email,
        full_name="Integration Test User",
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()
    return user


@pytest.mark.asyncio
async def test_create_token_session_success(db_session: AsyncSession):
    """Verify session creation persists SHA-256 hash and returns valid token pair."""
    user = await _create_test_user(db_session, "create_session")

    pair = await create_token_session(
        db_session,
        user_id=user.id,
        user_agent="Mozilla/5.0 TestBrowser",
        ip_address="192.168.1.50",
    )

    assert pair.token_type == "Bearer"
    assert pair.expires_in == 900
    assert isinstance(pair.family_id, uuid.UUID)
    assert len(pair.refresh_token) >= 42

    # Verify access token
    payload = verify_access_token(pair.access_token)
    assert payload["sub"] == str(user.id)
    assert payload["type"] == "access"

    # Verify database persistence
    expected_hash = hash_refresh_token(pair.refresh_token)
    stmt = select(RefreshToken).where(RefreshToken.token_hash == expected_hash)
    record = (await db_session.execute(stmt)).scalar_one()

    assert record.user_id == user.id
    assert record.family_id == pair.family_id
    assert record.is_revoked is False
    assert record.user_agent == "Mozilla/5.0 TestBrowser"
    assert record.ip_address == "192.168.1.50"
    assert record.expires_at > datetime.now(timezone.utc)
    # Ensure raw token was never stored in database
    assert record.token_hash != pair.refresh_token


@pytest.mark.asyncio
async def test_rotate_refresh_token_success(db_session: AsyncSession):
    """Verify refresh token rotation issues a new token pair and revokes the old one."""
    user = await _create_test_user(db_session, "rotate_success")

    pair1 = await create_token_session(
        db_session,
        user_id=user.id,
        user_agent="InitialBrowser",
        ip_address="10.0.0.1",
    )

    # Rotate token
    pair2 = await rotate_refresh_token(
        db_session,
        raw_refresh_token=pair1.refresh_token,
        user_agent="UpdatedBrowser",
        ip_address="10.0.0.2",
    )

    # Lineage must be preserved
    assert pair2.family_id == pair1.family_id
    assert pair2.refresh_token != pair1.refresh_token

    # Verify new access token
    payload2 = verify_access_token(pair2.access_token)
    assert payload2["sub"] == str(user.id)

    # Check database records
    hash1 = hash_refresh_token(pair1.refresh_token)
    hash2 = hash_refresh_token(pair2.refresh_token)

    rec1 = (await db_session.execute(select(RefreshToken).where(RefreshToken.token_hash == hash1))).scalar_one()
    rec2 = (await db_session.execute(select(RefreshToken).where(RefreshToken.token_hash == hash2))).scalar_one()

    # Old token must be revoked
    assert rec1.is_revoked is True
    # New token must be active
    assert rec2.is_revoked is False
    assert rec2.family_id == rec1.family_id
    assert rec2.user_agent == "UpdatedBrowser"
    assert rec2.ip_address == "10.0.0.2"


@pytest.mark.asyncio
async def test_replay_attack_revokes_entire_token_family(db_session: AsyncSession):
    """Verify reusing a revoked refresh token triggers family revocation (replay protection)."""
    user = await _create_test_user(db_session, "replay_attack")

    # Step 1: User logs in
    pair1 = await create_token_session(db_session, user_id=user.id)

    # Step 2: Legitimate rotation (pair1 revoked -> pair2 active)
    pair2 = await rotate_refresh_token(
        db_session,
        raw_refresh_token=pair1.refresh_token,
    )

    # Step 3: Legitimate rotation again (pair2 revoked -> pair3 active)
    pair3 = await rotate_refresh_token(
        db_session,
        raw_refresh_token=pair2.refresh_token,
    )

    # Verify pair3 is currently active
    hash3 = hash_refresh_token(pair3.refresh_token)
    rec3 = (await db_session.execute(select(RefreshToken).where(RefreshToken.token_hash == hash3))).scalar_one()
    assert rec3.is_revoked is False

    # Step 4: Attacker replays compromised pair1 (which was already rotated)
    with pytest.raises(TokenReplayError) as exc_info:
        await rotate_refresh_token(
            db_session,
            raw_refresh_token=pair1.refresh_token,
        )
    assert "Refresh token has already been revoked. Entire token family invalidated." in str(exc_info.value)

    # Step 5: Verify the entire family is now completely revoked
    stmt = select(RefreshToken).where(RefreshToken.family_id == pair1.family_id)
    all_family_tokens = (await db_session.execute(stmt)).scalars().all()

    assert len(all_family_tokens) == 3
    assert all(t.is_revoked is True for t in all_family_tokens)

    # Step 6: Even legitimate pair3 is now invalid and cannot be refreshed
    with pytest.raises(TokenReplayError):
        await rotate_refresh_token(
            db_session,
            raw_refresh_token=pair3.refresh_token,
        )


@pytest.mark.asyncio
async def test_rotate_expired_refresh_token_rejected(db_session: AsyncSession):
    """Verify expired refresh token cannot be rotated and is marked revoked."""
    user = await _create_test_user(db_session, "expired_token")

    pair = await create_token_session(db_session, user_id=user.id)
    token_hash = hash_refresh_token(pair.refresh_token)

    # Manually backdate the expiration timestamp to the past
    past_time = datetime.now(timezone.utc) - timedelta(days=2)
    await db_session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .values(expires_at=past_time)
    )
    await db_session.flush()

    with pytest.raises(TokenExpiredError) as exc_info:
        await rotate_refresh_token(
            db_session,
            raw_refresh_token=pair.refresh_token,
        )
    assert "Refresh token has expired." in str(exc_info.value)

    # Ensure token is now marked as revoked in database
    rec = (await db_session.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))).scalar_one()
    assert rec.is_revoked is True


@pytest.mark.asyncio
async def test_rotate_unknown_token_raises_token_invalid_error(db_session: AsyncSession):
    """Verify presenting an unknown/unregistered token raises TokenInvalidError."""
    fake_token = "unknown-token-" + uuid.uuid4().hex

    with pytest.raises(TokenInvalidError) as exc_info:
        await rotate_refresh_token(
            db_session,
            raw_refresh_token=fake_token,
        )
    assert "Invalid or unknown refresh token." in str(exc_info.value)


@pytest.mark.asyncio
async def test_revoke_token_variations(db_session: AsyncSession):
    """Verify individual token revocation by raw token, hash, and token ID."""
    user = await _create_test_user(db_session, "revoke_variations")

    p1 = await create_token_session(db_session, user_id=user.id)
    p2 = await create_token_session(db_session, user_id=user.id)
    p3 = await create_token_session(db_session, user_id=user.id)

    # Revoke p1 by raw token
    assert await revoke_token(db_session, raw_refresh_token=p1.refresh_token) is True
    # Revoking already-revoked token returns True without error
    assert await revoke_token(db_session, raw_refresh_token=p1.refresh_token) is True

    # Revoke p2 by hash
    h2 = hash_refresh_token(p2.refresh_token)
    assert await revoke_token(db_session, token_hash=h2) is True

    # Revoke p3 by ID
    h3 = hash_refresh_token(p3.refresh_token)
    rec3 = (await db_session.execute(select(RefreshToken).where(RefreshToken.token_hash == h3))).scalar_one()
    assert await revoke_token(db_session, token_id=rec3.id) is True

    # Revoke unknown token returns False
    assert await revoke_token(db_session, raw_refresh_token="non-existent-token") is False

    # Calling with no parameters raises ValueError
    with pytest.raises(ValueError):
        await revoke_token(db_session)


@pytest.mark.asyncio
async def test_revoke_token_family(db_session: AsyncSession):
    """Verify revoke_token_family revokes all active tokens in a family."""
    user = await _create_test_user(db_session, "family_revoke")

    p1 = await create_token_session(db_session, user_id=user.id)
    p2 = await rotate_refresh_token(db_session, raw_refresh_token=p1.refresh_token)

    # p1 is revoked, p2 is active
    revoked_count = await revoke_token_family(db_session, family_id=p1.family_id)
    # Exactly 1 active token (p2) was revoked
    assert revoked_count == 1

    # Calling again returns 0
    assert await revoke_token_family(db_session, family_id=p1.family_id) == 0


@pytest.mark.asyncio
async def test_revoke_all_user_sessions(db_session: AsyncSession):
    """Verify revoking all sessions for a user invalidates all their active tokens."""
    user1 = await _create_test_user(db_session, "user1_all_sessions")
    user2 = await _create_test_user(db_session, "user2_other_sessions")

    # Create 3 sessions for user1
    await create_token_session(db_session, user_id=user1.id)
    await create_token_session(db_session, user_id=user1.id)
    await create_token_session(db_session, user_id=user1.id)

    # Create 1 session for user2
    await create_token_session(db_session, user_id=user2.id)

    # Revoke all for user1
    revoked_count = await revoke_all_user_sessions(db_session, user_id=user1.id)
    assert revoked_count == 3

    # user1 has 0 active sessions
    u1_sessions = await list_active_sessions(db_session, user_id=user1.id)
    assert len(u1_sessions) == 0

    # user2 session remains active
    u2_sessions = await list_active_sessions(db_session, user_id=user2.id)
    assert len(u2_sessions) == 1


@pytest.mark.asyncio
async def test_list_active_sessions_filtering(db_session: AsyncSession):
    """Verify list_active_sessions returns only non-revoked, unexpired sessions."""
    user = await _create_test_user(db_session, "list_sessions")

    # Session 1: Active
    s1 = await create_token_session(db_session, user_id=user.id, user_agent="ActiveAgent")

    # Session 2: Revoked
    s2 = await create_token_session(db_session, user_id=user.id, user_agent="RevokedAgent")
    await revoke_token(db_session, raw_refresh_token=s2.refresh_token)

    # Session 3: Expired
    s3 = await create_token_session(db_session, user_id=user.id, user_agent="ExpiredAgent")
    past = datetime.now(timezone.utc) - timedelta(days=1)
    await db_session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(s3.refresh_token))
        .values(expires_at=past)
    )
    await db_session.flush()

    active = await list_active_sessions(db_session, user_id=user.id)
    assert len(active) == 1
    assert active[0].user_agent == "ActiveAgent"
    assert active[0].is_revoked is False
    assert active[0].family_id == s1.family_id
    # Assert token hash is NOT exposed in SessionInfo
    assert not hasattr(active[0], "token_hash")


@pytest.mark.asyncio
async def test_cleanup_expired_tokens(db_session: AsyncSession):
    """Verify cleanup_expired_tokens deletes only expired records, retaining unexpired revoked records."""
    user = await _create_test_user(db_session, "cleanup_test")

    # Active unexpired session (should survive)
    s_active = await create_token_session(db_session, user_id=user.id)

    # Revoked but UNEXPIRED session (should survive for replay detection)
    s_rev = await create_token_session(db_session, user_id=user.id)
    await revoke_token(db_session, raw_refresh_token=s_rev.refresh_token)

    # Expired session (should be purged)
    s_exp = await create_token_session(db_session, user_id=user.id)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    await db_session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(s_exp.refresh_token))
        .values(expires_at=past)
    )
    await db_session.flush()

    # Run cleanup
    deleted_count = await cleanup_expired_tokens(db_session)
    assert deleted_count == 1  # Only the expired record is purged

    # Verify the 2 unexpired sessions remain (1 active, 1 revoked for replay detection)
    stmt = select(RefreshToken).where(RefreshToken.user_id == user.id)
    remaining = (await db_session.execute(stmt)).scalars().all()
    assert len(remaining) == 2

    active_records = [r for r in remaining if not r.is_revoked]
    revoked_records = [r for r in remaining if r.is_revoked]

    assert len(active_records) == 1
    assert active_records[0].token_hash == hash_refresh_token(s_active.refresh_token)

    assert len(revoked_records) == 1
    assert revoked_records[0].token_hash == hash_refresh_token(s_rev.refresh_token)


@pytest.mark.asyncio
async def test_revoked_token_retained_for_replay_detection_after_cleanup(db_session: AsyncSession):
    """Verify unexpired revoked tokens survive cleanup and successfully trigger replay detection."""
    user = await _create_test_user(db_session, "replay_retention")

    # 1. Create a session
    pair1 = await create_token_session(db_session, user_id=user.id)

    # 2. Rotate its refresh token (pair1 is now revoked, pair2 is active, both unexpired)
    pair2 = await rotate_refresh_token(db_session, raw_refresh_token=pair1.refresh_token)

    # 3. Run cleanup while the original token is still unexpired
    deleted = await cleanup_expired_tokens(db_session)
    assert deleted == 0

    # 4. Confirm the original revoked record remains in the database
    hash1 = hash_refresh_token(pair1.refresh_token)
    rec1 = (await db_session.execute(select(RefreshToken).where(RefreshToken.token_hash == hash1))).scalar_one_or_none()
    assert rec1 is not None
    assert rec1.is_revoked is True

    # 5. Re-use the original token (attacker attempts replay)
    # 6. Confirm TokenReplayError occurs
    with pytest.raises(TokenReplayError) as exc_info:
        await rotate_refresh_token(db_session, raw_refresh_token=pair1.refresh_token)
    assert "Entire token family invalidated" in str(exc_info.value)

    # 7. Confirm the entire remaining token family is revoked
    stmt = select(RefreshToken).where(RefreshToken.family_id == pair1.family_id)
    all_tokens = (await db_session.execute(stmt)).scalars().all()
    assert len(all_tokens) == 2
    assert all(t.is_revoked is True for t in all_tokens)


@pytest.mark.asyncio
async def test_replay_detection_transaction_commit_persists_family_revocation(test_engine: AsyncEngine):
    """Verify that when a transaction owner commits upon catching TokenReplayError,

    the family-wide revocation is persisted across independent subsequent transactions.
    This guarantees the transaction contract for future authentication API endpoints.
    """
    SessionMaker = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    user_id = uuid.uuid4()
    family_id = uuid.UUID(int=0)
    raw_token_1 = ""
    raw_token_2 = ""

    # Transaction 1: Create user and initial token session
    async with SessionMaker() as session1:
        user = User(
            id=user_id,
            email=f"tx_replay_{uuid.uuid4().hex[:8]}@supportflow.io",
            full_name="Transaction Replay User",
            is_active=True,
        )
        session1.add(user)
        await session1.commit()

        pair1 = await create_token_session(session1, user_id=user.id)
        raw_token_1 = pair1.refresh_token
        family_id = pair1.family_id
        await session1.commit()

    # Transaction 2: Legitimate rotation (pair1 revoked -> pair2 active)
    async with SessionMaker() as session2:
        pair2 = await rotate_refresh_token(session2, raw_refresh_token=raw_token_1)
        raw_token_2 = pair2.refresh_token
        await session2.commit()

    # Transaction 3: Replay attack presented to endpoint / transaction owner.
    # Service flushes family revocation and raises TokenReplayError.
    # Endpoint commits the transaction to persist the security revocation.
    async with SessionMaker() as endpoint_session:
        with pytest.raises(TokenReplayError):
            try:
                await rotate_refresh_token(endpoint_session, raw_refresh_token=raw_token_1)
            except TokenReplayError:
                # Endpoint transaction owner commits the family revocation
                await endpoint_session.commit()
                raise

    # Transaction 4: Independent transaction verifies family revocation persisted in PostgreSQL
    async with SessionMaker() as verify_session:
        stmt = select(RefreshToken).where(RefreshToken.family_id == family_id)
        tokens = (await verify_session.execute(stmt)).scalars().all()
        assert len(tokens) == 2
        assert all(t.is_revoked is True for t in tokens)

        # Confirm that rotating pair2 is also rejected because family revocation was persisted
        with pytest.raises(TokenReplayError):
            await rotate_refresh_token(verify_session, raw_refresh_token=raw_token_2)

    # Cleanup test user and tokens
    async with SessionMaker() as cleanup_session:
        await cleanup_session.execute(
            delete(RefreshToken).where(RefreshToken.user_id == user_id)
        )
        user_to_delete = (await cleanup_session.execute(select(User).where(User.id == user_id))).scalar_one()
        await cleanup_session.delete(user_to_delete)
        await cleanup_session.commit()


@pytest.mark.asyncio
async def test_concurrent_refresh_rotation_race_condition(test_engine: AsyncEngine):
    """Verify concurrent requests with the same refresh token are handled safely.

    Uses two isolated database sessions. Due to pessimistic row locking (with_for_update),
    one request will succeed in rotating the token, and the competing request
    will observe the revoked state and raise TokenReplayError, preventing duplicate
    active tokens in the lineage.
    """
    SessionMaker = async_sessionmaker(bind=test_engine, expire_on_commit=False)

    user_id = uuid.uuid4()
    raw_token = ""

    # Setup user and initial token in session 1
    async with SessionMaker() as init_session:
        user = User(
            id=user_id,
            email=f"concurrent_{uuid.uuid4().hex[:8]}@supportflow.io",
            full_name="Concurrent Test User",
            is_active=True,
        )
        init_session.add(user)
        await init_session.commit()

        initial_pair = await create_token_session(init_session, user_id=user.id)
        raw_token = initial_pair.refresh_token
        await init_session.commit()

    results = []

    async def _attempt_rotation():
        async with SessionMaker() as session:
            try:
                pair = await rotate_refresh_token(
                    session,
                    raw_refresh_token=raw_token,
                )
                await session.commit()
                return ("SUCCESS", pair)
            except TokenReplayError as exc:
                await session.commit()
                return ("REPLAY_ERROR", str(exc))
            except Exception as exc:
                await session.rollback()
                return ("OTHER_ERROR", str(exc))

    # Run two rotation attempts concurrently with identical raw token
    outcomes = await asyncio.gather(_attempt_rotation(), _attempt_rotation())
    statuses = [o[0] for o in outcomes]

    # One must succeed and the other must be detected as a replay attack!
    assert "SUCCESS" in statuses
    assert "REPLAY_ERROR" in statuses

    # Cleanup test user in teardown
    async with SessionMaker() as cleanup_session:
        await cleanup_session.execute(
            update(RefreshToken).where(RefreshToken.user_id == user_id).values(is_revoked=True)
        )
        user_to_delete = (await cleanup_session.execute(select(User).where(User.id == user_id))).scalar_one()
        await cleanup_session.delete(user_to_delete)
        await cleanup_session.commit()
