"""Database models for durable knowledge upload archive operations."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeDocumentUploadArchiveBatchStatus(StrEnum):
    """Lifecycle states for an archive batch."""

    PREPARED = "prepared"
    ARCHIVE_WRITTEN = "archive_written"
    VERIFIED = "verified"
    PURGED = "purged"
    MANUAL_REVIEW = "manual_review"


class KnowledgeDocumentUploadArchiveEventType(StrEnum):
    """Supported archive audit event types."""

    BATCH_PREPARED = "batch_prepared"
    ARCHIVE_WRITTEN = "archive_written"
    ARCHIVE_VERIFIED = "archive_verified"
    PURGE_STARTED = "purge_started"
    PURGE_COMPLETED = "purge_completed"
    RESTORE_COMPLETED = "restore_completed"
    MANUAL_REVIEW_REQUIRED = "manual_review_required"
    BATCH_FAILED = "batch_failed"


class KnowledgeDocumentUploadArchiveBatch(
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Track one durable archive batch and its verification/purge lifecycle."""

    __tablename__ = "knowledge_document_upload_archive_batches"

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
        server_default=text("'prepared'"),
    )

    archive_key: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
    )

    format_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    item_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    completed_item_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    cleaned_item_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    archive_size_bytes: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    records_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    manifest_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    archive_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    verification_attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    last_error_code: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    reason: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    archive_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )

    archive_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "archive_key",
            name="uq_kdoc_upload_archive_batches_archive_key",
        ),
        Index(
            "ix_kdoc_upload_archive_batches_status_created",
            "status",
            "created_at",
        ),
        Index(
            "ix_kdoc_upload_archive_batches_claim",
            "status",
            "archive_lease_expires_at",
            "next_attempt_at",
            "created_at",
            postgresql_where=text(
                "status IN ('prepared', 'archive_written', 'verified')"
            ),
        ),
        CheckConstraint(
            "status IN "
            "('prepared', 'archive_written', 'verified', 'purged', 'manual_review')",
            name="status_valid",
        ),
        CheckConstraint(
            "length(trim(archive_key)) > 0",
            name="archive_key_not_empty",
        ),
        CheckConstraint(
            "format_version >= 1",
            name="format_version_positive",
        ),
        CheckConstraint(
            "item_count >= 0",
            name="item_count_non_negative",
        ),
        CheckConstraint(
            "completed_item_count >= 0 AND cleaned_item_count >= 0",
            name="status_counts_non_negative",
        ),
        CheckConstraint(
            "item_count = completed_item_count + cleaned_item_count",
            name="item_count_matches_status_counts",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="attempt_count_non_negative",
        ),
        CheckConstraint(
            "verification_attempt_count >= 0",
            name="verification_attempt_count_non_negative",
        ),
        CheckConstraint(
            "archive_size_bytes IS NULL OR archive_size_bytes > 0",
            name="archive_size_positive",
        ),
        CheckConstraint(
            "records_sha256 IS NULL OR records_sha256 ~ '^[a-f0-9]{64}$'",
            name="records_sha256_format",
        ),
        CheckConstraint(
            "manifest_sha256 IS NULL OR manifest_sha256 ~ '^[a-f0-9]{64}$'",
            name="manifest_sha256_format",
        ),
        CheckConstraint(
            "archive_sha256 IS NULL OR archive_sha256 ~ '^[a-f0-9]{64}$'",
            name="archive_sha256_format",
        ),
        CheckConstraint(
            "status NOT IN ('archive_written', 'verified', 'purged') OR "
            "(archive_size_bytes IS NOT NULL AND archive_sha256 IS NOT NULL)",
            name="written_archive_has_size_and_checksum",
        ),
        CheckConstraint(
            "status NOT IN ('verified', 'purged') OR "
            "(records_sha256 IS NOT NULL AND manifest_sha256 IS NOT NULL "
            "AND verified_at IS NOT NULL)",
            name="verified_archive_has_verification_data",
        ),
        CheckConstraint(
            "status != 'purged' OR (verified_at IS NOT NULL AND purged_at IS NOT NULL)",
            name="purged_batch_requires_verification",
        ),
        CheckConstraint(
            "(archive_lease_token IS NULL) = (archive_lease_expires_at IS NULL)",
            name="archive_lease_pair",
        ),
        CheckConstraint(
            "(status != 'manual_review') OR next_attempt_at IS NULL",
            name="manual_review_has_no_retry",
        ),
    )


class KnowledgeDocumentUploadArchiveItem(
    UUIDPrimaryKeyMixin,
    Base,
):
    """Temporary immutable snapshot of an upload operation within an archive batch.

    operation_id deliberately has no foreign key to the source upload-operation
    table. The source record must be deletable after successful archive verification.
    """

    __tablename__ = "knowledge_document_upload_archive_items"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "knowledge_document_upload_archive_batches.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    operation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    snapshot_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint(
            "operation_id",
            name="uq_kdoc_upload_archive_items_operation_id",
        ),
        Index(
            "ix_kdoc_upload_archive_items_batch_id",
            "batch_id",
        ),
        CheckConstraint(
            "jsonb_typeof(snapshot) = 'object'",
            name="snapshot_must_be_object",
        ),
        CheckConstraint(
            "snapshot_sha256 ~ '^[a-f0-9]{64}$'",
            name="snapshot_sha256_format",
        ),
    )


class KnowledgeDocumentUploadArchiveEvent(
    UUIDPrimaryKeyMixin,
    Base,
):
    """Append-only audit event for archive lifecycle operations.

    operation_id deliberately has no foreign key to the source upload-operation
    table so audit history survives successful source-record purging.
    """

    __tablename__ = "knowledge_document_upload_archive_events"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "knowledge_document_upload_archive_batches.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    operation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    event_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    details: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        Index(
            "ix_kdoc_upload_archive_events_batch_created",
            "batch_id",
            "created_at",
        ),
        Index(
            "ix_kdoc_upload_archive_events_operation_id",
            "operation_id",
        ),
        CheckConstraint(
            "length(trim(event_type)) > 0",
            name="event_type_not_empty",
        ),
        CheckConstraint(
            "event_type IN "
            "('batch_prepared', 'archive_written', 'archive_verified', "
            "'purge_started', 'purge_completed', 'restore_completed', "
            "'manual_review_required', 'batch_failed')",
            name="event_type_valid",
        ),
        CheckConstraint(
            "details IS NULL OR jsonb_typeof(details) = 'object'",
            name="details_must_be_object",
        ),
    )
