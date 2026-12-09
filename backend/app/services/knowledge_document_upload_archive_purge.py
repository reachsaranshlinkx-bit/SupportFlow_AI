"""Read-only preview and transactional purge of verified upload archive batches."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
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
from app.models.user import User
from app.services.knowledge_document_upload_archive_batch import (
    build_archive_storage_key,
    validate_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    serialize_archive_batch,
)
from app.services.knowledge_document_upload_archive_verifier import (
    ArchiveIntegrityVerificationError,
    VerifiedArchiveSummary,
    verify_archive_payload,
)
from app.services.knowledge_document_upload_archive_writer import (
    DEFAULT_ARCHIVE_CHUNK_SIZE,
)
from app.services.storage.base import StorageBackend
from app.services.storage.exceptions import (
    InvalidStorageKeyError,
    ObjectNotFoundError,
    StorageError,
    StorageLimitExceededError,
)

logger = logging.getLogger("supportflow.knowledge_upload_archive_purge")

MAX_UPLOAD_ARCHIVE_PURGE_BATCH_SIZE = 500
PURGE_PREVIEW_SCAN_PAGE_SIZE = 25

SHA256_PATTERN = re.compile(r"^[a-f0-9]{64}$")

BLOCKING_PURGE_EVENTS = (
    KnowledgeDocumentUploadArchiveEventType.PURGE_STARTED.value,
    KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value,
    KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value,
    KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
)


@dataclass(frozen=True, slots=True)
class UploadArchivePurgeConfig:
    """Safety limits and retention policy for source-operation purging."""

    enabled: bool = False
    retention_days: int | None = None
    batch_size: int = 100
    max_archive_bytes: int = 50 * 1024 * 1024
    chunk_size: int = DEFAULT_ARCHIVE_CHUNK_SIZE

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled must be a boolean.")

        if (
            isinstance(self.batch_size, bool)
            or not isinstance(self.batch_size, int)
            or not 1 <= self.batch_size <= MAX_UPLOAD_ARCHIVE_PURGE_BATCH_SIZE
        ):
            raise ValueError(
                "batch_size must be between "
                f"1 and {MAX_UPLOAD_ARCHIVE_PURGE_BATCH_SIZE}."
            )

        if isinstance(self.max_archive_bytes, bool) or not isinstance(
            self.max_archive_bytes, int
        ):
            raise TypeError("max_archive_bytes must be an integer.")

        if self.max_archive_bytes <= 0:
            raise ValueError("max_archive_bytes must be positive.")

        if isinstance(self.chunk_size, bool) or not isinstance(self.chunk_size, int):
            raise TypeError("chunk_size must be an integer.")

        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be positive.")

        if self.retention_days is not None and (
            isinstance(self.retention_days, bool)
            or not isinstance(self.retention_days, int)
            or self.retention_days < 1
        ):
            raise ValueError("retention_days must be a positive integer.")

        if self.enabled and self.retention_days is None:
            raise ValueError(
                "An explicit retention_days value is required "
                "when archive purging is enabled."
            )


@dataclass(frozen=True, slots=True)
class UploadArchivePurgeCandidate:
    """Safe summary of one eligible verified archive batch."""

    batch_id: UUID
    archive_key: str
    verified_at: datetime
    item_count: int
    completed_item_count: int
    cleaned_item_count: int
    age_days: int


@dataclass(frozen=True, slots=True)
class UploadArchivePurgePreview:
    """Bounded, read-only preview of eligible archive batches."""

    enabled: bool
    retention_days: int | None
    cutoff_at: datetime | None
    batch_size: int
    returned_count: int
    has_more: bool
    items: tuple[UploadArchivePurgeCandidate, ...]


class UploadArchivePurgeOutcome(StrEnum):
    """Stable outcomes for source-operation archive purging."""

    PURGED = "purged"
    ALREADY_PURGED = "already_purged"
    BATCH_NOT_FOUND = "batch_not_found"
    INELIGIBLE_STATUS = "ineligible_status"
    VERIFICATION_FAILED = "verification_failed"
    STORAGE_ERROR = "storage_error"
    CONFLICT = "conflict"
    DISABLED = "disabled"


class _PurgeDeleteCountMismatchError(Exception):
    """Raised when deleted source operation rowcount mismatches batch item_count."""


@dataclass(frozen=True, slots=True)
class UploadArchivePurgeResult:
    """Result of attempting to purge one verified archive batch."""

    outcome: UploadArchivePurgeOutcome
    batch_id: UUID
    status: str | None = None
    total_item_count: int = 0
    purged_count: int = 0
    error_code: str | None = None
    purged_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class _LoadedPurgeBatchState:
    """Immutable snapshot of an archive batch loaded for purge validation."""

    batch_id: UUID
    status: str
    archive_key: str
    format_version: int
    item_count: int
    completed_item_count: int
    cleaned_item_count: int
    archive_size_bytes: int
    records_sha256: str
    manifest_sha256: str
    archive_sha256: str
    verified_at: datetime


@dataclass(frozen=True, slots=True)
class _LoadedPurgeItemState:
    """Immutable snapshot of one archive item in deterministic operation order."""

    item_id: UUID
    batch_id: UUID
    operation_id: UUID
    snapshot_sha256: str
    snapshot: MappingProxyType[str, Any]


@dataclass(frozen=True, slots=True)
class _LoadedPurgeSourceOperationState:
    """Immutable snapshot of one live source operation eligible for purge."""

    operation_id: UUID
    status: str
    updated_at: datetime
    canonical_snapshot: MappingProxyType[str, Any]


@dataclass(frozen=True, slots=True)
class _PurgeCandidateContext:
    """Validated, immutable read-only context for one purge-eligible batch."""

    batch: _LoadedPurgeBatchState
    items: tuple[_LoadedPurgeItemState, ...]
    operations: tuple[_LoadedPurgeSourceOperationState, ...]
    operation_ids: tuple[UUID, ...]
    cutoff_at: datetime
    evaluated_at: datetime


@dataclass(frozen=True, slots=True)
class _PurgeCandidateLoadResult:
    """Result of loading and validating one purge candidate batch."""

    context: _PurgeCandidateContext | None = None
    failure: UploadArchivePurgeResult | None = None

    def __post_init__(self) -> None:
        if (self.context is None) == (self.failure is None):
            raise ValueError("Exactly one of context or failure must be provided.")


async def purge_verified_upload_archive_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    batch_id: UUID,
    config: UploadArchivePurgeConfig,
    actor_user_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchivePurgeResult:
    """Verify and transactionally purge source operations for one verified batch."""

    if not config.enabled:
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.DISABLED,
            batch_id=batch_id,
        )

    if config.retention_days is None:
        raise ValueError("retention_days is required when archive purging is enabled.")

    load_result = await _load_and_validate_purge_candidate(
        session_factory=session_factory,
        batch_id=batch_id,
        config=config,
        now=now,
    )
    if load_result.failure is not None:
        return load_result.failure

    loaded_context = load_result.context
    assert loaded_context is not None
    loaded_batch = loaded_context.batch

    try:
        archive_bytes = await _read_archive_bytes_bounded(
            storage=storage,
            archive_key=loaded_batch.archive_key,
            max_bytes=config.max_archive_bytes,
            chunk_size=config.chunk_size,
        )
    except StorageLimitExceededError:
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=loaded_batch.item_count,
            error_code="StorageLimitExceededError",
        )
    except InvalidStorageKeyError:
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=loaded_batch.item_count,
            error_code="InvalidStorageKeyError",
        )
    except (ObjectNotFoundError, StorageError, OSError) as exc:
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.STORAGE_ERROR,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=loaded_batch.item_count,
            error_code=type(exc).__name__[:128] or "StorageError",
        )

    try:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=loaded_batch.batch_id,
            expected_format_version=loaded_batch.format_version,
            expected_item_count=loaded_batch.item_count,
            expected_archive_size_bytes=loaded_batch.archive_size_bytes,
            expected_records_sha256=loaded_batch.records_sha256,
            expected_manifest_sha256=loaded_batch.manifest_sha256,
            expected_archive_sha256=loaded_batch.archive_sha256,
            persisted_items=loaded_context.items,
        )
    except ArchiveIntegrityVerificationError as exc:
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=loaded_batch.item_count,
            error_code=exc.error_code,
        )

    try:
        async with session_factory() as session, session.begin():
            effective_now = (
                await session.scalar(select(func.now())) if now is None else now()
            )
            if effective_now is None:
                raise RuntimeError("Unable to determine the archive purge clock.")
            if effective_now.tzinfo is None or effective_now.utcoffset() is None:
                raise ValueError("Archive purge clock must be timezone-aware.")

            cutoff_at = effective_now - timedelta(days=config.retention_days)

            locked_batch = await session.scalar(
                select(KnowledgeDocumentUploadArchiveBatch)
                .where(KnowledgeDocumentUploadArchiveBatch.id == batch_id)
                .with_for_update()
            )
            if locked_batch is None:
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.BATCH_NOT_FOUND,
                    batch_id=batch_id,
                    error_code="ArchiveBatchNotFound",
                )

            locked_status = str(locked_batch.status)
            if locked_status == KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value:
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.ALREADY_PURGED,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    purged_at=locked_batch.purged_at,
                )

            if (
                locked_status
                != KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
            ):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.INELIGIBLE_STATUS,
                    batch_id=batch_id,
                    status=locked_status,
                    error_code="ArchiveBatchNotVerified",
                )

            if (
                locked_batch.archive_lease_token is not None
                or locked_batch.archive_lease_expires_at is not None
                or locked_batch.next_attempt_at is not None
                or locked_batch.last_error_code is not None
            ):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.CONFLICT,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="ArchiveBatchHasLeaseOrRetryState",
                )

            if not _valid_batch_metadata(
                locked_batch, max_archive_bytes=config.max_archive_bytes
            ):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="InvalidArchiveBatchMetadata",
                )

            if (
                locked_batch.archive_key != loaded_batch.archive_key
                or locked_batch.format_version != loaded_batch.format_version
                or locked_batch.item_count != loaded_batch.item_count
                or locked_batch.completed_item_count
                != loaded_batch.completed_item_count
                or locked_batch.cleaned_item_count != loaded_batch.cleaned_item_count
                or locked_batch.archive_size_bytes != loaded_batch.archive_size_bytes
                or locked_batch.records_sha256 != loaded_batch.records_sha256
                or locked_batch.manifest_sha256 != loaded_batch.manifest_sha256
                or locked_batch.archive_sha256 != loaded_batch.archive_sha256
                or locked_batch.verified_at != loaded_batch.verified_at
            ):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.CONFLICT,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="ArchiveBatchChangedDuringPurge",
                )

            assert locked_batch.verified_at is not None
            if locked_batch.verified_at > cutoff_at:
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.INELIGIBLE_STATUS,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="ArchiveBatchRetentionNotElapsed",
                )

            event_types = set(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent.event_type).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id
                        )
                    )
                ).all()
            )
            if (
                KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value
                not in event_types
            ):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.INELIGIBLE_STATUS,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="MissingArchiveVerifiedEvent",
                )
            if any(blocking in event_types for blocking in BLOCKING_PURGE_EVENTS):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.CONFLICT,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="BlockingPurgeEventPresent",
                )

            locked_items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem)
                        .where(KnowledgeDocumentUploadArchiveItem.batch_id == batch_id)
                        .order_by(KnowledgeDocumentUploadArchiveItem.operation_id.asc())
                        .with_for_update()
                    )
                ).all()
            )
            if len(locked_items) != len(loaded_context.items):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="ArchiveItemsChangedDuringPurge",
                )

            for locked_item, loaded_item in zip(
                locked_items, loaded_context.items, strict=True
            ):
                if (
                    locked_item.id != loaded_item.item_id
                    or locked_item.operation_id != loaded_item.operation_id
                    or locked_item.snapshot_sha256 != loaded_item.snapshot_sha256
                    or locked_item.snapshot != dict(loaded_item.snapshot)
                    or calculate_snapshot_sha256(locked_item.snapshot)
                    != loaded_item.snapshot_sha256
                ):
                    return UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                        batch_id=batch_id,
                        status=locked_status,
                        total_item_count=locked_batch.item_count,
                        error_code="ArchiveItemsChangedDuringPurge",
                    )

            locked_ops = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadOperation)
                        .where(
                            KnowledgeDocumentUploadOperation.id.in_(
                                loaded_context.operation_ids
                            )
                        )
                        .order_by(KnowledgeDocumentUploadOperation.id.asc())
                        .with_for_update()
                    )
                ).all()
            )
            locked_ops_by_id = {op.id: op for op in locked_ops}
            if set(loaded_context.operation_ids) != set(locked_ops_by_id):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.CONFLICT,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="MissingSourceOperation",
                )

            for op_id in loaded_context.operation_ids:
                locked_op = locked_ops_by_id[op_id]
                if _source_operation_has_active_lease_or_retry(locked_op):
                    return UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.CONFLICT,
                        batch_id=batch_id,
                        status=locked_status,
                        total_item_count=locked_batch.item_count,
                        error_code="SourceOperationActiveLeaseOrRetry",
                    )
                if not _is_eligible_terminal_source_operation(locked_op):
                    return UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.CONFLICT,
                        batch_id=batch_id,
                        status=locked_status,
                        total_item_count=locked_batch.item_count,
                        error_code="UnsafeSourceOperationState",
                    )

            if not _batch_snapshot_set_is_consistent(
                batch=locked_batch,
                items=locked_items,
                operations_by_id=locked_ops_by_id,
            ):
                return UploadArchivePurgeResult(
                    outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                    batch_id=batch_id,
                    status=locked_status,
                    total_item_count=locked_batch.item_count,
                    error_code="ArchiveSnapshotConsistencyMismatch",
                )

            if actor_user_id is not None:
                actor_exists = await session.scalar(
                    select(User.id).where(User.id == actor_user_id)
                )
                if actor_exists is None:
                    return UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.CONFLICT,
                        batch_id=batch_id,
                        status=locked_status,
                        total_item_count=locked_batch.item_count,
                        error_code="InvalidActorUserId",
                    )

            delete_result = await session.execute(
                delete(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id.in_(
                        loaded_context.operation_ids
                    ),
                    KnowledgeDocumentUploadOperation.status.in_(
                        (
                            KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
                            KnowledgeDocumentUploadOperationStatus.CLEANED.value,
                        )
                    ),
                    KnowledgeDocumentUploadOperation.upload_lease_token.is_(None),
                    KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_(None),
                    KnowledgeDocumentUploadOperation.recovery_lease_token.is_(None),
                    KnowledgeDocumentUploadOperation.recovery_lease_expires_at.is_(
                        None
                    ),
                    KnowledgeDocumentUploadOperation.next_attempt_at.is_(None),
                )
            )
            deleted_count = int(delete_result.rowcount or 0)
            if deleted_count != locked_batch.item_count:
                raise _PurgeDeleteCountMismatchError(
                    "Deleted source operation count did not match expected batch item count."
                )

            locked_batch.status = KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
            locked_batch.purged_at = effective_now
            await session.flush()

            session.add(
                KnowledgeDocumentUploadArchiveEvent(
                    batch_id=batch_id,
                    actor_user_id=actor_user_id,
                    event_type=(
                        KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value
                    ),
                    details={
                        "total_item_count": locked_batch.item_count,
                        "purged_count": deleted_count,
                        "completed_item_count": locked_batch.completed_item_count,
                        "cleaned_item_count": locked_batch.cleaned_item_count,
                        "archive_format_version": locked_batch.format_version,
                        "purged_at": effective_now.isoformat(),
                    },
                    created_at=effective_now,
                )
            )
            await session.flush()

            return UploadArchivePurgeResult(
                outcome=UploadArchivePurgeOutcome.PURGED,
                batch_id=batch_id,
                status=KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value,
                total_item_count=locked_batch.item_count,
                purged_count=deleted_count,
                purged_at=effective_now,
            )
    except _PurgeDeleteCountMismatchError:
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.CONFLICT,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=loaded_batch.item_count,
            error_code="PurgeDeleteCountMismatch",
        )
    except IntegrityError:
        logger.warning(
            "Archive purge aborted due to database integrity conflict.",
            extra={"batch_id": str(batch_id)},
        )
        return UploadArchivePurgeResult(
            outcome=UploadArchivePurgeOutcome.CONFLICT,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=loaded_batch.item_count,
            error_code="DatabaseIntegrityConflict",
        )


async def _safe_rollback(session: AsyncSession) -> None:
    """Roll back the read-only preview transaction without masking errors."""

    try:
        await session.rollback()
    except Exception:
        logger.exception("Failed to roll back archive purge preview transaction.")


def _valid_sha256(value: str | None) -> bool:
    return isinstance(value, str) and SHA256_PATTERN.fullmatch(value) is not None


def _valid_batch_metadata(
    batch: KnowledgeDocumentUploadArchiveBatch,
    *,
    max_archive_bytes: int | None = None,
) -> bool:
    """Validate persisted verification metadata without reading the archive file."""

    if (
        batch.status != KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
        or batch.verified_at is None
        or batch.verified_at.tzinfo is None
        or batch.verified_at.utcoffset() is None
        or batch.purged_at is not None
        or batch.archive_lease_token is not None
        or batch.archive_lease_expires_at is not None
        or batch.next_attempt_at is not None
        or batch.last_error_code is not None
        or batch.format_version != ARCHIVE_FORMAT_VERSION
        or batch.item_count <= 0
        or batch.item_count != batch.completed_item_count + batch.cleaned_item_count
        or batch.archive_size_bytes is None
        or batch.archive_size_bytes <= 0
        or (
            max_archive_bytes is not None
            and batch.archive_size_bytes > max_archive_bytes
        )
        or not _valid_sha256(batch.records_sha256)
        or not _valid_sha256(batch.manifest_sha256)
        or not _valid_sha256(batch.archive_sha256)
    ):
        return False

    if batch.archive_key != build_archive_storage_key(batch.id):
        return False

    try:
        validate_archive_storage_key(batch.archive_key)
    except (InvalidStorageKeyError, ValueError, TypeError):
        return False

    return True


async def _read_archive_bytes_bounded(
    *,
    storage: StorageBackend,
    archive_key: str,
    max_bytes: int,
    chunk_size: int,
) -> bytes:
    """Read a stored archive without exceeding the configured size limit."""

    validate_archive_storage_key(archive_key)

    chunks: list[bytes] = []
    total_bytes = 0

    async for chunk in storage.open_read(
        archive_key,
        chunk_size=chunk_size,
    ):
        total_bytes += len(chunk)

        if total_bytes > max_bytes:
            raise StorageLimitExceededError(
                "Stored archive exceeds configured maximum purge size."
            )

        chunks.append(chunk)

    return b"".join(chunks)


def _verify_physical_upload_archive(
    *,
    batch: KnowledgeDocumentUploadArchiveBatch,
    items: list[KnowledgeDocumentUploadArchiveItem],
    archive_bytes: bytes,
) -> VerifiedArchiveSummary:
    """Verify stored archive bytes against persisted batch metadata and items."""

    validate_archive_storage_key(batch.archive_key)

    if not _valid_batch_metadata(batch):
        raise ArchiveIntegrityVerificationError(
            "InvalidArchiveBatchMetadata",
            "Archive batch metadata is not eligible for purge verification.",
        )

    return verify_archive_payload(
        archive_bytes=archive_bytes,
        expected_batch_id=batch.id,
        expected_format_version=batch.format_version,
        expected_item_count=batch.item_count,
        expected_archive_size_bytes=batch.archive_size_bytes,
        expected_records_sha256=batch.records_sha256,
        expected_manifest_sha256=batch.manifest_sha256,
        expected_archive_sha256=batch.archive_sha256,
        persisted_items=items,
    )


def _batch_snapshot_set_is_consistent(
    *,
    batch: KnowledgeDocumentUploadArchiveBatch,
    items: list[KnowledgeDocumentUploadArchiveItem],
    operations_by_id: dict[UUID, KnowledgeDocumentUploadOperation],
) -> bool:
    """Verify snapshots, live operations, counts, and serialized checksums."""

    if len(items) != batch.item_count:
        return False

    operation_ids = [item.operation_id for item in items]

    if len(set(operation_ids)) != len(operation_ids):
        return False

    if set(operation_ids) != set(operations_by_id):
        return False

    completed_count = 0
    cleaned_count = 0
    snapshots: list[dict] = []

    for item in items:
        operation = operations_by_id.get(item.operation_id)
        snapshot = item.snapshot

        if operation is None or not isinstance(snapshot, dict):
            return False

        if snapshot.get("operation_id") != str(item.operation_id):
            return False

        if snapshot.get("snapshot_version") != batch.format_version:
            return False

        try:
            if calculate_snapshot_sha256(snapshot) != item.snapshot_sha256:
                return False

            live_snapshot = build_upload_operation_snapshot(operation)
        except (TypeError, ValueError, AttributeError):
            return False

        # actor_user_id uses ON DELETE SET NULL. Preserve the historical
        # snapshot value while allowing that one legitimate database change.
        snapshot_for_comparison = dict(snapshot)

        stored_actor_id = snapshot_for_comparison.get("actor_user_id")
        live_actor_id = live_snapshot["actor_user_id"]

        if live_actor_id is not None and stored_actor_id != live_actor_id:
            return False

        snapshot_for_comparison["actor_user_id"] = live_actor_id

        if snapshot_for_comparison != live_snapshot:
            return False

        status = snapshot.get("status")

        if status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value:
            completed_count += 1
        elif status == KnowledgeDocumentUploadOperationStatus.CLEANED.value:
            cleaned_count += 1
        else:
            return False

        snapshots.append(snapshot)

    if (
        completed_count != batch.completed_item_count
        or cleaned_count != batch.cleaned_item_count
    ):
        return False

    # Rebuild the canonical manifest and archive metadata from stored snapshots.
    try:
        serialized = serialize_archive_batch(
            archive_batch_id=batch.id,
            snapshots=snapshots,
            schema_version=batch.format_version,
        )
    except (TypeError, ValueError, KeyError):
        return False

    return (
        serialized.record_count == batch.item_count
        and serialized.records_sha256 == batch.records_sha256
        and serialized.manifest_sha256 == batch.manifest_sha256
        and serialized.archive_sha256 == batch.archive_sha256
        and serialized.archive_size_bytes == batch.archive_size_bytes
    )


def _source_operation_has_active_lease_or_retry(
    operation: KnowledgeDocumentUploadOperation,
) -> bool:
    return (
        operation.upload_lease_token is not None
        or operation.upload_lease_expires_at is not None
        or operation.recovery_lease_token is not None
        or operation.recovery_lease_expires_at is not None
        or operation.next_attempt_at is not None
    )


def _is_eligible_terminal_source_operation(
    operation: KnowledgeDocumentUploadOperation,
) -> bool:
    """Validate that a source operation is in a safe terminal state."""
    if _source_operation_has_active_lease_or_retry(operation):
        return False

    status = str(operation.status)
    if status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value:
        return (
            operation.completed_at is not None
            and operation.cleaned_at is None
            and operation.document_id is not None
            and operation.version_id is not None
            and operation.source_file_sha256 is not None
        )
    if status == KnowledgeDocumentUploadOperationStatus.CLEANED.value:
        return (
            operation.cleaned_at is not None
            and operation.completed_at is None
            and operation.document_id is None
            and operation.version_id is None
        )
    return False


async def _load_and_validate_purge_candidate(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: UUID,
    config: UploadArchivePurgeConfig,
    now: Callable[[], datetime] | None = None,
) -> _PurgeCandidateLoadResult:
    """Load and validate one archive batch and its source operations read-only."""
    if config.retention_days is None:
        raise ValueError("retention_days is required when loading purge candidates.")

    async with session_factory() as session:
        try:
            effective_now = (
                await session.scalar(select(func.now())) if now is None else now()
            )
            if effective_now is None:
                raise RuntimeError("Unable to determine the purge loader clock.")
            if effective_now.tzinfo is None or effective_now.utcoffset() is None:
                raise ValueError("Purge loader clock must be timezone-aware.")

            cutoff_at = effective_now - timedelta(days=config.retention_days)

            batch = await session.scalar(
                select(KnowledgeDocumentUploadArchiveBatch).where(
                    KnowledgeDocumentUploadArchiveBatch.id == batch_id
                )
            )
            if batch is None:
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.BATCH_NOT_FOUND,
                        batch_id=batch_id,
                        error_code="ArchiveBatchNotFound",
                    )
                )

            batch_status = str(batch.status)
            if batch_status == KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value:
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.ALREADY_PURGED,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        purged_at=batch.purged_at,
                    )
                )

            if batch_status != KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value:
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.INELIGIBLE_STATUS,
                        batch_id=batch.id,
                        status=batch_status,
                        error_code="ArchiveBatchNotVerified",
                    )
                )

            if (
                batch.archive_lease_token is not None
                or batch.archive_lease_expires_at is not None
                or batch.next_attempt_at is not None
                or batch.last_error_code is not None
            ):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.CONFLICT,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="ArchiveBatchHasLeaseOrRetryState",
                    )
                )

            if not _valid_batch_metadata(
                batch, max_archive_bytes=config.max_archive_bytes
            ):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="InvalidArchiveBatchMetadata",
                    )
                )

            assert batch.verified_at is not None
            assert batch.archive_size_bytes is not None
            assert batch.records_sha256 is not None
            assert batch.manifest_sha256 is not None
            assert batch.archive_sha256 is not None

            if batch.verified_at > cutoff_at:
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.INELIGIBLE_STATUS,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="ArchiveBatchRetentionNotElapsed",
                    )
                )

            event_types = set(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent.event_type).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch.id
                        )
                    )
                ).all()
            )
            if (
                KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value
                not in event_types
            ):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.INELIGIBLE_STATUS,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="MissingArchiveVerifiedEvent",
                    )
                )

            if any(blocking in event_types for blocking in BLOCKING_PURGE_EVENTS):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.CONFLICT,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="BlockingPurgeEventPresent",
                    )
                )

            items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem)
                        .where(KnowledgeDocumentUploadArchiveItem.batch_id == batch.id)
                        .order_by(KnowledgeDocumentUploadArchiveItem.operation_id.asc())
                    )
                ).all()
            )
            if len(items) != batch.item_count:
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="ArchiveItemCountMismatch",
                    )
                )

            operation_ids = [item.operation_id for item in items]
            if len(set(operation_ids)) != len(operation_ids):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="DuplicateArchiveItemOperation",
                    )
                )

            operations = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadOperation)
                        .where(KnowledgeDocumentUploadOperation.id.in_(operation_ids))
                        .order_by(KnowledgeDocumentUploadOperation.id.asc())
                    )
                ).all()
            )
            operations_by_id = {op.id: op for op in operations}
            if set(operation_ids) != set(operations_by_id):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.CONFLICT,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="MissingSourceOperation",
                    )
                )

            for op_id in operation_ids:
                operation = operations_by_id[op_id]
                if _source_operation_has_active_lease_or_retry(operation):
                    return _PurgeCandidateLoadResult(
                        failure=UploadArchivePurgeResult(
                            outcome=UploadArchivePurgeOutcome.CONFLICT,
                            batch_id=batch.id,
                            status=batch_status,
                            total_item_count=batch.item_count,
                            error_code="SourceOperationActiveLeaseOrRetry",
                        )
                    )
                if not _is_eligible_terminal_source_operation(operation):
                    return _PurgeCandidateLoadResult(
                        failure=UploadArchivePurgeResult(
                            outcome=UploadArchivePurgeOutcome.CONFLICT,
                            batch_id=batch.id,
                            status=batch_status,
                            total_item_count=batch.item_count,
                            error_code="UnsafeSourceOperationState",
                        )
                    )

            if not _batch_snapshot_set_is_consistent(
                batch=batch,
                items=items,
                operations_by_id=operations_by_id,
            ):
                return _PurgeCandidateLoadResult(
                    failure=UploadArchivePurgeResult(
                        outcome=UploadArchivePurgeOutcome.VERIFICATION_FAILED,
                        batch_id=batch.id,
                        status=batch_status,
                        total_item_count=batch.item_count,
                        error_code="ArchiveSnapshotConsistencyMismatch",
                    )
                )

            loaded_batch = _LoadedPurgeBatchState(
                batch_id=batch.id,
                status=batch_status,
                archive_key=batch.archive_key,
                format_version=batch.format_version,
                item_count=batch.item_count,
                completed_item_count=batch.completed_item_count,
                cleaned_item_count=batch.cleaned_item_count,
                archive_size_bytes=batch.archive_size_bytes,
                records_sha256=batch.records_sha256,
                manifest_sha256=batch.manifest_sha256,
                archive_sha256=batch.archive_sha256,
                verified_at=batch.verified_at,
            )
            loaded_items = tuple(
                _LoadedPurgeItemState(
                    item_id=item.id,
                    batch_id=item.batch_id,
                    operation_id=item.operation_id,
                    snapshot_sha256=item.snapshot_sha256,
                    snapshot=MappingProxyType(dict(item.snapshot)),
                )
                for item in items
            )
            loaded_operations = tuple(
                _LoadedPurgeSourceOperationState(
                    operation_id=operations_by_id[op_id].id,
                    status=str(operations_by_id[op_id].status),
                    updated_at=operations_by_id[op_id].updated_at,
                    canonical_snapshot=MappingProxyType(
                        build_upload_operation_snapshot(operations_by_id[op_id])
                    ),
                )
                for op_id in operation_ids
            )

            return _PurgeCandidateLoadResult(
                context=_PurgeCandidateContext(
                    batch=loaded_batch,
                    items=loaded_items,
                    operations=loaded_operations,
                    operation_ids=tuple(operation_ids),
                    cutoff_at=cutoff_at,
                    evaluated_at=effective_now,
                )
            )
        finally:
            await _safe_rollback(session)


async def preview_upload_archive_purge_candidates(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: UploadArchivePurgeConfig,
    now: Callable[[], datetime] | None = None,
) -> UploadArchivePurgePreview:
    """Preview old, verified, internally consistent archive batches.

    This function:
    - Selects only VERIFIED batches older than the explicit purge retention.
    - Excludes batches with leases, retries, prior purge events, or restoration.
    - Verifies archive item counts and snapshot checksums.
    - Compares snapshots against their live source operations.
    - Rebuilds canonical archive metadata from the snapshots.
    - Does not modify source operations, batches, items, or audit events.
    - Does not read or delete physical archive files.

    The physical archive file must be independently re-read and verified
    immediately before any source deletion in a later milestone.
    """

    if not config.enabled:
        return UploadArchivePurgePreview(
            enabled=False,
            retention_days=config.retention_days,
            cutoff_at=None,
            batch_size=config.batch_size,
            returned_count=0,
            has_more=False,
            items=(),
        )

    if config.retention_days is None:
        raise ValueError("retention_days is required when purging is enabled.")

    async with session_factory() as session:
        try:
            effective_now = (
                await session.scalar(select(func.now())) if now is None else now()
            )

            if effective_now is None:
                raise RuntimeError("Unable to determine the purge preview clock.")

            if effective_now.tzinfo is None or effective_now.utcoffset() is None:
                raise ValueError("Purge preview clock must be timezone-aware.")

            cutoff_at = effective_now - timedelta(days=config.retention_days)

            has_blocking_event = exists(
                select(KnowledgeDocumentUploadArchiveEvent.id).where(
                    KnowledgeDocumentUploadArchiveEvent.batch_id
                    == KnowledgeDocumentUploadArchiveBatch.id,
                    KnowledgeDocumentUploadArchiveEvent.event_type.in_(
                        BLOCKING_PURGE_EVENTS
                    ),
                )
            )

            has_verified_event = exists(
                select(KnowledgeDocumentUploadArchiveEvent.id).where(
                    KnowledgeDocumentUploadArchiveEvent.batch_id
                    == KnowledgeDocumentUploadArchiveBatch.id,
                    KnowledgeDocumentUploadArchiveEvent.event_type
                    == KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value,
                )
            )

            base_statement = (
                select(KnowledgeDocumentUploadArchiveBatch)
                .where(
                    KnowledgeDocumentUploadArchiveBatch.status
                    == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
                    KnowledgeDocumentUploadArchiveBatch.verified_at <= cutoff_at,
                    KnowledgeDocumentUploadArchiveBatch.purged_at.is_(None),
                    KnowledgeDocumentUploadArchiveBatch.archive_lease_token.is_(None),
                    KnowledgeDocumentUploadArchiveBatch.archive_lease_expires_at.is_(
                        None
                    ),
                    KnowledgeDocumentUploadArchiveBatch.next_attempt_at.is_(None),
                    KnowledgeDocumentUploadArchiveBatch.last_error_code.is_(None),
                    KnowledgeDocumentUploadArchiveBatch.format_version
                    == ARCHIVE_FORMAT_VERSION,
                    KnowledgeDocumentUploadArchiveBatch.item_count > 0,
                    KnowledgeDocumentUploadArchiveBatch.archive_size_bytes.is_not(None),
                    KnowledgeDocumentUploadArchiveBatch.archive_size_bytes
                    <= config.max_archive_bytes,
                    KnowledgeDocumentUploadArchiveBatch.archive_sha256.is_not(None),
                    KnowledgeDocumentUploadArchiveBatch.records_sha256.is_not(None),
                    KnowledgeDocumentUploadArchiveBatch.manifest_sha256.is_not(None),
                    has_verified_event,
                    ~has_blocking_event,
                )
                .order_by(
                    KnowledgeDocumentUploadArchiveBatch.verified_at.asc(),
                    KnowledgeDocumentUploadArchiveBatch.id.asc(),
                )
            )

            candidates: list[UploadArchivePurgeCandidate] = []
            last_verified_at: datetime | None = None
            last_batch_id: UUID | None = None
            has_more = False

            # Keyset pagination avoids skipping batches when invalid records
            # are excluded during snapshot and source-operation validation.
            while len(candidates) <= config.batch_size:
                statement = base_statement

                if last_verified_at is not None and last_batch_id is not None:
                    statement = statement.where(
                        or_(
                            KnowledgeDocumentUploadArchiveBatch.verified_at
                            > last_verified_at,
                            and_(
                                KnowledgeDocumentUploadArchiveBatch.verified_at
                                == last_verified_at,
                                KnowledgeDocumentUploadArchiveBatch.id > last_batch_id,
                            ),
                        )
                    )

                page = list(
                    (
                        await session.scalars(
                            statement.limit(PURGE_PREVIEW_SCAN_PAGE_SIZE)
                        )
                    ).all()
                )

                if not page:
                    break

                last_batch = page[-1]
                last_verified_at = last_batch.verified_at
                last_batch_id = last_batch.id

                page_batch_ids = [batch.id for batch in page]

                archive_items = list(
                    (
                        await session.scalars(
                            select(KnowledgeDocumentUploadArchiveItem)
                            .where(
                                KnowledgeDocumentUploadArchiveItem.batch_id.in_(
                                    page_batch_ids
                                )
                            )
                            .order_by(
                                KnowledgeDocumentUploadArchiveItem.batch_id,
                                KnowledgeDocumentUploadArchiveItem.operation_id,
                            )
                        )
                    ).all()
                )

                items_by_batch: dict[UUID, list[KnowledgeDocumentUploadArchiveItem]] = (
                    defaultdict(list)
                )

                for item in archive_items:
                    items_by_batch[item.batch_id].append(item)

                operation_ids = {item.operation_id for item in archive_items}

                operations = (
                    list(
                        (
                            await session.scalars(
                                select(KnowledgeDocumentUploadOperation).where(
                                    KnowledgeDocumentUploadOperation.id.in_(
                                        operation_ids
                                    )
                                )
                            )
                        ).all()
                    )
                    if operation_ids
                    else []
                )

                operations_by_id = {operation.id: operation for operation in operations}

                for batch in page:
                    if not _valid_batch_metadata(
                        batch, max_archive_bytes=config.max_archive_bytes
                    ):
                        continue

                    batch_items = items_by_batch.get(batch.id, [])

                    batch_operations = {
                        item.operation_id: operations_by_id[item.operation_id]
                        for item in batch_items
                        if item.operation_id in operations_by_id
                    }

                    if not _batch_snapshot_set_is_consistent(
                        batch=batch,
                        items=batch_items,
                        operations_by_id=batch_operations,
                    ):
                        continue

                    verified_at = batch.verified_at

                    if verified_at is None:
                        continue

                    candidates.append(
                        UploadArchivePurgeCandidate(
                            batch_id=batch.id,
                            archive_key=batch.archive_key,
                            verified_at=verified_at,
                            item_count=batch.item_count,
                            completed_item_count=batch.completed_item_count,
                            cleaned_item_count=batch.cleaned_item_count,
                            age_days=(effective_now - verified_at).days,
                        )
                    )

                    # One extra valid candidate establishes that another
                    # preview page exists.
                    if len(candidates) > config.batch_size:
                        has_more = True
                        break

                if has_more or len(page) < PURGE_PREVIEW_SCAN_PAGE_SIZE:
                    break

            # Return only the requested number of candidates.
            # The extra candidate is used only to calculate has_more.
            candidates = candidates[: config.batch_size]

            return UploadArchivePurgePreview(
                enabled=True,
                retention_days=config.retention_days,
                cutoff_at=cutoff_at,
                batch_size=config.batch_size,
                returned_count=len(candidates),
                has_more=has_more,
                items=tuple(candidates),
            )

        finally:
            await _safe_rollback(session)


__all__ = [
    "MAX_UPLOAD_ARCHIVE_PURGE_BATCH_SIZE",
    "PURGE_PREVIEW_SCAN_PAGE_SIZE",
    "UploadArchivePurgeCandidate",
    "UploadArchivePurgeConfig",
    "UploadArchivePurgeOutcome",
    "UploadArchivePurgePreview",
    "UploadArchivePurgeResult",
    "preview_upload_archive_purge_candidates",
    "purge_verified_upload_archive_batch",
]
