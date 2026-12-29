"""Internal administration services for platform operator identities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import async_session_factory
from app.models.platform_operator import (
    PlatformOperatorAuditEvent,
    PlatformOperatorAuditEventType,
    PlatformOperatorGrant,
    PlatformOperatorIdentity,
    PlatformOperatorPermission,
)
from app.models.user import User

SessionFactory = async_sessionmaker[AsyncSession]


class PlatformOperatorAdminError(Exception):
    """Base exception for platform operator administration."""


class PlatformOperatorUserUnavailableError(PlatformOperatorAdminError):
    """The requested SupportFlow user does not exist or is inactive."""


class PlatformOperatorIdentityNotFoundError(PlatformOperatorAdminError):
    """The requested platform operator identity does not exist."""


class PlatformOperatorConflictError(PlatformOperatorAdminError):
    """The requested identity operation conflicts with existing state."""


class PlatformOperatorIdentityEmailMismatchError(PlatformOperatorAdminError):
    """The verified Auth0 email does not match the SupportFlow user's email."""


class PlatformOperatorGrantNotFoundError(PlatformOperatorAdminError):
    """The requested platform permission grant does not exist."""


class PlatformOperatorGrantConflictError(PlatformOperatorAdminError):
    """The requested grant operation conflicts with the current grant state."""


def _validate_grant_expiry(expires_at: datetime) -> None:
    """Require a timezone-aware expiration timestamp."""

    if not isinstance(expires_at, datetime):
        raise TypeError("expires_at must be a datetime.")

    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise ValueError("expires_at must be timezone-aware.")


async def _require_active_operator_identity(
    session: AsyncSession,
    user_id: UUID,
) -> PlatformOperatorIdentity:
    """Require at least one enabled external operator identity."""

    identity = await session.scalar(
        select(PlatformOperatorIdentity)
        .where(
            PlatformOperatorIdentity.user_id == user_id,
            PlatformOperatorIdentity.disabled_at.is_(None),
        )
        .limit(1)
        .with_for_update()
    )

    if identity is None:
        raise PlatformOperatorIdentityNotFoundError(
            "An enabled platform operator identity is required."
        )

    return identity


def _add_grant_audit_event(
    session: AsyncSession,
    *,
    actor_user_id: UUID,
    grant: PlatformOperatorGrant,
    event_type: PlatformOperatorAuditEventType,
    details: dict,
) -> None:
    """Append an immutable platform grant audit event."""

    session.add(
        PlatformOperatorAuditEvent(
            actor_user_id=actor_user_id,
            target_user_id=grant.user_id,
            event_type=event_type.value,
            details={
                "grant_id": str(grant.id),
                "permission": grant.permission,
                **details,
            },
        )
    )


async def create_platform_operator_grant(
    *,
    user_id: UUID,
    actor_user_id: UUID,
    permission: PlatformOperatorPermission,
    expires_at: datetime,
    session_factory: SessionFactory | None = None,
) -> UUID:
    """Create a grant or renew an expired/revoked grant.

    This is an internal administrative operation, not a public endpoint.
    """

    if not isinstance(permission, PlatformOperatorPermission):
        raise TypeError("permission must be a PlatformOperatorPermission.")

    _validate_grant_expiry(expires_at)

    factory = session_factory or async_session_factory

    try:
        async with factory() as session, session.begin():
            now = await _database_now(session)

            if expires_at <= now:
                raise ValueError("expires_at must be in the future.")

            await _require_active_user(session, actor_user_id)
            await _require_active_user(session, user_id)
            await _require_active_operator_identity(session, user_id)

            grant = await session.scalar(
                select(PlatformOperatorGrant)
                .where(
                    PlatformOperatorGrant.user_id == user_id,
                    PlatformOperatorGrant.permission == permission.value,
                )
                .with_for_update()
            )

            if grant is None:
                grant = PlatformOperatorGrant(
                    user_id=user_id,
                    permission=permission.value,
                    granted_by_user_id=actor_user_id,
                    granted_at=now,
                    expires_at=expires_at,
                )
                event_type = PlatformOperatorAuditEventType.GRANT_CREATED
                details = {
                    "expires_at": expires_at.isoformat(),
                }

            else:
                # Do not silently replace a currently valid grant.
                if grant.revoked_at is None and grant.expires_at > now:
                    raise PlatformOperatorGrantConflictError(
                        "An active grant already exists."
                    )

                details = {
                    "previous_expires_at": grant.expires_at.isoformat(),
                    "previous_revoked_at": (
                        grant.revoked_at.isoformat()
                        if grant.revoked_at is not None
                        else None
                    ),
                    "expires_at": expires_at.isoformat(),
                    "renewed": True,
                }

                grant.granted_by_user_id = actor_user_id
                grant.granted_at = now
                grant.expires_at = expires_at
                grant.revoked_at = None
                grant.revoked_by_user_id = None

                event_type = PlatformOperatorAuditEventType.GRANT_UPDATED

            session.add(grant)
            await session.flush()

            _add_grant_audit_event(
                session,
                actor_user_id=actor_user_id,
                grant=grant,
                event_type=event_type,
                details=details,
            )

            await session.flush()
            grant_id = grant.id

        return grant_id

    except IntegrityError as exc:
        original = getattr(exc, "orig", None)
        diagnostic = getattr(original, "diag", None)
        constraint_name = getattr(diagnostic, "constraint_name", None)

        if constraint_name == "uq_platform_operator_grants_user_permission":
            raise PlatformOperatorGrantConflictError(
                "A grant for this user and permission already exists."
            ) from exc

        raise


