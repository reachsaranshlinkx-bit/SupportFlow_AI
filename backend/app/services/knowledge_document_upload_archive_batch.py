"""Transactional creation of knowledge upload archive batches."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import exists, func, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
    _build_eligible_upload_operations_statement,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
)
from app.services.storage.exceptions import InvalidStorageKeyError
from app.services.storage.local import LocalStorage

ARCHIVE_STORAGE_NAMESPACE = "knowledge-upload-archives"


def build_archive_storage_key(batch_id: UUID) -> str:
    """Build the canonical two-segment LocalStorage key for an archive batch."""
    return f"{ARCHIVE_STORAGE_NAMESPACE}/{batch_id.hex}"


def validate_archive_storage_key(archive_key: str) -> tuple[str, str]:
    """Validate an archive key against the strict LocalStorage key contract.

    Legacy nested keys (for example ``knowledge-upload-archives/v1/<id>/records.jsonl``)
    fail closed with InvalidStorageKeyError rather than being silently rewritten.
    """
    namespace, object_id = LocalStorage._parse_key(archive_key)
    if namespace != ARCHIVE_STORAGE_NAMESPACE:
        raise InvalidStorageKeyError(
            "Archive storage key must use the archive namespace."
        )
    return namespace, object_id


async def backfill_missing_batch_prepared_events(session: AsyncSession) -> int:
    """Insert missing batch_prepared audit events without duplicating existing ones."""
    batch = KnowledgeDocumentUploadArchiveBatch
    event = KnowledgeDocumentUploadArchiveEvent

    missing_prepared_event = ~exists(
        select(event.id).where(
            event.batch_id == batch.id,
            event.event_type
            == KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
        )
    )

    insert_stmt = insert(event).from_select(
        [
            event.id,
            event.batch_id,
            event.operation_id,
            event.actor_user_id,
            event.event_type,
            event.details,
            event.created_at,
        ],
        select(
            func.gen_random_uuid(),
            batch.id,
            literal(None),
            batch.created_by_user_id,
            literal(KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value),
            func.jsonb_build_object(
                "archive_key",
                batch.archive_key,
                "format_version",
                batch.format_version,
                "item_count",
                batch.item_count,
                "completed_item_count",
                batch.completed_item_count,
                "cleaned_item_count",
                batch.cleaned_item_count,
                "backfilled",
                True,
            ),
            batch.created_at,
        ).where(missing_prepared_event),
    )

    result = await session.execute(insert_stmt)
    return int(result.rowcount or 0)


@dataclass(frozen=True, slots=True)
class UploadArchiveBatchCreationResult:
    """Summary of a successfully created archive batch."""

    batch_id: UUID
    archive_key: str
    item_count: int
    completed_item_count: int
    cleaned_item_count: int
    operation_ids: tuple[UUID, ...]


async def create_upload_archive_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: UploadArchiveSelectionConfig,
    created_by_user_id: UUID | None = None,
    reason: str | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchiveBatchCreationResult | None:
    """Create a batch and snapshots atomically.

    Returns None when archiving is disabled or no eligible operations exist.

    This function does not write archive files, modify source operations,
    delete source records, or purge physical document storage.
    """
    if not config.enabled:
        return None

    if config.retention_days is None:
        raise ValueError("retention_days is required when archive creation is enabled.")

    normalized_reason: str | None = None
    if reason is not None:
        normalized_reason = reason.strip()
        if not normalized_reason:
            raise ValueError("reason must not be blank.")
        if len(normalized_reason) > 255:
            raise ValueError("reason must not exceed 255 characters.")

    result: UploadArchiveBatchCreationResult | None = None

    async with session_factory() as session, session.begin():
        effective_now = (
            await session.scalar(select(func.now())) if now is None else now()
        )

        if effective_now is None:
            raise RuntimeError("Unable to determine the archive clock.")

        if effective_now.tzinfo is None or effective_now.utcoffset() is None:
            raise ValueError("Archive clock must be timezone-aware.")

        cutoff_at = effective_now - timedelta(days=config.retention_days)

        statement = (
            _build_eligible_upload_operations_statement(cutoff_at=cutoff_at)
            .limit(config.batch_size)
            .with_for_update(
                skip_locked=True,
                of=KnowledgeDocumentUploadOperation,
            )
        )

        operations = list((await session.scalars(statement)).all())

        if not operations:
            return None

        batch_id = uuid4()

        # This is a logical object key reserved for the later archive writer.
        # No filesystem or object-storage write occurs in this milestone.
        archive_key = build_archive_storage_key(batch_id)

        completed_count = sum(
            operation.status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value
            for operation in operations
        )

        cleaned_count = sum(
            operation.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value
            for operation in operations
        )

        batch = KnowledgeDocumentUploadArchiveBatch(
            id=batch_id,
            status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
            archive_key=archive_key,
            format_version=ARCHIVE_FORMAT_VERSION,
            item_count=len(operations),
            completed_item_count=completed_count,
            cleaned_item_count=cleaned_count,
            created_by_user_id=created_by_user_id,
            reason=normalized_reason,
        )

        session.add(batch)
        await session.flush()

        archive_items = []

        for operation in operations:
            snapshot = build_upload_operation_snapshot(operation)

            archive_items.append(
                KnowledgeDocumentUploadArchiveItem(
                    batch_id=batch_id,
                    operation_id=operation.id,
                    snapshot=snapshot,
                    snapshot_sha256=calculate_snapshot_sha256(snapshot),
                )
            )

        session.add_all(archive_items)

        prepared_event = KnowledgeDocumentUploadArchiveEvent(
            batch_id=batch_id,
            operation_id=None,
            actor_user_id=created_by_user_id,
            event_type=KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
            details={
                "archive_key": archive_key,
                "format_version": ARCHIVE_FORMAT_VERSION,
                "item_count": len(operations),
                "completed_item_count": completed_count,
                "cleaned_item_count": cleaned_count,
                "reason": normalized_reason,
            },
        )
        session.add(prepared_event)
        await session.flush()

        result = UploadArchiveBatchCreationResult(
            batch_id=batch_id,
            archive_key=archive_key,
            item_count=len(operations),
            completed_item_count=completed_count,
            cleaned_item_count=cleaned_count,
            operation_ids=tuple(operation.id for operation in operations),
        )

    return result


__all__ = [
    "ARCHIVE_STORAGE_NAMESPACE",
    "UploadArchiveBatchCreationResult",
    "backfill_missing_batch_prepared_events",
    "build_archive_storage_key",
    "create_upload_archive_batch",
    "validate_archive_storage_key",
]
