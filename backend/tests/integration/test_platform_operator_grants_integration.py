"""PostgreSQL integration tests for platform operator permission grants."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.platform_operator import (
    PlatformOperatorAuditEvent,
    PlatformOperatorAuditEventType,
    PlatformOperatorGrant,
    PlatformOperatorIdentity,
    PlatformOperatorPermission,
)
from app.models.user import User
from app.services import platform_operator_admin as admin_service
from app.services.platform_operator_admin import (
    PlatformOperatorGrantConflictError,
    PlatformOperatorGrantNotFoundError,
    create_platform_operator_grant,
    revoke_platform_operator_grant,
    update_platform_operator_grant,
)

pytestmark = pytest.mark.integration


async def _make_factory(
    db_session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    """Create service sessions inside the integration fixture transaction."""

    connection = await db_session.connection()

    return async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


async def _seed_operator(
    db_session: AsyncSession,
) -> tuple[User, User]:
    """Create an active actor, target user and enabled external identity."""

    suffix = uuid4().hex

    actor = User(
        email=f"grant-actor-{suffix}@example.test",
        full_name="Grant Administrator",
    )
    target = User(
        email=f"grant-target-{suffix}@example.test",
        full_name="Platform Operator",
    )

    db_session.add_all([actor, target])
    await db_session.flush()

    identity = PlatformOperatorIdentity(
        user_id=target.id,
        issuer="https://issuer.example/",
        subject=f"auth0|{suffix}",
    )
    db_session.add(identity)
    await db_session.flush()

    return actor, target


@pytest.mark.asyncio
async def test_create_grant_persists_grant_and_audit_event(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    expiry = datetime.now(UTC) + timedelta(days=30)

    grant_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.PURGE_PREVIEW,
        expires_at=expiry,
        session_factory=factory,
    )

    grant = await db_session.get(PlatformOperatorGrant, grant_id)

    assert grant is not None
    await db_session.refresh(grant)

    assert grant.user_id == target.id
    assert grant.granted_by_user_id == actor.id
    assert grant.permission == PlatformOperatorPermission.PURGE_PREVIEW.value
    assert grant.revoked_at is None
    assert grant.revoked_by_user_id is None

    audit = await db_session.scalar(
        select(PlatformOperatorAuditEvent).where(
            PlatformOperatorAuditEvent.target_user_id == target.id,
            PlatformOperatorAuditEvent.event_type
            == PlatformOperatorAuditEventType.GRANT_CREATED.value,
        )
    )

    assert audit is not None
    assert audit.actor_user_id == actor.id
    assert audit.details["grant_id"] == str(grant_id)


@pytest.mark.asyncio
async def test_duplicate_active_grant_is_rejected(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    kwargs = {
        "user_id": target.id,
        "actor_user_id": actor.id,
        "permission": PlatformOperatorPermission.PURGE_PREVIEW,
        "expires_at": datetime.now(UTC) + timedelta(days=30),
        "session_factory": factory,
    }

    await create_platform_operator_grant(**kwargs)

    with pytest.raises(PlatformOperatorGrantConflictError):
        await create_platform_operator_grant(**kwargs)


@pytest.mark.asyncio
async def test_revoked_grant_can_be_renewed(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    original_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.PURGE_PREVIEW,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )

    await revoke_platform_operator_grant(
        grant_id=original_id,
        actor_user_id=actor.id,
        session_factory=factory,
    )

    renewed_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.PURGE_PREVIEW,
        expires_at=datetime.now(UTC) + timedelta(days=60),
        session_factory=factory,
    )

    assert renewed_id == original_id

    grant = await db_session.get(PlatformOperatorGrant, original_id)
    assert grant is not None
    await db_session.refresh(grant)

    assert grant.revoked_at is None
    assert grant.revoked_by_user_id is None
    assert grant.granted_by_user_id == actor.id

    events = (
        await db_session.scalars(
            select(PlatformOperatorAuditEvent.event_type).where(
                PlatformOperatorAuditEvent.target_user_id == target.id
            )
        )
    ).all()

    assert PlatformOperatorAuditEventType.GRANT_CREATED.value in events
    assert PlatformOperatorAuditEventType.GRANT_REVOKED.value in events
    assert PlatformOperatorAuditEventType.GRANT_UPDATED.value in events


@pytest.mark.asyncio
async def test_update_grant_expiry_is_audited(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    grant_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.PURGE_PREVIEW,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )

    new_expiry = datetime.now(UTC) + timedelta(days=90)

    result_id = await update_platform_operator_grant(
        grant_id=grant_id,
        actor_user_id=actor.id,
        expires_at=new_expiry,
        session_factory=factory,
    )

    assert result_id == grant_id

    grant = await db_session.get(PlatformOperatorGrant, grant_id)
    assert grant is not None
    await db_session.refresh(grant)

    assert abs((grant.expires_at - new_expiry).total_seconds()) < 1

    audit = await db_session.scalar(
        select(PlatformOperatorAuditEvent).where(
            PlatformOperatorAuditEvent.target_user_id == target.id,
            PlatformOperatorAuditEvent.event_type
            == PlatformOperatorAuditEventType.GRANT_UPDATED.value,
        )
    )

    assert audit is not None


@pytest.mark.asyncio
async def test_cannot_shorten_final_operators_manage_grant(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    original_expiry = datetime.now(UTC) + timedelta(days=90)

    grant_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=original_expiry,
        session_factory=factory,
    )

    proposed_expiry = datetime.now(UTC) + timedelta(days=10)

    with pytest.raises(
        PlatformOperatorGrantConflictError,
        match="final active",
    ):
        await update_platform_operator_grant(
            grant_id=grant_id,
            actor_user_id=actor.id,
            expires_at=proposed_expiry,
            session_factory=factory,
        )

    grant = await db_session.get(PlatformOperatorGrant, grant_id)
    assert grant is not None
    await db_session.refresh(grant)

    assert abs((grant.expires_at - original_expiry).total_seconds()) < 1

    update_events = (
        await db_session.scalars(
            select(PlatformOperatorAuditEvent).where(
                PlatformOperatorAuditEvent.target_user_id == target.id,
                PlatformOperatorAuditEvent.event_type
                == PlatformOperatorAuditEventType.GRANT_UPDATED.value,
            )
        )
    ).all()

    assert update_events == []


@pytest.mark.asyncio
async def test_can_shorten_management_grant_with_other_active_manager(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)

    actor, first_manager = await _seed_operator(db_session)
    _, second_manager = await _seed_operator(db_session)

    first_expiry = datetime.now(UTC) + timedelta(days=90)
    second_expiry = datetime.now(UTC) + timedelta(days=30)
    proposed_expiry = datetime.now(UTC) + timedelta(days=10)

    first_grant_id = await create_platform_operator_grant(
        user_id=first_manager.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=first_expiry,
        session_factory=factory,
    )

    await create_platform_operator_grant(
        user_id=second_manager.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=second_expiry,
        session_factory=factory,
    )

    result_id = await update_platform_operator_grant(
        grant_id=first_grant_id,
        actor_user_id=actor.id,
        expires_at=proposed_expiry,
        session_factory=factory,
    )

    assert result_id == first_grant_id

    grant = await db_session.get(
        PlatformOperatorGrant,
        first_grant_id,
    )
    assert grant is not None
    await db_session.refresh(grant)

    update_event = await db_session.scalar(
        select(PlatformOperatorAuditEvent).where(
            PlatformOperatorAuditEvent.target_user_id == first_manager.id,
            PlatformOperatorAuditEvent.event_type
            == PlatformOperatorAuditEventType.GRANT_UPDATED.value,
        )
    )

    assert update_event is not None
    assert update_event.actor_user_id == actor.id
    assert update_event.details["previous_expires_at"] == first_expiry.isoformat()
    assert update_event.details["expires_at"] == proposed_expiry.isoformat()

    assert abs((grant.expires_at - proposed_expiry).total_seconds()) < 1


@pytest.mark.asyncio
async def test_concurrent_management_grant_update_and_revoke_preserve_manager(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory

    manager_a_id = uuid4()
    manager_b_id = uuid4()
    suffix = uuid4().hex

    now = datetime.now(UTC)
    original_expiry = now + timedelta(days=90)
    other_expiry = now + timedelta(days=30)
    proposed_expiry = now + timedelta(days=10)

    # Create two independent, active operator users and identities.
    async with factory() as session, session.begin():
        session.add_all(
            [
                User(
                    id=manager_a_id,
                    email=f"manager-a-{suffix}@example.test",
                    full_name="Manager A",
                    hashed_password="not-used-in-operator-tests",
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id=manager_b_id,
                    email=f"manager-b-{suffix}@example.test",
                    full_name="Manager B",
                    hashed_password="not-used-in-operator-tests",
                    is_active=True,
                    is_verified=True,
                ),
            ]
        )
        await session.flush()

        session.add_all(
            [
                PlatformOperatorIdentity(
                    user_id=manager_a_id,
                    issuer="https://issuer.example/",
                    subject=f"manager-a-{suffix}",
                ),
                PlatformOperatorIdentity(
                    user_id=manager_b_id,
                    issuer="https://issuer.example/",
                    subject=f"manager-b-{suffix}",
                ),
            ]
        )

    # Create both management grants.
    grant_a_id = await create_platform_operator_grant(
        user_id=manager_a_id,
        actor_user_id=manager_a_id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=original_expiry,
        session_factory=factory,
    )

    grant_b_id = await create_platform_operator_grant(
        user_id=manager_b_id,
        actor_user_id=manager_a_id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=other_expiry,
        session_factory=factory,
    )

    # Race an expiration reduction against revocation.
    update_result, revoke_result = await asyncio.gather(
        update_platform_operator_grant(
            grant_id=grant_a_id,
            actor_user_id=manager_a_id,
            expires_at=proposed_expiry,
            session_factory=factory,
        ),
        revoke_platform_operator_grant(
            grant_id=grant_b_id,
            actor_user_id=manager_a_id,
            session_factory=factory,
        ),
        return_exceptions=True,
    )

    # Revocation of B is valid because A initially provides coverage.
    assert revoke_result == grant_b_id

    # If update runs first, it can succeed.
    # If revocation runs first, the update must detect that B is gone.
    assert update_result == grant_a_id or isinstance(
        update_result, PlatformOperatorGrantConflictError
    )

    # Verify the persisted state using a fresh database session.
    async with factory() as session:
        grant_a = await session.get(PlatformOperatorGrant, grant_a_id)
        grant_b = await session.get(PlatformOperatorGrant, grant_b_id)

        assert grant_a is not None
        assert grant_b is not None

        assert grant_a.revoked_at is None
        assert grant_a.expires_at > datetime.now(UTC)

        assert grant_b.revoked_at is not None

        if update_result == grant_a_id:
            assert abs((grant_a.expires_at - proposed_expiry).total_seconds()) < 1
        else:
            assert abs((grant_a.expires_at - original_expiry).total_seconds()) < 1


@pytest.mark.asyncio
async def test_cannot_shorten_management_grant_beyond_other_manager_expiry(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)

    actor, first_manager = await _seed_operator(db_session)
    _, second_manager = await _seed_operator(db_session)

    now = datetime.now(UTC)

    first_expiry = now + timedelta(days=90)
    second_expiry = now + timedelta(days=5)
    proposed_expiry = now + timedelta(days=10)

    first_grant_id = await create_platform_operator_grant(
        user_id=first_manager.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=first_expiry,
        session_factory=factory,
    )

    await create_platform_operator_grant(
        user_id=second_manager.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=second_expiry,
        session_factory=factory,
    )

    with pytest.raises(
        PlatformOperatorGrantConflictError,
        match="final active",
    ):
        await update_platform_operator_grant(
            grant_id=first_grant_id,
            actor_user_id=actor.id,
            expires_at=proposed_expiry,
            session_factory=factory,
        )

    grant = await db_session.get(
        PlatformOperatorGrant,
        first_grant_id,
    )
    assert grant is not None
    await db_session.refresh(grant)

    assert abs((grant.expires_at - first_expiry).total_seconds()) < 1

    update_events = (
        await db_session.scalars(
            select(PlatformOperatorAuditEvent).where(
                PlatformOperatorAuditEvent.target_user_id == first_manager.id,
                PlatformOperatorAuditEvent.event_type
                == PlatformOperatorAuditEventType.GRANT_UPDATED.value,
            )
        )
    ).all()

    assert update_events == []


@pytest.mark.asyncio
async def test_revocation_is_audited_and_idempotent(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    grant_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.PURGE_PREVIEW,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )

    first_result = await revoke_platform_operator_grant(
        grant_id=grant_id,
        actor_user_id=actor.id,
        session_factory=factory,
    )

    second_result = await revoke_platform_operator_grant(
        grant_id=grant_id,
        actor_user_id=actor.id,
        session_factory=factory,
    )

    assert first_result == second_result == grant_id

    grant = await db_session.get(PlatformOperatorGrant, grant_id)
    assert grant is not None
    await db_session.refresh(grant)

    assert grant.revoked_at is not None
    assert grant.revoked_by_user_id == actor.id

    events = (
        await db_session.scalars(
            select(PlatformOperatorAuditEvent).where(
                PlatformOperatorAuditEvent.target_user_id == target.id,
                PlatformOperatorAuditEvent.event_type
                == PlatformOperatorAuditEventType.GRANT_REVOKED.value,
            )
        )
    ).all()

    assert len(events) == 1


@pytest.mark.asyncio
async def test_update_revoked_grant_is_rejected(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    grant_id = await create_platform_operator_grant(
        user_id=target.id,
        actor_user_id=actor.id,
        permission=PlatformOperatorPermission.PURGE_PREVIEW,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )

    await revoke_platform_operator_grant(
        grant_id=grant_id,
        actor_user_id=actor.id,
        session_factory=factory,
    )

    with pytest.raises(PlatformOperatorGrantConflictError):
        await update_platform_operator_grant(
            grant_id=grant_id,
            actor_user_id=actor.id,
            expires_at=datetime.now(UTC) + timedelta(days=60),
            session_factory=factory,
        )


@pytest.mark.asyncio
async def test_update_missing_grant_is_rejected(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, _ = await _seed_operator(db_session)

    with pytest.raises(PlatformOperatorGrantNotFoundError):
        await update_platform_operator_grant(
            grant_id=uuid4(),
            actor_user_id=actor.id,
            expires_at=datetime.now(UTC) + timedelta(days=30),
            session_factory=factory,
        )


@pytest.mark.asyncio
async def test_naive_expiry_is_rejected(
    db_session: AsyncSession,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    with pytest.raises(ValueError, match="timezone-aware"):
        await create_platform_operator_grant(
            user_id=target.id,
            actor_user_id=actor.id,
            permission=PlatformOperatorPermission.PURGE_PREVIEW,
            expires_at=datetime.now(),
            session_factory=factory,
        )


@pytest.mark.asyncio
async def test_audit_failure_rolls_back_new_grant(
    db_session: AsyncSession,
    monkeypatch,
):
    factory = await _make_factory(db_session)
    actor, target = await _seed_operator(db_session)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("Simulated audit failure")

    monkeypatch.setattr(
        admin_service,
        "_add_grant_audit_event",
        fail_audit,
    )

    with pytest.raises(RuntimeError, match="Simulated audit failure"):
        await create_platform_operator_grant(
            user_id=target.id,
            actor_user_id=actor.id,
            permission=PlatformOperatorPermission.PURGE_PREVIEW,
            expires_at=datetime.now(UTC) + timedelta(days=30),
            session_factory=factory,
        )

    grant = await db_session.scalar(
        select(PlatformOperatorGrant).where(
            PlatformOperatorGrant.user_id == target.id,
            PlatformOperatorGrant.permission
            == PlatformOperatorPermission.PURGE_PREVIEW.value,
        )
    )

    assert grant is None
