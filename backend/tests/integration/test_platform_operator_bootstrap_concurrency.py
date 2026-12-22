"""Concurrency tests for first platform operator bootstrap."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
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
from app.services.platform_operator_admin import PlatformOperatorConflictError

pytestmark = pytest.mark.integration


async def _create_verified_users(
    factory: async_sessionmaker[AsyncSession],
) -> list[tuple[UUID, str]]:
    """Create and commit two verified bootstrap candidates."""

    suffix = uuid4().hex

    users = [
        User(
            email=f"bootstrap-concurrency-a-{suffix}@example.test",
            full_name="Bootstrap Concurrency Candidate A",
            is_active=True,
            is_verified=True,
        ),
        User(
            email=f"bootstrap-concurrency-b-{suffix}@example.test",
            full_name="Bootstrap Concurrency Candidate B",
            is_active=True,
            is_verified=True,
        ),
    ]

    async with factory() as session, session.begin():
        session.add_all(users)
        await session.flush()

        user_records = [(user.id, user.email) for user in users]

    return user_records


@pytest.mark.asyncio
async def test_concurrent_first_operator_bootstrap_allows_exactly_one_winner(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = operator_bootstrap_session_factory

    # Verify that NullPool provides independent simultaneous PostgreSQL
    # connections rather than reusing one transaction-bound connection.
    connection_barrier = asyncio.Barrier(2)
    backend_pids: list[int] = []

    async def inspect_connection() -> None:
        async with factory() as session:
            pid = await session.scalar(text("SELECT pg_backend_pid()"))
            backend_pids.append(pid)
            await connection_barrier.wait()

    await asyncio.gather(
        inspect_connection(),
        inspect_connection(),
    )

    assert len(backend_pids) == 2
    assert len(set(backend_pids)) == 2

    # Create two verified users in committed transactions.
    user_records = await _create_verified_users(factory)
    user_ids = [user_id for user_id, _ in user_records]

    issuer = "https://issuer.example/"
    subjects = [
        f"auth0|{uuid4().hex}",
        f"auth0|{uuid4().hex}",
    ]

    expires_at = datetime.now(UTC) + timedelta(days=30)

    # Ensure both attempts begin together.
    attempt_barrier = asyncio.Barrier(2)

    async def attempt_bootstrap(user_id, email, subject):
        await attempt_barrier.wait()

        return await admin_service.bootstrap_first_platform_operator(
            user_id=user_id,
            issuer=issuer,
            subject=subject,
            auth0_verified_email=email,
            expires_at=expires_at,
            session_factory=factory,
        )

    outcomes = await asyncio.gather(
        attempt_bootstrap(user_records[0][0], user_records[0][1], subjects[0]),
        attempt_bootstrap(user_records[1][0], user_records[1][1], subjects[1]),
        return_exceptions=True,
    )

    successful = [
        (index, result)
        for index, result in enumerate(outcomes)
        if not isinstance(result, BaseException)
    ]

    failed = [
        (index, result)
        for index, result in enumerate(outcomes)
        if isinstance(result, BaseException)
    ]

    # Exactly one bootstrap must succeed.
    assert len(successful) == 1

    # The other candidate must receive the expected conflict.
    assert len(failed) == 1
    assert isinstance(failed[0][1], PlatformOperatorConflictError)

    winner_index, winning_result = successful[0]
    winner_user_id = user_ids[winner_index]

    identity_id, grant_id = winning_result

    # Verify persistent database state using a fresh independent session.
    async with factory() as session:
        grants = (
            await session.scalars(
                select(PlatformOperatorGrant).where(
                    PlatformOperatorGrant.permission
                    == PlatformOperatorPermission.OPERATORS_MANAGE.value
                )
            )
        ).all()

        identities = (await session.scalars(select(PlatformOperatorIdentity))).all()

        audit_events = (
            await session.scalars(
                select(PlatformOperatorAuditEvent).where(
                    PlatformOperatorAuditEvent.event_type.in_(
                        [
                            PlatformOperatorAuditEventType.IDENTITY_LINKED.value,
                            PlatformOperatorAuditEventType.GRANT_CREATED.value,
                        ]
                    )
                )
            )
        ).all()

    assert len(grants) == 1
    assert len(identities) == 1
    assert len(audit_events) == 2

    grant = grants[0]
    identity = identities[0]

    assert grant.id == grant_id
    assert grant.user_id == winner_user_id
    assert grant.permission == PlatformOperatorPermission.OPERATORS_MANAGE.value

    assert identity.id == identity_id
    assert identity.user_id == winner_user_id
    assert identity.issuer == issuer
    assert identity.subject == subjects[winner_index]

    assert {event.event_type for event in audit_events} == {
        PlatformOperatorAuditEventType.IDENTITY_LINKED.value,
        PlatformOperatorAuditEventType.GRANT_CREATED.value,
    }

    assert all(event.target_user_id == winner_user_id for event in audit_events)
