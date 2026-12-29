"""Database models for platform-level operator identity, permissions, and audit."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class PlatformOperatorPermission(StrEnum):
    """Permissions available to explicitly authorized platform operators."""

    PURGE_PREVIEW = "knowledge_archive:purge_preview"
    PURGE_EXECUTE = "knowledge_archive:purge_execute"
    PURGE_APPROVE = "knowledge_archive:purge_approve"
    OPERATORS_MANAGE = "platform:operators_manage"


class PlatformOperatorAuditEventType(StrEnum):
    """Supported platform operator administration audit events."""

    IDENTITY_LINKED = "identity_linked"
    IDENTITY_DISABLED = "identity_disabled"
    IDENTITY_REENABLED = "identity_reenabled"
    GRANT_CREATED = "grant_created"
    GRANT_UPDATED = "grant_updated"
    GRANT_REVOKED = "grant_revoked"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_APPROVED = "approval_approved"
    APPROVAL_REJECTED = "approval_rejected"
    APPROVAL_REVOKED = "approval_revoked"
    APPROVAL_CONSUMED = "approval_consumed"
    APPROVAL_EXPIRED = "approval_expired"


class PlatformOperatorIdentity(
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Map a verified external OIDC identity to a SupportFlow user.

    External identity matching uses the exact issuer and subject pair.
    Email addresses are deliberately not used as identity keys.
    """

    __tablename__ = "platform_operator_identities"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    issuer: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
    )

    subject: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    disabled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "issuer",
            "subject",
            name="uq_platform_operator_identities_issuer_subject",
        ),
        Index(
            "ix_platform_operator_identities_user_id",
            "user_id",
        ),
        CheckConstraint(
            "length(trim(issuer)) > 0",
            name="issuer_not_empty",
        ),
        CheckConstraint(
            "length(trim(subject)) > 0",
            name="subject_not_empty",
        ),
    )

    @validates("issuer", "subject")
    def validate_identity_value(self, key: str, value: str) -> str:
        """Reject empty identity values without normalizing their contents."""
        if not isinstance(value, str):
            raise TypeError(f"{key} must be a string")

        if not value or not value.strip():
            raise ValueError(f"{key} cannot be empty")

        # OIDC issuer and subject values are case-sensitive identifiers.
        return value


class PlatformOperatorGrant(
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Store the current explicit platform permission grant for a user.

    Grant and revocation history is preserved separately in
    PlatformOperatorAuditEvent.
    """

    __tablename__ = "platform_operator_grants"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    permission: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    granted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    revoked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "permission",
            name="uq_platform_operator_grants_user_permission",
        ),
        CheckConstraint(
            "permission IN "
            "('knowledge_archive:purge_preview', "
            "'knowledge_archive:purge_execute', "
            "'knowledge_archive:purge_approve', "
            "'platform:operators_manage')",
            name="permission_valid",
        ),
        CheckConstraint(
            "expires_at > granted_at",
            name="expiry_after_grant",
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revoked_by_user_id IS NULL)",
            name="revocation_fields_consistent",
        ),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= granted_at",
            name="revocation_after_grant",
        ),
        Index(
            "ix_platform_operator_grants_expiry",
            "expires_at",
        ),
    )

    @validates("permission")
    def validate_permission(self, key: str, value: str) -> str:
        """Reject permissions not explicitly supported by the application."""
        normalized = (
            value.value if isinstance(value, PlatformOperatorPermission) else value
        )

        if not isinstance(normalized, str):
            raise TypeError("permission must be a string")

        allowed = {permission.value for permission in PlatformOperatorPermission}

        if normalized not in allowed:
            raise ValueError(f"Invalid platform operator permission: {normalized!r}")

        return normalized


class PlatformOperatorAuditEvent(
    UUIDPrimaryKeyMixin,
    Base,
):
    """Record platform operator administration and authorization events.

    Audit records intentionally have no updated_at column.
    PostgreSQL triggers installed by the Alembic migration reject
    UPDATE, DELETE, and TRUNCATE operations.
    """

    __tablename__ = "platform_operator_audit_events"

    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )

    event_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    details: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=None,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN "
            "('identity_linked', 'identity_disabled', 'identity_reenabled', "
            "'grant_created', 'grant_updated', 'grant_revoked', "
            "'approval_requested', 'approval_approved', "
            "'approval_rejected', 'approval_revoked', "
            "'approval_consumed', 'approval_expired')",
            name="event_type_valid",
        ),
        CheckConstraint(
            "details IS NULL OR jsonb_typeof(details) = 'object'",
            name="details_must_be_object",
        ),
        Index(
            "ix_platform_operator_audit_events_actor_created",
            "actor_user_id",
            "created_at",
        ),
        Index(
            "ix_platform_operator_audit_events_target_created",
            "target_user_id",
            "created_at",
        ),
        Index(
            "ix_platform_operator_audit_events_event_created",
            "event_type",
            "created_at",
        ),
    )

    @validates("event_type")
    def validate_event_type(self, key: str, value: str) -> str:
        """Validate platform operator audit event types."""
        normalized = (
            value.value if isinstance(value, PlatformOperatorAuditEventType) else value
        )

        allowed = {event.value for event in PlatformOperatorAuditEventType}

        if not isinstance(normalized, str) or normalized not in allowed:
            raise ValueError(f"Invalid platform operator audit event: {value!r}")

        return normalized

    @validates("details")
    def validate_details(
        self,
        key: str,
        value: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Ensure event details are JSON-compatible objects."""
        if value is not None and not isinstance(value, dict):
            raise TypeError("Audit event details must be a dictionary or None")

        return value