async def update_platform_operator_grant(
    *,
    grant_id: UUID,
    actor_user_id: UUID,
    expires_at: datetime,
    session_factory: SessionFactory | None = None,
) -> UUID:
    """Update an existing, non-revoked grant's expiration."""

    _validate_grant_expiry(expires_at)
    factory = session_factory or async_session_factory

    async with factory() as session, session.begin():
        # Serialize grant updates with revocation and identity disabling.
        await session.execute(
            select(func.pg_advisory_xact_lock(_OPERATOR_MANAGEMENT_LOCK_KEY))
        )

        now = await _database_now(session)

        if expires_at <= now:
            raise ValueError("expires_at must be in the future.")

        await _require_active_user(session, actor_user_id)

        grant = await session.scalar(
            select(PlatformOperatorGrant)
            .where(PlatformOperatorGrant.id == grant_id)
            .with_for_update()
        )

        if grant is None:
            raise PlatformOperatorGrantNotFoundError(
                "Platform operator grant was not found."
            )

        if grant.revoked_at is not None:
            raise PlatformOperatorGrantConflictError(
                "A revoked grant cannot be updated. Renew it instead."
            )

        previous_expiry = grant.expires_at

        if previous_expiry == expires_at:
            return grant.id

        # Protect the final active platform management grant.
        if (
            grant.permission == PlatformOperatorPermission.OPERATORS_MANAGE.value
            and expires_at < previous_expiry
            and not await _has_other_active_operator_manager(
                session,
                now=expires_at,
                exclude_grant_id=grant.id,
            )
        ):
            raise PlatformOperatorGrantConflictError(
                "Cannot shorten the final active platform operator management grant."
            )

        grant.expires_at = expires_at

        _add_grant_audit_event(
            session,
            actor_user_id=actor_user_id,
            grant=grant,
            event_type=PlatformOperatorAuditEventType.GRANT_UPDATED,
            details={
                "previous_expires_at": previous_expiry.isoformat(),
                "expires_at": expires_at.isoformat(),
            },
        )

        await session.flush()
        result_id = grant.id

    return result_id


_OPERATOR_MANAGEMENT_LOCK_KEY = 0x535550504F52544D


