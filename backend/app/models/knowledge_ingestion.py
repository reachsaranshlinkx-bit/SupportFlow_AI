"""Durable ingestion jobs for Knowledge Base document versions."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeIngestionJobStatus(StrEnum):
    """Lifecycle states for durable Knowledge Base ingestion jobs."""

    PENDING = "pending"
    PROCESSING = "processing"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    DEAD_LETTER = "dead_letter"


class KnowledgeIngestionJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Track ingestion work for one exact document version.

    A unique workspace/version constraint makes job creation idempotent.
    Lease fields fence concurrent workers from completing work they no longer own.
    """

    __tablename__ = "knowledge_ingestion_jobs"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=KnowledgeIngestionJobStatus.PENDING,
        server_default=text("'pending'"),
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

    lease_token: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=True,
    )

    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    dead_lettered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_error_code: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["knowledge_documents.workspace_id", "knowledge_documents.id"],
            name="fk_kingest_jobs_workspace_document",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "document_id", "version_id"],
            [
                "knowledge_document_versions.workspace_id",
                "knowledge_document_versions.document_id",
                "knowledge_document_versions.id",
            ],
            name="fk_kingest_jobs_workspace_document_version",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "workspace_id",
            "version_id",
            name="uq_kingest_jobs_workspace_version",
        ),
        Index(
            "ix_kingest_jobs_ready",
            "next_attempt_at",
            "created_at",
            postgresql_where=text("status IN ('pending', 'retry_wait')"),
        ),
        Index(
            "ix_kingest_jobs_expired_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'processing'"),
        ),
        Index(
            "ix_kingest_jobs_workspace_status",
            "workspace_id",
            "status",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'retry_wait', 'completed', 'dead_letter')",
            name="status_valid",
        ),
        CheckConstraint(
            "attempt_count >= 0",
            name="attempt_count_non_negative",
        ),
        CheckConstraint(
            "(lease_token IS NULL) = (lease_expires_at IS NULL)",
            name="lease_fields_paired",
        ),
        CheckConstraint(
            "(status != 'processing') OR "
            "(lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="processing_requires_lease",
        ),
        CheckConstraint(
            "(status NOT IN ('pending', 'retry_wait', 'completed', 'dead_letter')) "
            "OR (lease_token IS NULL AND lease_expires_at IS NULL)",
            name="non_processing_clears_lease",
        ),
        CheckConstraint(
            "(status != 'retry_wait') OR next_attempt_at IS NOT NULL",
            name="retry_wait_requires_schedule",
        ),
        CheckConstraint(
            "(status != 'completed') OR completed_at IS NOT NULL",
            name="completed_requires_timestamp",
        ),
        CheckConstraint(
            "(status != 'dead_letter') OR dead_lettered_at IS NOT NULL",
            name="dead_letter_requires_timestamp",
        ),
        CheckConstraint(
            "(status != 'processing') OR started_at IS NOT NULL",
            name="processing_requires_started_at",
        ),
    )

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("status", KnowledgeIngestionJobStatus.PENDING)
        kwargs.setdefault("attempt_count", 0)
        super().__init__(*args, **kwargs)

    @validates("status")
    def validate_status(self, key: str, value: str) -> str:
        """Validate ingestion job lifecycle status."""
        if isinstance(value, KnowledgeIngestionJobStatus):
            return value.value

        if not isinstance(value, str):
            raise TypeError(
                "Status must be a string or KnowledgeIngestionJobStatus enum"
            )

        valid_statuses = {status.value for status in KnowledgeIngestionJobStatus}

        if value not in valid_statuses:
            raise ValueError(
                f"Invalid ingestion job status: '{value}'. "
                f"Allowed: {sorted(valid_statuses)}"
            )

        return value

    @validates("attempt_count")
    def validate_attempt_count(self, key: str, value: int) -> int:
        """Validate ingestion attempt count."""
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError("Attempt count must be an integer")

        if value < 0:
            raise ValueError("Attempt count must be non-negative")

        return value

    def __repr__(self) -> str:
        return (
            f"<KnowledgeIngestionJob id={self.id} "
            f"version_id={self.version_id} status={self.status!r}>"
        )
