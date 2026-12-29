"""PostgreSQL integration tests for first platform operator bootstrap."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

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
    PlatformOperatorConflictError,
    PlatformOperatorIdentityEmailMismatchError,
    PlatformOperatorUserUnavailableError,
)

pytestmark = pytest.mark.integration


async def _make_user(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    verified: bool = True,
    active: bool = True,
    deleted: bool = False,
) -> UUID:
    """Create and commit a user in the dedicated bootstrap test database."""

    suffix = uuid4().hex

    async with session_factory() as session:
        user = User(
            email=f"bootstrap-{suffix}@example.test",
            full_name="Bootstrap Candidate",
            is_active=active,
            is_verified=verified,
            deleted_at=datetime.now(UTC) if deleted else None,
        )
        session.add(user)
        await session.commit()
        return user.id


async def _bootstrap(
    factory: async_sessionmaker[AsyncSession],
    user_id: UUID,
    *,
    issuer: str | None = None,
    subject: str | None = None,
    auth0_verified_email: str | None = None,
):
    """Call the first-operator bootstrap service."""

    suffix = uuid4().hex

    if auth0_verified_email is None:
        async with factory() as session:
            email = await session.scalar(select(User.email).where(User.id == user_id))
        auth0_verified_email = email or f"missing-{suffix}@example.test"

    return await admin_service.bootstrap_first_platform_operator(
        user_id=user_id,
        issuer=issuer or "https://issuer.example/",
        subject=subject or f"auth0|{suffix}",
        auth0_verified_email=auth0_verified_email,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )


@pytest.mark.asyncio
async def test_first_bootstrap_creates_identity_grant_and_audit(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory)

    async with factory() as session:
        user_email = await session.scalar(select(User.email).where(User.id == user_id))
    assert user_email is not None

    issuer = "https://issuer.example/"
    subject = f"auth0|{uuid4().hex}"

    identity_id, grant_id = await admin_service.bootstrap_first_platform_operator(
        user_id=user_id,
        issuer=issuer,
        subject=subject,
        auth0_verified_email=user_email,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )

    async with factory() as session:
        identity = await session.get(PlatformOperatorIdentity, identity_id)
        grant = await session.get(PlatformOperatorGrant, grant_id)

        assert identity is not None
        assert grant is not None

        assert identity.user_id == user_id
        assert identity.issuer == issuer
        assert identity.subject == subject
        assert identity.disabled_at is None

        assert grant.user_id == user_id
        assert grant.granted_by_user_id == user_id
        assert grant.permission == (PlatformOperatorPermission.OPERATORS_MANAGE.value)
        assert grant.revoked_at is None
        assert grant.revoked_by_user_id is None

        events = (
            await session.scalars(
                select(PlatformOperatorAuditEvent).where(
                    PlatformOperatorAuditEvent.target_user_id == user_id,
                )
            )
        ).all()

    identity_events = [
        event
        for event in events
        if event.event_type == PlatformOperatorAuditEventType.IDENTITY_LINKED.value
    ]
    grant_events = [
        event
        for event in events
        if event.event_type == PlatformOperatorAuditEventType.GRANT_CREATED.value
    ]

    assert len(identity_events) == 1
    assert len(grant_events) == 1

    assert identity_events[0].actor_user_id == user_id
    assert grant_events[0].actor_user_id == user_id
    assert grant_events[0].details["grant_id"] == str(grant_id)
    assert grant_events[0].details["permission"] == (
        PlatformOperatorPermission.OPERATORS_MANAGE.value
    )
    assert grant_events[0].details["source"] == ("first_platform_operator_bootstrap")


@pytest.mark.asyncio
async def test_unverified_user_cannot_become_first_operator(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory, verified=False)

    with pytest.raises(
        PlatformOperatorUserUnavailableError,
        match="verified",
    ):
        await _bootstrap(factory, user_id)

    async with factory() as session:
        identity = await session.scalar(
            select(PlatformOperatorIdentity).where(
                PlatformOperatorIdentity.user_id == user_id,
            )
        )

    assert identity is None


@pytest.mark.asyncio
async def test_repeated_bootstrap_is_rejected(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory)

    await _bootstrap(factory, user_id)

    with pytest.raises(
        PlatformOperatorConflictError,
        match="already been used",
    ):
        await _bootstrap(factory, user_id)

    async with factory() as session:
        grants = (
            await session.scalars(
                select(PlatformOperatorGrant).where(
                    PlatformOperatorGrant.permission
                    == PlatformOperatorPermission.OPERATORS_MANAGE.value,
                )
            )
        ).all()

    assert len(grants) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("grant_state", ["expired", "revoked"])
async def test_previous_management_grant_prevents_bootstrap(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
    grant_state: str,
):
    factory = operator_bootstrap_session_factory

    previous_operator_id = await _make_user(factory)
    candidate_id = await _make_user(factory)

    now = datetime.now(UTC)

    grant = PlatformOperatorGrant(
        user_id=previous_operator_id,
        permission=PlatformOperatorPermission.OPERATORS_MANAGE.value,
        granted_by_user_id=previous_operator_id,
        granted_at=now - timedelta(days=5),
        expires_at=(
            now - timedelta(days=1)
            if grant_state == "expired"
            else now + timedelta(days=30)
        ),
        revoked_at=(now - timedelta(days=2) if grant_state == "revoked" else None),
        revoked_by_user_id=(previous_operator_id if grant_state == "revoked" else None),
    )

    async with factory() as session:
        session.add(grant)
        await session.commit()

    with pytest.raises(PlatformOperatorConflictError):
        await _bootstrap(factory, candidate_id)

    async with factory() as session:
        identity = await session.scalar(
            select(PlatformOperatorIdentity).where(
                PlatformOperatorIdentity.user_id == candidate_id,
            )
        )

    assert identity is None


@pytest.mark.asyncio
async def test_existing_external_identity_is_rejected(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory

    existing_user_id = await _make_user(factory)
    candidate_id = await _make_user(factory)

    issuer = "https://issuer.example/"
    subject = f"auth0|{uuid4().hex}"

    async with factory() as session:
        session.add(
            PlatformOperatorIdentity(
                user_id=existing_user_id,
                issuer=issuer,
                subject=subject,
            )
        )
        await session.commit()

    with pytest.raises(
        PlatformOperatorConflictError,
        match="already provisioned",
    ):
        await _bootstrap(
            factory,
            candidate_id,
            issuer=issuer,
            subject=subject,
        )

    async with factory() as session:
        grant = await session.scalar(
            select(PlatformOperatorGrant).where(
                PlatformOperatorGrant.user_id == candidate_id,
            )
        )

    assert grant is None


@pytest.mark.asyncio
async def test_grant_audit_failure_rolls_back_entire_bootstrap(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("Simulated grant audit failure")

    monkeypatch.setattr(
        admin_service,
        "_add_grant_audit_event",
        fail_audit,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated grant audit failure",
    ):
        await _bootstrap(factory, user_id)

    async with factory() as session:
        identity = await session.scalar(
            select(PlatformOperatorIdentity).where(
                PlatformOperatorIdentity.user_id == user_id,
            )
        )

        grant = await session.scalar(
            select(PlatformOperatorGrant).where(
                PlatformOperatorGrant.user_id == user_id,
            )
        )

        events = (
            await session.scalars(
                select(PlatformOperatorAuditEvent).where(
                    PlatformOperatorAuditEvent.target_user_id == user_id,
                )
            )
        ).all()

    assert identity is None
    assert grant is None
    assert events == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("active", "deleted"),
    [
        (False, False),
        (True, True),
    ],
)
async def test_unavailable_user_cannot_become_first_operator(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
    active: bool,
    deleted: bool,
):
    factory = operator_bootstrap_session_factory

    user_id = await _make_user(
        factory,
        active=active,
        deleted=deleted,
    )

    with pytest.raises(PlatformOperatorUserUnavailableError):
        await _bootstrap(factory, user_id)

    async with factory() as session:
        identity = await session.scalar(
            select(PlatformOperatorIdentity).where(
                PlatformOperatorIdentity.user_id == user_id,
            )
        )

        grant = await session.scalar(
            select(PlatformOperatorGrant).where(
                PlatformOperatorGrant.user_id == user_id,
            )
        )

    assert identity is None
    assert grant is None


@pytest.mark.asyncio
async def test_expired_requested_grant_is_rejected(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory)

    async with factory() as session:
        user_email = await session.scalar(select(User.email).where(User.id == user_id))
    assert user_email is not None

    with pytest.raises(ValueError, match="future"):
        await admin_service.bootstrap_first_platform_operator(
            user_id=user_id,
            issuer="https://issuer.example/",
            subject=f"auth0|{uuid4().hex}",
            auth0_verified_email=user_email,
            expires_at=datetime.now(UTC) - timedelta(minutes=5),
            session_factory=factory,
        )

    async with factory() as session:
        identity = await session.scalar(
            select(PlatformOperatorIdentity).where(
                PlatformOperatorIdentity.user_id == user_id,
            )
        )

        grant = await session.scalar(
            select(PlatformOperatorGrant).where(
                PlatformOperatorGrant.user_id == user_id,
            )
        )

    assert identity is None
    assert grant is None


@pytest.mark.asyncio
async def test_bootstrap_accepts_matching_normalized_email(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory)

    async with factory() as session:
        user_email = await session.scalar(select(User.email).where(User.id == user_id))
    assert user_email is not None

    identity_id, grant_id = await admin_service.bootstrap_first_platform_operator(
        user_id=user_id,
        issuer="https://issuer.example/",
        subject=f"auth0|{uuid4().hex}",
        auth0_verified_email=f"  {user_email.upper()}  ",
        expires_at=datetime.now(UTC) + timedelta(days=30),
        session_factory=factory,
    )

    assert identity_id is not None
    assert grant_id is not None


@pytest.mark.asyncio
async def test_bootstrap_rejects_mismatched_email_without_creating_records(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
):
    factory = operator_bootstrap_session_factory
    user_id = await _make_user(factory)

    with pytest.raises(PlatformOperatorIdentityEmailMismatchError):
        await _bootstrap(
            factory,
            user_id,
            auth0_verified_email="wrong-person@example.test",
        )

    async with factory() as session:
        identities = (
            await session.scalars(
                select(PlatformOperatorIdentity).where(
                    PlatformOperatorIdentity.user_id == user_id,
                )
            )
        ).all()
        grants = (
            await session.scalars(
                select(PlatformOperatorGrant).where(
                    PlatformOperatorGrant.user_id == user_id,
                )
            )
        ).all()
        events = (
            await session.scalars(
                select(PlatformOperatorAuditEvent).where(
                    PlatformOperatorAuditEvent.target_user_id == user_id,
                )
            )
        ).all()

    assert identities == []
    assert grants == []
    assert events == []