async def _has_other_active_operator_manager(
    session: AsyncSession,
    *,
    now: datetime,
    exclude_identity_id: UUID | None = None,
    exclude_grant_id: UUID | None = None,
) -> bool:
    """Return True if another enabled identity holds an active operators_manage grant."""

    stmt = (
        select(PlatformOperatorIdentity.id)
        .join(User, User.id == PlatformOperatorIdentity.user_id)
        .join(
            PlatformOperatorGrant,
            PlatformOperatorGrant.user_id == PlatformOperatorIdentity.user_id,
        )
        .where(
            PlatformOperatorIdentity.disabled_at.is_(None),
            User.deleted_at.is_(None),
            User.is_active.is_(True),
            PlatformOperatorGrant.permission
            == PlatformOperatorPermission.OPERATORS_MANAGE.value,
            PlatformOperatorGrant.granted_at <= now,
            PlatformOperatorGrant.expires_at > now,
            PlatformOperatorGrant.revoked_at.is_(None),
        )
        .limit(1)
    )

    if exclude_identity_id is not None:
        stmt = stmt.where(PlatformOperatorIdentity.id != exclude_identity_id)

    if exclude_grant_id is not None:
        stmt = stmt.where(PlatformOperatorGrant.id != exclude_grant_id)

    return (await session.scalar(stmt)) is not None


async def revoke_platform_operator_grant(
    *,
    grant_id: UUID,
    actor_user_id: UUID,
    session_factory: SessionFactory | None = None,
) -> UUID:
    """Revoke a grant and append its audit event."""

    factory = session_factory or async_session_factory

    async with factory() as session, session.begin():
        await session.execute(
            select(func.pg_advisory_xact_lock(_OPERATOR_MANAGEMENT_LOCK_KEY))
        )
        now = await _database_now(session)

        await _require_active_user(session, actor_user_id)

        grant = await session.scalar(
            select(PlatformOperatorGrant)
            .where(PlatformOperatorGrant.id == grant_id)
            .with_for_update()
        )

        if grant is None:
            raise PlatformOperatorGrantNotFoundError(
                "Platform operator grant was not found."
            )

        # Repeated revocation is idempotent.
        if grant.revoked_at is not None:
            return grant.id

        if (
            grant.permission == PlatformOperatorPermission.OPERATORS_MANAGE.value
            and not await _has_other_active_operator_manager(
                session,
                now=now,
                exclude_grant_id=grant.id,
            )
        ):
            raise PlatformOperatorGrantConflictError(
                "Cannot revoke the final active platform operator management grant."
            )

        grant.revoked_at = now
        grant.revoked_by_user_id = actor_user_id

        _add_grant_audit_event(
            session,
            actor_user_id=actor_user_id,
            grant=grant,
            event_type=PlatformOperatorAuditEventType.GRANT_REVOKED,
            details={
                "revoked_at": now.isoformat(),
            },
        )

        await session.flush()
        result_id = grant.id

    return result_id


async def _database_now(session: AsyncSession):
    """Read the authoritative database timestamp."""

    now = await session.scalar(select(func.now()))

    if now is None:
        raise RuntimeError("Could not retrieve the database timestamp.")

    return now


async def _require_active_user(
    session: AsyncSession,
    user_id: UUID,
) -> User:
    """Resolve an active, non-deleted SupportFlow user."""

    stmt = select(User).where(
        User.id == user_id,
        User.deleted_at.is_(None),
        User.is_active.is_(True),
    )

    user = await session.scalar(stmt)

    if user is None:
        raise PlatformOperatorUserUnavailableError(
            "The specified SupportFlow user is unavailable."
        )

    return user


def _add_identity_audit_event(
    session: AsyncSession,
    *,
    actor_user_id: UUID,
    identity: PlatformOperatorIdentity,
    event_type: PlatformOperatorAuditEventType,
) -> None:
    """Append an immutable identity administration audit event."""

    session.add(
        PlatformOperatorAuditEvent(
            actor_user_id=actor_user_id,
            target_user_id=identity.user_id,
            event_type=event_type.value,
            details={
                "identity_id": str(identity.id),
                "issuer": identity.issuer,
                "subject": identity.subject,
            },
        )
    )


def _is_identity_unique_violation(exc: IntegrityError) -> bool:
    """Identify a duplicate issuer/subject database constraint violation."""

    original = getattr(exc, "orig", None)
    diagnostic = getattr(original, "diag", None)
    constraint_name = getattr(diagnostic, "constraint_name", None)

    return constraint_name == "uq_platform_operator_identities_issuer_subject"


