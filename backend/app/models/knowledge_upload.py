"""Durable upload operation models for Knowledge Base documents.

Retention and deletion note:
    ``knowledge_document_upload_operations`` references ``workspaces``,
    ``knowledge_bases``, ``knowledge_documents``, and
    ``knowledge_document_versions`` with ``ON DELETE RESTRICT``. Physical
    deletion of those parent records is intentionally blocked while any upload
    operation ledger row references them so unfinished cleanup operations
    (``prepared``, ``stored``, ``cleanup_pending``, ``manual_review``) cannot
    be silently destroyed by cascading deletes before storage reconciliation.
    A future retention/purge workflow must archive or delete resolved
    operations (``completed`` / ``cleaned``) only after verifying storage state.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeDocumentUploadOperationStatus(StrEnum):
    """Lifecycle states for durable document upload operations."""

    PREPARED = "prepared"
    STORED = "stored"
    COMPLETED = "completed"
    CLEANUP_PENDING = "cleanup_pending"
    CLEANED = "cleaned"
    MANUAL_REVIEW = "manual_review"


class KnowledgeDocumentUploadOperation(
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Track storage and database persistence as one recoverable operation."""

    __tablename__ = "knowledge_document_upload_operations"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
    )

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
    )

    version_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
    )

    storage_key: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
    )

    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    mime_type: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    source_file_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=KnowledgeDocumentUploadOperationStatus.PREPARED,
        server_default=text("'prepared'"),
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_error_code: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    upload_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
    )

    upload_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    recovery_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
    )

    recovery_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    cleaned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "knowledge_base_id"],
            ["knowledge_bases.workspace_id", "knowledge_bases.id"],
            name="fk_kdoc_upload_ops_workspace_kb",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["knowledge_documents.workspace_id", "knowledge_documents.id"],
            name="fk_kdoc_upload_ops_workspace_document",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "document_id", "version_id"],
            [
                "knowledge_document_versions.workspace_id",
                "knowledge_document_versions.document_id",
                "knowledge_document_versions.id",
            ],
            name="fk_kdoc_upload_ops_workspace_document_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "storage_key",
            name="uq_kdoc_upload_ops_storage_key",
        ),
        Index(
            "ix_kdoc_upload_ops_status_retry",
            "status",
            "next_attempt_at",
            "created_at",
        ),
        Index(
            "ix_kdoc_upload_ops_recovery_claim",
            "status",
            "recovery_lease_expires_at",
            "next_attempt_at",
            "upload_lease_expires_at",
            "created_at",
            postgresql_where=text(
                "status IN ('prepared', 'stored', 'cleanup_pending')"
            ),
        ),
        Index(
            "ix_kdoc_upload_ops_workspace_created",
            "workspace_id",
            "created_at",
        ),
        CheckConstraint(
            "status IN "
            "('prepared', 'stored', 'completed', 'cleanup_pending', 'cleaned', 'manual_review')",
            name="status_valid",
        ),
        CheckConstraint(
            "(status != 'manual_review') OR next_attempt_at IS NULL",
            name="manual_review_has_no_retry",
        ),
        CheckConstraint(
            "size_bytes > 0",
            name="size_bytes_positive",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="attempt_count_non_negative",
        ),
        CheckConstraint(
            "source_file_sha256 IS NULL OR source_file_sha256 ~ '^[a-f0-9]{64}$'",
            name="source_file_sha256_format",
        ),
        CheckConstraint(
            "(status NOT IN ('stored', 'completed')) OR source_file_sha256 IS NOT NULL",
            name="stored_operation_requires_checksum",
        ),
        CheckConstraint(
            "(document_id IS NULL AND version_id IS NULL) OR "
            "(document_id IS NOT NULL AND version_id IS NOT NULL)",
            name="document_version_reference_pair",
        ),
        CheckConstraint(
            "(status != 'completed') OR "
            "(document_id IS NOT NULL AND version_id IS NOT NULL)",
            name="completed_operation_requires_references",
        ),
        CheckConstraint(
            "(status != 'completed') OR completed_at IS NOT NULL",
            name="completed_status_requires_timestamp",
        ),
        CheckConstraint(
            "(status != 'cleaned') OR cleaned_at IS NOT NULL",
            name="cleaned_status_requires_timestamp",
        ),
        CheckConstraint(
            "(upload_lease_token IS NULL) = (upload_lease_expires_at IS NULL)",
            name="upload_lease_pair",
        ),
        CheckConstraint(
            "(recovery_lease_token IS NULL) = (recovery_lease_expires_at IS NULL)",
            name="recovery_lease_pair",
        ),
        CheckConstraint(
            "upload_lease_token IS NULL OR recovery_lease_token IS NULL",
            name="exclusive_active_leases",
        ),
        CheckConstraint(
            "(status NOT IN ('completed', 'cleaned', 'manual_review')) OR "
            "(upload_lease_token IS NULL AND upload_lease_expires_at IS NULL AND "
            "recovery_lease_token IS NULL AND recovery_lease_expires_at IS NULL)",
            name="terminal_status_clears_leases",
        ),
    )
