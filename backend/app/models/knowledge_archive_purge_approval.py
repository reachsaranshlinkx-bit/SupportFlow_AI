"""Database model for controlled knowledge archive purge approvals."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeArchivePurgeOperation(StrEnum):
    """Operations that can receive an explicit archive purge approval."""

    SOURCE_OPERATION_PURGE = "source_operation_purge"


class KnowledgeArchivePurgeApprovalStatus(StrEnum):
    """Lifecycle states for a purge approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"
    CONSUMED = "consumed"
    EXPIRED = "expired"


class KnowledgeArchivePurgeApproval(
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Store approval for purging source-operation rows from one archive batch.

    Approval records are retained after rejection, revocation, consumption,
    or expiration. Transactional approval consumption will be implemented
    by the purge authorization service in a later milestone.
    """

    __tablename__ = "knowledge_archive_purge_approvals"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_document_upload_archive_batches.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    operation: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=KnowledgeArchivePurgeOperation.SOURCE_OPERATION_PURGE.value,
        server_default=text("'source_operation_purge'"),
    )

    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    request_reason: Mapped[str] = mapped_column(
        String(1000),
        nullable=False,
    )

    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=KnowledgeArchivePurgeApprovalStatus.PENDING.value,
        server_default=text("'pending'"),
    )

    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )

    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    rejected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )

    rejected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    revoked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    consumed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    expired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    __table_args__ = (
        CheckConstraint(
            "operation IN ('source_operation_purge')",
            name="operation_valid",
        ),
        CheckConstraint(
            "status IN "
            "('pending', 'approved', 'rejected', 'revoked', 'consumed', 'expired')",
            name="status_valid",
        ),
        CheckConstraint(
            "length(trim(request_reason)) > 0",
            name="request_reason_not_empty",
        ),
        CheckConstraint(
            "(approved_by_user_id IS NULL AND approved_at IS NULL "
            "AND expires_at IS NULL) OR "
            "(approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL "
            "AND expires_at IS NOT NULL AND expires_at > approved_at)",
            name="approval_fields_consistent",
        ),
        CheckConstraint(
            "(rejected_by_user_id IS NULL) = (rejected_at IS NULL)",
            name="rejection_fields_consistent",
        ),
        CheckConstraint(
            "(revoked_by_user_id IS NULL) = (revoked_at IS NULL)",
            name="revocation_fields_consistent",
        ),
        CheckConstraint(
            "(consumed_by_user_id IS NULL) = (consumed_at IS NULL)",
            name="consumption_fields_consistent",
        ),
        CheckConstraint(
            "(expired_at IS NULL) OR "
            "(expires_at IS NOT NULL AND expired_at >= expires_at)",
            name="expiration_fields_consistent",
        ),
        CheckConstraint(
            "consumed_by_user_id IS NULL OR approved_by_user_id IS NULL "
            "OR consumed_by_user_id <> approved_by_user_id",
            name="approver_executor_different",
        ),
        CheckConstraint(
            "(status = 'pending' "
            "AND approved_by_user_id IS NULL "
            "AND rejected_by_user_id IS NULL "
            "AND revoked_by_user_id IS NULL "
            "AND consumed_by_user_id IS NULL "
            "AND expired_at IS NULL) "
            "OR "
            "(status = 'approved' "
            "AND approved_by_user_id IS NOT NULL "
            "AND rejected_by_user_id IS NULL "
            "AND revoked_by_user_id IS NULL "
            "AND consumed_by_user_id IS NULL "
            "AND expired_at IS NULL) "
            "OR "
            "(status = 'rejected' "
            "AND rejected_by_user_id IS NOT NULL "
            "AND approved_by_user_id IS NULL "
            "AND revoked_by_user_id IS NULL "
            "AND consumed_by_user_id IS NULL "
            "AND expired_at IS NULL) "
            "OR "
            "(status = 'revoked' "
            "AND revoked_by_user_id IS NOT NULL "
            "AND rejected_by_user_id IS NULL "
            "AND consumed_by_user_id IS NULL "
            "AND expired_at IS NULL) "
            "OR "
            "(status = 'consumed' "
            "AND approved_by_user_id IS NOT NULL "
            "AND consumed_by_user_id IS NOT NULL "
            "AND rejected_by_user_id IS NULL "
            "AND revoked_by_user_id IS NULL "
            "AND expired_at IS NULL) "
            "OR "
            "(status = 'expired' "
            "AND approved_by_user_id IS NOT NULL "
            "AND expired_at IS NOT NULL "
            "AND rejected_by_user_id IS NULL "
            "AND revoked_by_user_id IS NULL "
            "AND consumed_by_user_id IS NULL)",
            name="status_fields_consistent",
        ),
        Index(
            "uq_knowledge_archive_purge_approvals_active_batch_op",
            "batch_id",
            "operation",
            unique=True,
            postgresql_where=text("status IN ('pending', 'approved')"),
        ),
        Index(
            "ix_knowledge_archive_purge_approvals_status_expiry",
            "status",
            "expires_at",
        ),
        Index(
            "ix_knowledge_archive_purge_approvals_requester_created",
            "requested_by_user_id",
            "created_at",
        ),
    )

    @validates("operation")
    def validate_operation(self, key: str, value: str) -> str:
        """Validate the supported purge operation."""
        normalized = (
            value.value if isinstance(value, KnowledgeArchivePurgeOperation) else value
        )

        if not isinstance(normalized, str):
            raise TypeError("operation must be a string")

        allowed = {operation.value for operation in KnowledgeArchivePurgeOperation}

        if normalized not in allowed:
            raise ValueError(f"Invalid knowledge archive purge operation: {value!r}")

        return normalized

    @validates("status")
    def validate_status(self, key: str, value: str) -> str:
        """Validate the approval lifecycle status."""
        normalized = (
            value.value
            if isinstance(value, KnowledgeArchivePurgeApprovalStatus)
            else value
        )

        if not isinstance(normalized, str):
            raise TypeError("status must be a string")

        allowed = {status.value for status in KnowledgeArchivePurgeApprovalStatus}

        if normalized not in allowed:
            raise ValueError(f"Invalid purge approval status: {value!r}")

        return normalized

    @validates("request_reason")
    def validate_request_reason(self, key: str, value: str) -> str:
        """Reject an empty or whitespace-only approval reason."""
        if not isinstance(value, str):
            raise TypeError("request_reason must be a string")

        normalized = value.strip()

        if not normalized:
            raise ValueError("Purge approval request reason cannot be empty")

        if len(normalized) > 1000:
            raise ValueError("Purge approval request reason exceeds 1000 characters")

        return normalized