async def link_platform_operator_identity(
    *,
    user_id: UUID,
    actor_user_id: UUID,
    issuer: str,
    subject: str,
    session_factory: SessionFactory | None = None,
) -> UUID:
    """Link a trusted Auth0 issuer/subject pair to an existing SupportFlow user.

    This is an internal administrative operation. Do not expose it as a
    public self-registration endpoint.
    """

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
        raise ValueError("Invalid OIDC issuer or subject.")

    factory = session_factory or async_session_factory

    try:
        async with factory() as session, session.begin():
            await _require_active_user(session, actor_user_id)
            await _require_active_user(session, user_id)

            existing = await session.scalar(
                select(PlatformOperatorIdentity)
                .where(
                    PlatformOperatorIdentity.issuer == issuer,
                    PlatformOperatorIdentity.subject == subject,
                )
                .with_for_update()
            )

            if existing is not None:
                raise PlatformOperatorConflictError(
                    "This external identity is already provisioned."
                )

            identity = PlatformOperatorIdentity(
                user_id=user_id,
                issuer=issuer,
                subject=subject,
            )

            session.add(identity)
            await session.flush()

            _add_identity_audit_event(
                session,
                actor_user_id=actor_user_id,
                identity=identity,
                event_type=PlatformOperatorAuditEventType.IDENTITY_LINKED,
            )

            await session.flush()

            identity_id = identity.id

        return identity_id

    except IntegrityError as exc:
        if _is_identity_unique_violation(exc):
            raise PlatformOperatorConflictError(
                "This external identity is already provisioned."
            ) from exc

        raise


async def set_platform_operator_identity_disabled(
    *,
    identity_id: UUID,
    actor_user_id: UUID,
    disabled: bool,
    session_factory: SessionFactory | None = None,
) -> UUID:
    """Disable or re-enable a provisioned platform operator identity."""

    if not isinstance(disabled, bool):
        raise TypeError("disabled must be a boolean.")

    factory = session_factory or async_session_factory

    async with factory() as session, session.begin():
        if disabled:
            await session.execute(
                select(func.pg_advisory_xact_lock(_OPERATOR_MANAGEMENT_LOCK_KEY))
            )
        now = await _database_now(session)

        await _require_active_user(session, actor_user_id)

        identity = await session.scalar(
            select(PlatformOperatorIdentity)
            .where(PlatformOperatorIdentity.id == identity_id)
            .with_for_update()
        )

        if identity is None:
            raise PlatformOperatorIdentityNotFoundError(
                "Platform operator identity was not found."
            )

        currently_disabled = identity.disabled_at is not None

        # Repeated requests are safe and do not generate duplicate events.
        if currently_disabled == disabled:
            return identity.id

        if disabled and not await _has_other_active_operator_manager(
            session,
            now=now,
            exclude_identity_id=identity.id,
        ):
            raise PlatformOperatorConflictError(
                "Cannot disable the final active platform operator management identity."
            )

        identity.disabled_at = now if disabled else None

        event_type = (
            PlatformOperatorAuditEventType.IDENTITY_DISABLED
            if disabled
            else PlatformOperatorAuditEventType.IDENTITY_REENABLED
        )

        _add_identity_audit_event(
            session,
            actor_user_id=actor_user_id,
            identity=identity,
            event_type=event_type,
        )

        await session.flush()

        identity_id_result = identity.id

    return identity_id_result


# A fixed PostgreSQL advisory-lock key reserved for first-operator bootstrap.
# Do not reuse this key for unrelated application locks.
_FIRST_OPERATOR_BOOTSTRAP_LOCK_KEY = 0x535550504F52544F


