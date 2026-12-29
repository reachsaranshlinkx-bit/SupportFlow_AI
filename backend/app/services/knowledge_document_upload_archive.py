"""Read-only selection of resolved knowledge upload operations for archiving."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql import Select

from app.models.knowledge import KnowledgeDocumentVersion
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import KnowledgeDocumentUploadArchiveItem

logger = logging.getLogger("supportflow.knowledge_upload_archive")

MAX_ARCHIVE_SELECTION_BATCH_SIZE = 500


@dataclass(frozen=True, slots=True)
class UploadArchiveSelectionConfig:
    """Safety limits and retention policy for archive candidate selection."""

    enabled: bool = False
    retention_days: int | None = None
    batch_size: int = 100

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled must be a boolean.")

        if (
            isinstance(self.batch_size, bool)
            or not isinstance(self.batch_size, int)
            or not 1 <= self.batch_size <= MAX_ARCHIVE_SELECTION_BATCH_SIZE
        ):
            raise ValueError(
                f"batch_size must be between 1 and {MAX_ARCHIVE_SELECTION_BATCH_SIZE}."
            )

        if self.retention_days is not None and (
            isinstance(self.retention_days, bool)
            or not isinstance(self.retention_days, int)
            or self.retention_days < 1
        ):
            raise ValueError("retention_days must be a positive integer.")

        if self.enabled and self.retention_days is None:
            raise ValueError(
                "An explicit retention_days value is required "
                "when archive selection is enabled."
            )


@dataclass(frozen=True, slots=True)
class UploadArchiveCandidate:
    """Safe, read-only summary of one eligible upload operation."""

    operation_id: UUID
    workspace_id: UUID
    status: str
    resolved_at: datetime
    age_days: int


@dataclass(frozen=True, slots=True)
class UploadArchiveCandidatePreview:
    """Bounded result of a read-only archive candidate preview."""

    enabled: bool
    retention_days: int | None
    cutoff_at: datetime | None
    batch_size: int
    returned_count: int
    completed_count: int
    cleaned_count: int
    has_more: bool
    items: tuple[UploadArchiveCandidate, ...]


async def _safe_rollback(session: AsyncSession) -> None:
    """End a read-only transaction without masking the original error."""

    try:
        await session.rollback()
    except Exception:
        logger.exception("Failed to roll back archive candidate preview transaction.")


def _build_eligible_upload_operations_statement(
    *,
    cutoff_at: datetime,
) -> Select[tuple[KnowledgeDocumentUploadOperation]]:
    """Build the shared eligibility query for resolved upload operations."""

    operation = KnowledgeDocumentUploadOperation

    matching_completed_version = exists(
        select(KnowledgeDocumentVersion.id).where(
            KnowledgeDocumentVersion.id == operation.version_id,
            KnowledgeDocumentVersion.document_id == operation.document_id,
            KnowledgeDocumentVersion.workspace_id == operation.workspace_id,
            KnowledgeDocumentVersion.storage_key == operation.storage_key,
        )
    )

    any_version_reference = exists(
        select(KnowledgeDocumentVersion.id).where(
            KnowledgeDocumentVersion.storage_key == operation.storage_key
        )
    )

    no_active_leases_or_retries = (
        operation.upload_lease_token.is_(None),
        operation.upload_lease_expires_at.is_(None),
        operation.recovery_lease_token.is_(None),
        operation.recovery_lease_expires_at.is_(None),
        operation.next_attempt_at.is_(None),
    )

    completed_candidate = and_(
        operation.status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        operation.completed_at.is_not(None),
        operation.completed_at <= cutoff_at,
        operation.cleaned_at.is_(None),
        operation.document_id.is_not(None),
        operation.version_id.is_not(None),
        matching_completed_version,
    )

    cleaned_candidate = and_(
        operation.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value,
        operation.cleaned_at.is_not(None),
        operation.cleaned_at <= cutoff_at,
        operation.completed_at.is_(None),
        operation.document_id.is_(None),
        operation.version_id.is_(None),
        ~any_version_reference,
    )

    resolved_at_expression = case(
        (
            operation.status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
            operation.completed_at,
        ),
        (
            operation.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value,
            operation.cleaned_at,
        ),
        else_=None,
    )

    not_already_archived = ~exists(
        select(KnowledgeDocumentUploadArchiveItem.id).where(
            KnowledgeDocumentUploadArchiveItem.operation_id == operation.id
        )
    )

    return (
        select(operation)
        .where(
            not_already_archived,
            *no_active_leases_or_retries,
            or_(completed_candidate, cleaned_candidate),
        )
        .order_by(
            resolved_at_expression.asc(),
            operation.id.asc(),
        )
    )


async def preview_upload_archive_candidates(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: UploadArchiveSelectionConfig,
    now: Callable[[], datetime] | None = None,
) -> UploadArchiveCandidatePreview:
    """Preview eligible archive candidates without modifying database state.

    This function:
    - Selects only old COMPLETED and CLEANED operations.
    - Verifies document-version consistency for COMPLETED operations.
    - Excludes CLEANED operations still referenced by a document version.
    - Excludes active leases and scheduled retries.
    - Does not create archive batches or snapshots.
    - Does not access or delete physical document files.
    - Does not lock or modify source operation rows.

    Candidates must be revalidated inside a transaction before later
    archive-batch creation because their state may change after this preview.
    """

    if not config.enabled:
        return UploadArchiveCandidatePreview(
            enabled=False,
            retention_days=config.retention_days,
            cutoff_at=None,
            batch_size=config.batch_size,
            returned_count=0,
            completed_count=0,
            cleaned_count=0,
            has_more=False,
            items=(),
        )

    if config.retention_days is None:
        raise ValueError(
            "retention_days is required when archive selection is enabled."
        )

    async with session_factory() as session:
        try:
            if now is None:
                effective_now = await session.scalar(select(func.now()))
            else:
                effective_now = now()

            if effective_now is None:
                raise RuntimeError("Unable to determine the archive selection clock.")

            if effective_now.tzinfo is None or effective_now.utcoffset() is None:
                raise ValueError("Archive selection clock must be timezone-aware.")

            cutoff_at = effective_now - timedelta(days=config.retention_days)

            statement = _build_eligible_upload_operations_statement(
                cutoff_at=cutoff_at,
            ).limit(config.batch_size + 1)

            operations = list((await session.scalars(statement)).all())

            has_more = len(operations) > config.batch_size
            operations = operations[: config.batch_size]

            candidates: list[UploadArchiveCandidate] = []

            for item in operations:
                if item.status == KnowledgeDocumentUploadOperationStatus.COMPLETED:
                    resolved_at = item.completed_at
                else:
                    resolved_at = item.cleaned_at

                if resolved_at is None:
                    raise RuntimeError(
                        "Eligible archive operation is missing its "
                        "resolution timestamp."
                    )

                candidates.append(
                    UploadArchiveCandidate(
                        operation_id=item.id,
                        workspace_id=item.workspace_id,
                        status=str(item.status),
                        resolved_at=resolved_at,
                        age_days=(effective_now - resolved_at).days,
                    )
                )

            completed_count = sum(
                item.status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value
                for item in candidates
            )

            cleaned_count = sum(
                item.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value
                for item in candidates
            )

            return UploadArchiveCandidatePreview(
                enabled=True,
                retention_days=config.retention_days,
                cutoff_at=cutoff_at,
                batch_size=config.batch_size,
                returned_count=len(candidates),
                completed_count=completed_count,
                cleaned_count=cleaned_count,
                has_more=has_more,
                items=tuple(candidates),
            )

        finally:
            await _safe_rollback(session)


__all__ = [
    "MAX_ARCHIVE_SELECTION_BATCH_SIZE",
    "UploadArchiveCandidate",
    "UploadArchiveCandidatePreview",
    "UploadArchiveSelectionConfig",
    "preview_upload_archive_candidates",
]
