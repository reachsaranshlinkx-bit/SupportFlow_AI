"""PostgreSQL integration tests for platform operator lockout prevention."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from app.models.platform_operator import (
    PlatformOperatorAuditEvent,
    PlatformOperatorAuditEventType,
    PlatformOperatorPermission,
)
from app.models.user import User
from app.services.platform_operator_admin import (
    PlatformOperatorConflictError,
    PlatformOperatorGrantConflictError,
    create_platform_operator_grant,
    link_platform_operator_identity,
    revoke_platform_operator_grant,
    set_platform_operator_identity_disabled,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def _make_factory(
    db_session: AsyncSession,
) -> async_sessionmaker[AsyncSession]:
    """Bind service sessions to the rollback-isolated integration transaction."""

    connection = await db_session.connection()
    return async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )


async def _seed_user(db_session: AsyncSession, *, email_prefix: str):
    uid = uuid4()
    db_session.add(
        User(
            id=uid,
            email=f"{email_prefix}-{uid}@example.com",
            full_name=f"{email_prefix} user",
            hashed_password="not-used-in-operator-tests",
            is_active=True,
            is_verified=True,
        )
    )
    await db_session.flush()
    return uid


async def test_lockout_prevention_in_postgres(db_session: AsyncSession):
    session_factory = await _make_factory(db_session)
    user_1 = await _seed_user(db_session, email_prefix="op1")

    id_1 = await link_platform_operator_identity(
        user_id=user_1,
        actor_user_id=user_1,
        issuer="https://issuer.example/",
        subject=f"sub-{user_1}",
        session_factory=session_factory,
    )
    grant_1 = await create_platform_operator_grant(
        user_id=user_1,
        actor_user_id=user_1,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        session_factory=session_factory,
    )

    # Disabling the final active management identity must fail.
    with pytest.raises(PlatformOperatorConflictError):
        await set_platform_operator_identity_disabled(
            identity_id=id_1,
            actor_user_id=user_1,
            disabled=True,
            session_factory=session_factory,
        )

    # Revoking the final active management grant must fail.
    with pytest.raises(PlatformOperatorGrantConflictError):
        await revoke_platform_operator_grant(
            grant_id=grant_1,
            actor_user_id=user_1,
            session_factory=session_factory,
        )


async def test_concurrent_lockout_prevention_in_dedicated_postgres(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    session_factory = operator_bootstrap_session_factory
    user_1 = uuid4()
    user_2 = uuid4()
    async with session_factory() as session, session.begin():
        session.add_all(
            [
                User(
                    id=user_1,
                    email=f"op1-{user_1}@example.com",
                    full_name="op1 user",
                    hashed_password="not-used-in-operator-tests",
                    is_active=True,
                    is_verified=True,
                ),
                User(
                    id=user_2,
                    email=f"op2-{user_2}@example.com",
                    full_name="op2 user",
                    hashed_password="not-used-in-operator-tests",
                    is_active=True,
                    is_verified=True,
                ),
            ]
        )

    id_1 = await link_platform_operator_identity(
        user_id=user_1,
        actor_user_id=user_1,
        issuer="https://issuer.example/",
        subject=f"sub-{user_1}",
        session_factory=session_factory,
    )
    await create_platform_operator_grant(
        user_id=user_1,
        actor_user_id=user_1,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        session_factory=session_factory,
    )
    await link_platform_operator_identity(
        user_id=user_2,
        actor_user_id=user_1,
        issuer="https://issuer.example/",
        subject=f"sub-{user_2}",
        session_factory=session_factory,
    )
    grant_2 = await create_platform_operator_grant(
        user_id=user_2,
        actor_user_id=user_1,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        session_factory=session_factory,
    )

    results = await asyncio.gather(
        set_platform_operator_identity_disabled(
            identity_id=id_1,
            actor_user_id=user_1,
            disabled=True,
            session_factory=session_factory,
        ),
        revoke_platform_operator_grant(
            grant_id=grant_2,
            actor_user_id=user_1,
            session_factory=session_factory,
        ),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    conflicts = [
        r
        for r in results
        if isinstance(
            r, (PlatformOperatorConflictError, PlatformOperatorGrantConflictError)
        )
    ]
    assert len(successes) == 1
    assert len(conflicts) == 1


async def test_identity_disable_and_reenable_are_audited_and_idempotent(
    db_session: AsyncSession,
):
    session_factory = await _make_factory(db_session)
    manager_user = await _seed_user(db_session, email_prefix="mgr")
    target_user = await _seed_user(db_session, email_prefix="target")

    # Seed a remaining active manager so target_user's identity can be disabled.
    await link_platform_operator_identity(
        user_id=manager_user,
        actor_user_id=manager_user,
        issuer="https://issuer.example/",
        subject=f"sub-{manager_user}",
        session_factory=session_factory,
    )
    await create_platform_operator_grant(
        user_id=manager_user,
        actor_user_id=manager_user,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        session_factory=session_factory,
    )

    target_identity_id = await link_platform_operator_identity(
        user_id=target_user,
        actor_user_id=manager_user,
        issuer="https://issuer.example/",
        subject=f"sub-{target_user}",
        session_factory=session_factory,
    )

    # Disable and repeat (idempotent).
    await set_platform_operator_identity_disabled(
        identity_id=target_identity_id,
        actor_user_id=manager_user,
        disabled=True,
        session_factory=session_factory,
    )
    await set_platform_operator_identity_disabled(
        identity_id=target_identity_id,
        actor_user_id=manager_user,
        disabled=True,
        session_factory=session_factory,
    )

    # Re-enable and repeat (idempotent).
    await set_platform_operator_identity_disabled(
        identity_id=target_identity_id,
        actor_user_id=manager_user,
        disabled=False,
        session_factory=session_factory,
    )
    await set_platform_operator_identity_disabled(
        identity_id=target_identity_id,
        actor_user_id=manager_user,
        disabled=False,
        session_factory=session_factory,
    )

    events = list(
        await db_session.scalars(
            select(PlatformOperatorAuditEvent)
            .where(
                PlatformOperatorAuditEvent.target_user_id == target_user,
                PlatformOperatorAuditEvent.event_type.in_(
                    [
                        PlatformOperatorAuditEventType.IDENTITY_DISABLED.value,
                        PlatformOperatorAuditEventType.IDENTITY_REENABLED.value,
                    ]
                ),
            )
            .order_by(PlatformOperatorAuditEvent.created_at.asc())
        )
    )

    assert [e.event_type for e in events] == [
        PlatformOperatorAuditEventType.IDENTITY_DISABLED.value,
        PlatformOperatorAuditEventType.IDENTITY_REENABLED.value,
    ]