async def bootstrap_first_platform_operator(
    *,
    user_id: UUID,
    issuer: str,
    subject: str,
    auth0_verified_email: str,
    expires_at: datetime,
    session_factory: SessionFactory | None = None,
) -> tuple[UUID, UUID]:
    """Atomically provision the first platform operator.

    The verified OIDC issuer/subject and verified email must come from the
    trusted token verifier. The candidate user is also recorded as the audit
    actor.
    """

    if not isinstance(user_id, UUID):
        raise TypeError("user_id must be a UUID.")

    _validate_grant_expiry(expires_at)

    if (
        not isinstance(auth0_verified_email, str)
        or not auth0_verified_email.strip()
        or len(auth0_verified_email) > 320
    ):
        raise ValueError("Invalid verified Auth0 email.")

    normalized_auth0_email = auth0_verified_email.strip().casefold()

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
        raise ValueError("Invalid OIDC issuer or subject.")

    factory = session_factory or async_session_factory
    permission = PlatformOperatorPermission.OPERATORS_MANAGE

    try:
        async with factory() as session, session.begin():
            # Serialize all first-operator bootstrap attempts across
            # database connections and application processes.
            await session.execute(
                select(func.pg_advisory_xact_lock(_FIRST_OPERATOR_BOOTSTRAP_LOCK_KEY))
            )

            now = await _database_now(session)

            if expires_at <= now:
                raise ValueError("expires_at must be in the future.")

            # Only an existing, active, non-deleted and verified user
            # can become the first platform operator.
            user = await _require_active_user(session, user_id)

            if not user.is_verified:
                raise PlatformOperatorUserUnavailableError(
                    "The specified SupportFlow user must already be verified."
                )

            if normalized_auth0_email != user.email.strip().casefold():
                raise PlatformOperatorIdentityEmailMismatchError(
                    "The verified Auth0 email does not match the SupportFlow user."
                )

            # Reject every historical management grant, including
            # expired and revoked grants.
            existing_grant = await session.scalar(
                select(PlatformOperatorGrant.id)
                .where(PlatformOperatorGrant.permission == permission.value)
                .limit(1)
            )

            if existing_grant is not None:
                raise PlatformOperatorConflictError(
                    "First platform operator bootstrap has already been used."
                )

            # The append-only audit history also prevents bootstrap
            # from being repeated if a grant row is later removed.
            grant_audit_event = await session.scalar(
                select(PlatformOperatorAuditEvent.id)
                .where(
                    PlatformOperatorAuditEvent.event_type.in_(
                        [
                            PlatformOperatorAuditEventType.GRANT_CREATED.value,
                            PlatformOperatorAuditEventType.GRANT_UPDATED.value,
                            PlatformOperatorAuditEventType.GRANT_REVOKED.value,
                        ]
                    ),
                    PlatformOperatorAuditEvent.details.contains(
                        {"permission": permission.value}
                    ),
                )
                .limit(1)
            )

            if grant_audit_event is not None:
                raise PlatformOperatorConflictError(
                    "Platform operator management grant history already exists."
                )

            # Do not silently adopt or replace an existing external identity.
            existing_identity = await session.scalar(
                select(PlatformOperatorIdentity.id)
                .where(
                    PlatformOperatorIdentity.issuer == issuer,
                    PlatformOperatorIdentity.subject == subject,
                )
                .with_for_update()
                .limit(1)
            )

            if existing_identity is not None:
                raise PlatformOperatorConflictError(
                    "This external identity is already provisioned."
                )

            # The bootstrap candidate is the real actor and target.
            identity = PlatformOperatorIdentity(
                user_id=user_id,
                issuer=issuer,
                subject=subject,
            )

            session.add(identity)
            await session.flush()

            _add_identity_audit_event(
                session,
                actor_user_id=user_id,
                identity=identity,
                event_type=PlatformOperatorAuditEventType.IDENTITY_LINKED,
            )

            grant = PlatformOperatorGrant(
                user_id=user_id,
                permission=permission.value,
                granted_by_user_id=user_id,
                granted_at=now,
                expires_at=expires_at,
            )

            session.add(grant)
            await session.flush()

            _add_grant_audit_event(
                session,
                actor_user_id=user_id,
                grant=grant,
                event_type=PlatformOperatorAuditEventType.GRANT_CREATED,
                details={
                    "source": "first_platform_operator_bootstrap",
                    "expires_at": expires_at.isoformat(),
                },
            )

            # Flush both audit records before committing.
            await session.flush()

            result = (identity.id, grant.id)

        # The transaction has committed successfully at this point.
        return result

    except IntegrityError as exc:
        original = getattr(exc, "orig", None)
        diagnostic = getattr(original, "diag", None)
        constraint_name = getattr(diagnostic, "constraint_name", None)

        if (
            _is_identity_unique_violation(exc)
            or constraint_name == "uq_platform_operator_grants_user_permission"
        ):
            raise PlatformOperatorConflictError(
                "First platform operator bootstrap conflicts with existing state."
            ) from exc

        raise


@dataclass(frozen=True, slots=True)
class PlatformOperatorIdentityRecord:
    """Read-only summary of a provisioned platform operator identity."""

    id: UUID
    user_id: UUID
    issuer: str
    subject: str
    last_seen_at: datetime | None
    disabled_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PlatformOperatorGrantRecord:
    """Read-only summary of a platform operator permission grant."""

    id: UUID
    user_id: UUID
    permission: str
    granted_by_user_id: UUID
    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    revoked_by_user_id: UUID | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PlatformOperatorRecord:
    """Read-only summary of a platform operator, identities, and grants."""

    user_id: UUID
    email: str
    full_name: str
    is_active: bool
    identities: tuple[PlatformOperatorIdentityRecord, ...]
    grants: tuple[PlatformOperatorGrantRecord, ...]


async def list_platform_operators(
    *,
    session_factory: SessionFactory | None = None,
) -> list[PlatformOperatorRecord]:
    """List platform operators with their external identities and grants."""

    factory = session_factory or async_session_factory

    async with factory() as session:
        identities_result = await session.scalars(
            select(PlatformOperatorIdentity).order_by(
                PlatformOperatorIdentity.created_at.asc(),
                PlatformOperatorIdentity.id.asc(),
            )
        )
        identities = list(identities_result)

        grants_result = await session.scalars(
            select(PlatformOperatorGrant).order_by(
                PlatformOperatorGrant.created_at.asc(),
                PlatformOperatorGrant.id.asc(),
            )
        )
        grants = list(grants_result)

        user_ids = {identity.user_id for identity in identities} | {
            grant.user_id for grant in grants
        }
        if not user_ids:
            return []

        users_result = await session.scalars(
            select(User)
            .where(User.id.in_(user_ids))
            .order_by(User.created_at.asc(), User.id.asc())
        )
        users = list(users_result)

    identities_by_user: dict[UUID, list[PlatformOperatorIdentityRecord]] = {}
    for identity in identities:
        identities_by_user.setdefault(identity.user_id, []).append(
            PlatformOperatorIdentityRecord(
                id=identity.id,
                user_id=identity.user_id,
                issuer=identity.issuer,
                subject=identity.subject,
                last_seen_at=identity.last_seen_at,
                disabled_at=identity.disabled_at,
                created_at=identity.created_at,
                updated_at=identity.updated_at,
            )
        )

    grants_by_user: dict[UUID, list[PlatformOperatorGrantRecord]] = {}
    for grant in grants:
        grants_by_user.setdefault(grant.user_id, []).append(
            PlatformOperatorGrantRecord(
                id=grant.id,
                user_id=grant.user_id,
                permission=grant.permission,
                granted_by_user_id=grant.granted_by_user_id,
                granted_at=grant.granted_at,
                expires_at=grant.expires_at,
                revoked_at=grant.revoked_at,
                revoked_by_user_id=grant.revoked_by_user_id,
                created_at=grant.created_at,
                updated_at=grant.updated_at,
            )
        )

    return [
        PlatformOperatorRecord(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            is_active=user.is_active,
            identities=tuple(identities_by_user.get(user.id, ())),
            grants=tuple(grants_by_user.get(user.id, ())),
        )
        for user in users
    ]


__all__ = [
    "PlatformOperatorAdminError",
    "PlatformOperatorConflictError",
    "PlatformOperatorGrantConflictError",
    "PlatformOperatorGrantNotFoundError",
    "PlatformOperatorGrantRecord",
    "PlatformOperatorIdentityEmailMismatchError",
    "PlatformOperatorIdentityNotFoundError",
    "PlatformOperatorIdentityRecord",
    "PlatformOperatorRecord",
    "PlatformOperatorUserUnavailableError",
    "bootstrap_first_platform_operator",
    "create_platform_operator_grant",
    "link_platform_operator_identity",
    "list_platform_operators",
    "revoke_platform_operator_grant",
    "set_platform_operator_identity_disabled",
    "update_platform_operator_grant",
]
