"""Independent verification service for written knowledge upload archives."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Coroutine, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.services.knowledge_document_upload_archive_batch import (
    validate_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    calculate_snapshot_sha256,
    canonical_json_bytes,
)
from app.services.knowledge_document_upload_archive_writer import (
    DEFAULT_ARCHIVE_CHUNK_SIZE,
    compute_archive_retry_delay_seconds,
)
from app.services.storage.base import StorageBackend
from app.services.storage.exceptions import (
    InvalidStorageKeyError,
    ObjectNotFoundError,
    StorageError,
    StorageLimitExceededError,
)

logger = logging.getLogger("supportflow.knowledge_upload_archive_verifier")

_EXPECTED_MANIFEST_KEYS = frozenset(
    {
        "archive_batch_id",
        "schema_version",
        "operation_ids",
        "record_count",
        "records_sha256",
    }
)


class ArchiveVerificationLeaseLostError(Exception):
    """The archive verifier lost ownership of its fenced batch lease."""


class ArchiveIntegrityVerificationError(Exception):
    """Permanent integrity or format failure detected during verification."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class UploadArchiveVerificationOutcome(StrEnum):
    """Outcome of attempting to verify one archive_written batch."""

    VERIFIED = "verified"
    NO_CANDIDATE = "no_candidate"
    LEASE_LOST = "lease_lost"
    RETRYABLE_FAILURE = "retryable_failure"
    MANUAL_REVIEW = "manual_review"


@dataclass(frozen=True, slots=True)
class UploadArchiveVerifierConfig:
    """Validated lease, heartbeat, size-limit, and retry settings for verifier."""

    lease_seconds: float = 120.0
    heartbeat_interval_seconds: float | None = 30.0
    max_archive_bytes: int = 50 * 1024 * 1024
    chunk_size: int = DEFAULT_ARCHIVE_CHUNK_SIZE
    max_attempts: int = 5
    base_backoff_seconds: int = 30
    max_backoff_seconds: int = 1800

    def __post_init__(self) -> None:
        if isinstance(self.lease_seconds, bool) or self.lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive.")
        if self.heartbeat_interval_seconds is not None:
            if (
                isinstance(self.heartbeat_interval_seconds, bool)
                or self.heartbeat_interval_seconds <= 0
            ):
                raise ValueError("heartbeat_interval_seconds must be positive.")
            if self.heartbeat_interval_seconds >= self.lease_seconds:
                raise ValueError(
                    "heartbeat_interval_seconds must be shorter than lease_seconds."
                )
        if isinstance(self.max_archive_bytes, bool) or self.max_archive_bytes <= 0:
            raise ValueError("max_archive_bytes must be a positive integer.")
        if isinstance(self.chunk_size, bool) or self.chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")
        if isinstance(self.max_attempts, bool) or self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        if isinstance(self.base_backoff_seconds, bool) or self.base_backoff_seconds < 1:
            raise ValueError("base_backoff_seconds must be at least 1.")
        if (
            isinstance(self.max_backoff_seconds, bool)
            or self.max_backoff_seconds < self.base_backoff_seconds
        ):
            raise ValueError(
                "max_backoff_seconds must be greater than or equal to "
                "base_backoff_seconds."
            )

    @classmethod
    def from_settings(cls, settings_obj: Settings) -> UploadArchiveVerifierConfig:
        """Build a verifier configuration from application settings."""
        return cls(
            lease_seconds=settings_obj.UPLOAD_ARCHIVE_LEASE_SECONDS,
            heartbeat_interval_seconds=settings_obj.UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS,
            max_archive_bytes=settings_obj.UPLOAD_ARCHIVE_MAX_BYTES,
            max_attempts=settings_obj.UPLOAD_ARCHIVE_VERIFICATION_MAX_ATTEMPTS,
            base_backoff_seconds=settings_obj.UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS,
            max_backoff_seconds=settings_obj.UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS,
        )


@dataclass(frozen=True, slots=True)
class _ClaimedVerificationBatch:
    """Detached snapshot of one claimed archive_written batch."""

    batch_id: UUID
    archive_key: str
    format_version: int
    item_count: int
    archive_size_bytes: int | None
    records_sha256: str | None
    manifest_sha256: str | None
    archive_sha256: str | None
    verification_attempt_count: int
    lease_token: UUID


@dataclass(frozen=True, slots=True)
class VerifiedArchiveSummary:
    """Integrity summary produced by independent byte-level verification."""

    batch_id: UUID
    record_count: int
    archive_size_bytes: int
    records_sha256: str
    manifest_sha256: str
    archive_sha256: str


@dataclass(frozen=True, slots=True)
class UploadArchiveVerificationResult:
    """Structured result of verifying one archive_written batch."""

    outcome: UploadArchiveVerificationOutcome
    batch_id: UUID | None = None
    archive_key: str | None = None
    status: str | None = None
    verification_attempt_count: int | None = None
    verified_at: datetime | None = None
    archive_size_bytes: int | None = None
    records_sha256: str | None = None
    manifest_sha256: str | None = None
    archive_sha256: str | None = None
    error_code: str | None = None
    next_attempt_at: datetime | None = None


def _validate_aware_now(value: datetime | None) -> datetime:
    if value is None:
        raise RuntimeError("Unable to determine the archive verifier clock.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Archive verifier clock must be timezone-aware.")
    return value


def _sanitize_error_code(exc: BaseException) -> str:
    if isinstance(exc, ArchiveIntegrityVerificationError):
        return exc.error_code[:128]
    name = type(exc).__name__.strip() or "ArchiveVerificationError"
    return name[:128]


def _reject_json_constant(constant: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {constant}")


def _parse_canonical_json_line(line_bytes: bytes, *, label: str) -> dict[str, Any]:
    try:
        decoded = line_bytes.decode("utf-8")
        parsed = json.loads(decoded, parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ArchiveIntegrityVerificationError(
            f"Malformed{label}Json",
            f"Malformed {label} JSONL line.",
        ) from exc

    if not isinstance(parsed, dict):
        raise ArchiveIntegrityVerificationError(
            f"Invalid{label}Type",
            f"{label} JSONL line must decode to a JSON object.",
        )

    if canonical_json_bytes(parsed) != line_bytes:
        raise ArchiveIntegrityVerificationError(
            f"NonCanonical{label}Json",
            f"{label} JSONL line is not canonically serialized.",
        )

    return parsed


def verify_archive_payload(
    *,
    archive_bytes: bytes,
    expected_batch_id: UUID,
    expected_format_version: int,
    expected_item_count: int,
    expected_archive_size_bytes: int | None,
    expected_records_sha256: str | None,
    expected_manifest_sha256: str | None,
    expected_archive_sha256: str | None,
    persisted_items: Sequence[KnowledgeDocumentUploadArchiveItem],
) -> VerifiedArchiveSummary:
    """Independently parse and verify stored archive bytes against DB metadata."""
    if (
        expected_archive_size_bytes is None
        or expected_records_sha256 is None
        or expected_manifest_sha256 is None
        or expected_archive_sha256 is None
    ):
        raise ArchiveIntegrityVerificationError(
            "MissingExpectedArchiveMetadata",
            "Batch is missing persisted archive checksums or size.",
        )

    actual_size = len(archive_bytes)
    if actual_size != expected_archive_size_bytes:
        raise ArchiveIntegrityVerificationError(
            "ArchiveSizeMismatch",
            "Stored archive size does not match persisted archive_size_bytes.",
        )

    actual_archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    if actual_archive_sha256 != expected_archive_sha256:
        raise ArchiveIntegrityVerificationError(
            "ArchiveChecksumMismatch",
            "Stored archive SHA-256 does not match persisted archive_sha256.",
        )

    if not archive_bytes.endswith(b"\n"):
        raise ArchiveIntegrityVerificationError(
            "MalformedArchiveJsonl",
            "Archive payload must end with a single newline delimiter.",
        )

    lines = archive_bytes[:-1].split(b"\n")
    if len(lines) < 2 or any(not line for line in lines):
        raise ArchiveIntegrityVerificationError(
            "MalformedArchiveJsonl",
            "Archive payload must contain a manifest line and at least one record.",
        )

    manifest_line_bytes = lines[0]
    record_lines_bytes = lines[1:]
    records_bytes = b"".join(line + b"\n" for line in record_lines_bytes)

    actual_manifest_sha256 = hashlib.sha256(manifest_line_bytes).hexdigest()
    if actual_manifest_sha256 != expected_manifest_sha256:
        raise ArchiveIntegrityVerificationError(
            "ManifestChecksumMismatch",
            "Stored manifest SHA-256 does not match persisted manifest_sha256.",
        )

    actual_records_sha256 = hashlib.sha256(records_bytes).hexdigest()
    if actual_records_sha256 != expected_records_sha256:
        raise ArchiveIntegrityVerificationError(
            "RecordsChecksumMismatch",
            "Stored records SHA-256 does not match persisted records_sha256.",
        )

    manifest = _parse_canonical_json_line(manifest_line_bytes, label="Manifest")
    if set(manifest) != _EXPECTED_MANIFEST_KEYS:
        raise ArchiveIntegrityVerificationError(
            "InvalidManifestSchema",
            "Manifest keys do not match the expected schema.",
        )

    schema_version = manifest["schema_version"]
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != ARCHIVE_FORMAT_VERSION
        or schema_version != expected_format_version
    ):
        raise ArchiveIntegrityVerificationError(
            "UnsupportedArchiveFormatVersion",
            "Manifest schema_version does not match supported format version.",
        )

    if manifest["archive_batch_id"] != str(expected_batch_id):
        raise ArchiveIntegrityVerificationError(
            "ManifestBatchIdMismatch",
            "Manifest archive_batch_id does not match claimed batch ID.",
        )

    if manifest["records_sha256"] != actual_records_sha256:
        raise ArchiveIntegrityVerificationError(
            "ManifestRecordsChecksumMismatch",
            "Manifest records_sha256 does not match computed records SHA-256.",
        )

    record_count = manifest["record_count"]
    if (
        isinstance(record_count, bool)
        or not isinstance(record_count, int)
        or record_count != expected_item_count
        or record_count != len(record_lines_bytes)
    ):
        raise ArchiveIntegrityVerificationError(
            "ArchiveRecordCountMismatch",
            "Manifest record_count does not match record lines or batch item_count.",
        )

    raw_op_ids = manifest["operation_ids"]
    if not isinstance(raw_op_ids, list) or len(raw_op_ids) != len(record_lines_bytes):
        raise ArchiveIntegrityVerificationError(
            "InvalidManifestOperationIds",
            "Manifest operation_ids must match record line count.",
        )

    manifest_op_ids: list[UUID] = []
    seen_manifest_ops: set[UUID] = set()
    for raw_op_id in raw_op_ids:
        if not isinstance(raw_op_id, str):
            raise ArchiveIntegrityVerificationError(
                "InvalidManifestOperationIds",
                "Manifest operation_id entries must be strings.",
            )
        try:
            parsed_op_id = UUID(raw_op_id)
        except ValueError as exc:
            raise ArchiveIntegrityVerificationError(
                "InvalidManifestOperationIds",
                "Manifest contains invalid operation_id UUID.",
            ) from exc
        if str(parsed_op_id) != raw_op_id or parsed_op_id in seen_manifest_ops:
            raise ArchiveIntegrityVerificationError(
                "InvalidManifestOperationIds",
                "Manifest operation_ids must be canonical unique UUIDs.",
            )
        seen_manifest_ops.add(parsed_op_id)
        manifest_op_ids.append(parsed_op_id)

    if manifest_op_ids != sorted(manifest_op_ids):
        raise ArchiveIntegrityVerificationError(
            "InvalidManifestOperationOrder",
            "Manifest operation_ids must be sorted ascending.",
        )

    if len(persisted_items) != expected_item_count:
        raise ArchiveIntegrityVerificationError(
            "PersistedItemCountMismatch",
            "Persisted archive item count does not match batch item_count.",
        )

    persisted_by_op_id: dict[UUID, KnowledgeDocumentUploadArchiveItem] = {}
    for item in persisted_items:
        if (
            item.batch_id != expected_batch_id
            or item.operation_id in persisted_by_op_id
        ):
            raise ArchiveIntegrityVerificationError(
                "PersistedItemIntegrityError",
                "Persisted archive items are inconsistent.",
            )
        persisted_by_op_id[item.operation_id] = item

    if set(persisted_by_op_id) != seen_manifest_ops:
        raise ArchiveIntegrityVerificationError(
            "ArchiveOperationSetMismatch",
            "Manifest operation_ids do not match persisted archive items.",
        )

    seen_record_ops: set[UUID] = set()
    for index, record_line_bytes in enumerate(record_lines_bytes):
        record = _parse_canonical_json_line(record_line_bytes, label="Record")
        if record.get("snapshot_version") != expected_format_version:
            raise ArchiveIntegrityVerificationError(
                "UnsupportedRecordSnapshotVersion",
                "Record snapshot_version does not match batch format_version.",
            )

        raw_record_op_id = record.get("operation_id")
        if not isinstance(raw_record_op_id, str):
            raise ArchiveIntegrityVerificationError(
                "InvalidRecordOperationId",
                "Record is missing a string operation_id.",
            )
        try:
            record_op_id = UUID(raw_record_op_id)
        except ValueError as exc:
            raise ArchiveIntegrityVerificationError(
                "InvalidRecordOperationId",
                "Record operation_id is not a valid UUID.",
            ) from exc

        if str(record_op_id) != raw_record_op_id or record_op_id in seen_record_ops:
            raise ArchiveIntegrityVerificationError(
                "DuplicateOrInvalidRecordOperationId",
                "Record operation_id must be canonical and unique.",
            )
        seen_record_ops.add(record_op_id)

        if record_op_id != manifest_op_ids[index]:
            raise ArchiveIntegrityVerificationError(
                "RecordOperationOrderMismatch",
                "Record ordering does not match manifest operation_ids.",
            )

        persisted_item = persisted_by_op_id[record_op_id]
        if calculate_snapshot_sha256(record) != persisted_item.snapshot_sha256:
            raise ArchiveIntegrityVerificationError(
                "RecordSnapshotChecksumMismatch",
                "Record snapshot SHA-256 does not match persisted snapshot_sha256.",
            )

        if record != persisted_item.snapshot:
            raise ArchiveIntegrityVerificationError(
                "RecordSnapshotMismatch",
                "Record snapshot does not match persisted archive item snapshot.",
            )

    return VerifiedArchiveSummary(
        batch_id=expected_batch_id,
        record_count=record_count,
        archive_size_bytes=actual_size,
        records_sha256=actual_records_sha256,
        manifest_sha256=actual_manifest_sha256,
        archive_sha256=actual_archive_sha256,
    )


async def _claim_written_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: UploadArchiveVerifierConfig,
    batch_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> _ClaimedVerificationBatch | None:
    """Claim one archive_written batch with SKIP LOCKED and a fenced lease token."""
    lease_delta = timedelta(seconds=config.lease_seconds)

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        lease_expires_at = effective_now + lease_delta

        predicates: list[Any] = [
            KnowledgeDocumentUploadArchiveBatch.status
            == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
            KnowledgeDocumentUploadArchiveBatch.verification_attempt_count
            < config.max_attempts,
            or_(
                KnowledgeDocumentUploadArchiveBatch.next_attempt_at.is_(None),
                KnowledgeDocumentUploadArchiveBatch.next_attempt_at <= effective_now,
            ),
            or_(
                KnowledgeDocumentUploadArchiveBatch.archive_lease_token.is_(None),
                KnowledgeDocumentUploadArchiveBatch.archive_lease_expires_at
                <= effective_now,
            ),
        ]
        if batch_id is not None:
            predicates.append(KnowledgeDocumentUploadArchiveBatch.id == batch_id)

        stmt = (
            select(KnowledgeDocumentUploadArchiveBatch)
            .where(*predicates)
            .order_by(
                KnowledgeDocumentUploadArchiveBatch.next_attempt_at.asc().nullsfirst(),
                KnowledgeDocumentUploadArchiveBatch.created_at.asc(),
                KnowledgeDocumentUploadArchiveBatch.id.asc(),
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )

        batch = await session.scalar(stmt)
        if batch is None:
            return None

        lease_token = uuid4()
        batch.verification_attempt_count += 1
        batch.next_attempt_at = None
        batch.archive_lease_token = lease_token
        batch.archive_lease_expires_at = lease_expires_at
        batch.updated_at = effective_now
        await session.flush()

        return _ClaimedVerificationBatch(
            batch_id=batch.id,
            archive_key=batch.archive_key,
            format_version=batch.format_version,
            item_count=batch.item_count,
            archive_size_bytes=batch.archive_size_bytes,
            records_sha256=batch.records_sha256,
            manifest_sha256=batch.manifest_sha256,
            archive_sha256=batch.archive_sha256,
            verification_attempt_count=batch.verification_attempt_count,
            lease_token=lease_token,
        )


async def renew_archive_verification_lease(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: UUID,
    lease_token: UUID,
    config: UploadArchiveVerifierConfig,
    now: Callable[[], datetime] | None = None,
) -> bool:
    """Extend archive_lease_expires_at atomically; return False if ownership lost."""
    lease_delta = timedelta(seconds=config.lease_seconds)

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        new_expiry = effective_now + lease_delta

        stmt = (
            update(KnowledgeDocumentUploadArchiveBatch)
            .where(
                KnowledgeDocumentUploadArchiveBatch.id == batch_id,
                KnowledgeDocumentUploadArchiveBatch.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
                KnowledgeDocumentUploadArchiveBatch.archive_lease_token == lease_token,
                KnowledgeDocumentUploadArchiveBatch.archive_lease_expires_at
                > effective_now,
            )
            .values(
                archive_lease_expires_at=new_expiry,
                updated_at=effective_now,
            )
            .returning(KnowledgeDocumentUploadArchiveBatch.id)
        )
        renewed_id = await session.scalar(stmt)
        return renewed_id is not None


async def _run_verification_lease_heartbeat(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedVerificationBatch,
    config: UploadArchiveVerifierConfig,
    now: Callable[[], datetime] | None,
    stop_event: asyncio.Event,
    lease_lost_event: asyncio.Event,
) -> None:
    interval = config.heartbeat_interval_seconds
    if interval is None:
        return

    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except TimeoutError:
            pass

        try:
            renewed = await renew_archive_verification_lease(
                session_factory=session_factory,
                batch_id=claimed.batch_id,
                lease_token=claimed.lease_token,
                config=config,
                now=now,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "Archive verification lease heartbeat failed transiently.",
                extra={"batch_id": str(claimed.batch_id)},
            )
            continue

        if not renewed:
            logger.warning(
                "Archive verification lease ownership lost during storage read.",
                extra={"batch_id": str(claimed.batch_id)},
            )
            lease_lost_event.set()
            return


async def _run_storage_with_verification_heartbeat[T](
    coro: Coroutine[Any, Any, T],
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedVerificationBatch,
    config: UploadArchiveVerifierConfig,
    now: Callable[[], datetime] | None,
) -> T:
    if config.heartbeat_interval_seconds is None:
        return await coro

    stop_event = asyncio.Event()
    lease_lost_event = asyncio.Event()
    io_task = asyncio.create_task(coro)
    lease_lost_task = asyncio.create_task(lease_lost_event.wait())
    heartbeat_task = asyncio.create_task(
        _run_verification_lease_heartbeat(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
            stop_event=stop_event,
            lease_lost_event=lease_lost_event,
        )
    )

    try:
        done, _ = await asyncio.wait(
            {io_task, lease_lost_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if lease_lost_task in done and io_task not in done:
            io_task.cancel()
            with suppress(asyncio.CancelledError):
                await io_task
            raise ArchiveVerificationLeaseLostError(
                "Archive verification lease ownership lost during storage read."
            )

        result = await io_task
        if lease_lost_event.is_set():
            raise ArchiveVerificationLeaseLostError(
                "Archive verification lease ownership lost during storage read."
            )
        return result
    finally:
        stop_event.set()
        for task in (lease_lost_task, heartbeat_task):
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if not io_task.done():
            io_task.cancel()
            with suppress(asyncio.CancelledError):
                await io_task


async def _read_archive_bytes_bounded(
    *,
    storage: StorageBackend,
    archive_key: str,
    max_bytes: int,
    chunk_size: int,
) -> bytes:
    """Read stored archive bytes through StorageBackend with strict size bounding."""
    validate_archive_storage_key(archive_key)

    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in storage.open_read(archive_key, chunk_size=chunk_size):
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise StorageLimitExceededError(
                "Stored archive exceeds configured maximum verification size."
            )
        chunks.append(chunk)

    return b"".join(chunks)


async def _load_persisted_items(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: UUID,
) -> list[KnowledgeDocumentUploadArchiveItem]:
    async with session_factory() as session:
        return list(
            (
                await session.scalars(
                    select(KnowledgeDocumentUploadArchiveItem)
                    .where(KnowledgeDocumentUploadArchiveItem.batch_id == batch_id)
                    .order_by(KnowledgeDocumentUploadArchiveItem.operation_id.asc())
                )
            ).all()
        )


async def _finalize_archive_verified(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedVerificationBatch,
    summary: VerifiedArchiveSummary,
    actor_user_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> datetime | None:
    """Conditionally transition batch to VERIFIED if lease ownership holds."""
    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        stmt = (
            update(KnowledgeDocumentUploadArchiveBatch)
            .where(
                KnowledgeDocumentUploadArchiveBatch.id == claimed.batch_id,
                KnowledgeDocumentUploadArchiveBatch.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
                KnowledgeDocumentUploadArchiveBatch.archive_lease_token
                == claimed.lease_token,
            )
            .values(
                status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
                verified_at=effective_now,
                last_error_code=None,
                next_attempt_at=None,
                archive_lease_token=None,
                archive_lease_expires_at=None,
                updated_at=effective_now,
            )
            .returning(KnowledgeDocumentUploadArchiveBatch.id)
        )
        updated_id = await session.scalar(stmt)
        if updated_id is None:
            return None

        event = KnowledgeDocumentUploadArchiveEvent(
            batch_id=claimed.batch_id,
            operation_id=None,
            actor_user_id=actor_user_id,
            event_type=KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value,
            details={
                "archive_key": claimed.archive_key,
                "record_count": summary.record_count,
                "archive_size_bytes": summary.archive_size_bytes,
                "records_sha256": summary.records_sha256,
                "manifest_sha256": summary.manifest_sha256,
                "archive_sha256": summary.archive_sha256,
                "verification_attempt_count": claimed.verification_attempt_count,
            },
        )
        session.add(event)
        await session.flush()
        return effective_now


@dataclass(frozen=True, slots=True)
class _RecordedVerificationFailure:
    recorded: bool
    manual_review: bool
    next_attempt_at: datetime | None


async def _record_verification_failure(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedVerificationBatch,
    config: UploadArchiveVerifierConfig,
    error_code: str,
    manual_review: bool,
    actor_user_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> _RecordedVerificationFailure:
    """Conditionally release the lease and schedule retry or manual review."""
    exhausted = (
        not manual_review and claimed.verification_attempt_count >= config.max_attempts
    )
    effective_manual_review = manual_review or exhausted
    target_status = (
        KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
        if effective_manual_review
        else KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
    )
    event_type = (
        KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value
        if effective_manual_review
        else KnowledgeDocumentUploadArchiveEventType.BATCH_FAILED.value
    )

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        next_attempt_at: datetime | None = None
        delay_seconds: int | None = None
        if not effective_manual_review:
            delay_seconds = compute_archive_retry_delay_seconds(
                attempt_count=claimed.verification_attempt_count,
                base_backoff_seconds=config.base_backoff_seconds,
                max_backoff_seconds=config.max_backoff_seconds,
            )
            next_attempt_at = effective_now + timedelta(seconds=delay_seconds)

        stmt = (
            update(KnowledgeDocumentUploadArchiveBatch)
            .where(
                KnowledgeDocumentUploadArchiveBatch.id == claimed.batch_id,
                KnowledgeDocumentUploadArchiveBatch.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
                KnowledgeDocumentUploadArchiveBatch.archive_lease_token
                == claimed.lease_token,
            )
            .values(
                status=target_status,
                last_error_code=error_code,
                next_attempt_at=next_attempt_at,
                archive_lease_token=None,
                archive_lease_expires_at=None,
                updated_at=effective_now,
            )
            .returning(KnowledgeDocumentUploadArchiveBatch.id)
        )
        updated_id = await session.scalar(stmt)
        if updated_id is None:
            return _RecordedVerificationFailure(
                recorded=False,
                manual_review=False,
                next_attempt_at=None,
            )

        details: dict[str, Any] = {
            "archive_key": claimed.archive_key,
            "error_code": error_code,
            "verification_attempt_count": claimed.verification_attempt_count,
        }
        if exhausted:
            details["verification_attempts_exhausted"] = True
        if delay_seconds is not None and next_attempt_at is not None:
            details["retry_delay_seconds"] = delay_seconds
            details["next_attempt_at"] = next_attempt_at.isoformat()

        event = KnowledgeDocumentUploadArchiveEvent(
            batch_id=claimed.batch_id,
            operation_id=None,
            actor_user_id=actor_user_id,
            event_type=event_type,
            details=details,
        )
        session.add(event)
        await session.flush()
        return _RecordedVerificationFailure(
            recorded=True,
            manual_review=effective_manual_review,
            next_attempt_at=next_attempt_at,
        )


async def verify_next_upload_archive_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    config: UploadArchiveVerifierConfig,
    batch_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchiveVerificationResult:
    """Claim, read, and independently verify one archive_written batch."""
    claimed = await _claim_written_batch(
        session_factory=session_factory,
        config=config,
        batch_id=batch_id,
        now=now,
    )
    if claimed is None:
        return UploadArchiveVerificationResult(
            outcome=UploadArchiveVerificationOutcome.NO_CANDIDATE,
            batch_id=batch_id,
        )

    try:
        archive_bytes = await _run_storage_with_verification_heartbeat(
            _read_archive_bytes_bounded(
                storage=storage,
                archive_key=claimed.archive_key,
                max_bytes=config.max_archive_bytes,
                chunk_size=config.chunk_size,
            ),
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
        )
        persisted_items = await _load_persisted_items(
            session_factory=session_factory,
            batch_id=claimed.batch_id,
        )
        summary = verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=claimed.batch_id,
            expected_format_version=claimed.format_version,
            expected_item_count=claimed.item_count,
            expected_archive_size_bytes=claimed.archive_size_bytes,
            expected_records_sha256=claimed.records_sha256,
            expected_manifest_sha256=claimed.manifest_sha256,
            expected_archive_sha256=claimed.archive_sha256,
            persisted_items=persisted_items,
        )
    except ArchiveVerificationLeaseLostError:
        return UploadArchiveVerificationResult(
            outcome=UploadArchiveVerificationOutcome.LEASE_LOST,
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            verification_attempt_count=claimed.verification_attempt_count,
        )
    except asyncio.CancelledError:
        error_code = _sanitize_error_code(asyncio.CancelledError())
        with suppress(Exception):
            await asyncio.shield(
                _record_verification_failure(
                    session_factory=session_factory,
                    claimed=claimed,
                    config=config,
                    error_code=error_code,
                    manual_review=False,
                    actor_user_id=actor_user_id,
                    now=now,
                )
            )
        raise
    except (
        ArchiveIntegrityVerificationError,
        ObjectNotFoundError,
        InvalidStorageKeyError,
        StorageLimitExceededError,
    ) as exc:
        error_code = _sanitize_error_code(exc)
        failure_state = await _record_verification_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error_code=error_code,
            manual_review=True,
            actor_user_id=actor_user_id,
            now=now,
        )
        return UploadArchiveVerificationResult(
            outcome=(
                UploadArchiveVerificationOutcome.MANUAL_REVIEW
                if failure_state.recorded
                else UploadArchiveVerificationOutcome.LEASE_LOST
            ),
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            status=(
                KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
                if failure_state.recorded
                else None
            ),
            verification_attempt_count=claimed.verification_attempt_count,
            error_code=error_code if failure_state.recorded else None,
        )
    except (StorageError, OSError) as exc:
        error_code = _sanitize_error_code(exc)
        logger.warning(
            "Archive verification storage read failed.",
            extra={
                "batch_id": str(claimed.batch_id),
                "error_code": error_code,
            },
        )
        failure_state = await _record_verification_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error_code=error_code,
            manual_review=False,
            actor_user_id=actor_user_id,
            now=now,
        )
        if not failure_state.recorded:
            return UploadArchiveVerificationResult(
                outcome=UploadArchiveVerificationOutcome.LEASE_LOST,
                batch_id=claimed.batch_id,
                archive_key=claimed.archive_key,
                verification_attempt_count=claimed.verification_attempt_count,
            )
        return UploadArchiveVerificationResult(
            outcome=(
                UploadArchiveVerificationOutcome.MANUAL_REVIEW
                if failure_state.manual_review
                else UploadArchiveVerificationOutcome.RETRYABLE_FAILURE
            ),
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            status=(
                KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
                if failure_state.manual_review
                else KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
            ),
            verification_attempt_count=claimed.verification_attempt_count,
            error_code=error_code,
            next_attempt_at=failure_state.next_attempt_at,
        )

    verified_at = await _finalize_archive_verified(
        session_factory=session_factory,
        claimed=claimed,
        summary=summary,
        actor_user_id=actor_user_id,
        now=now,
    )
    if verified_at is None:
        return UploadArchiveVerificationResult(
            outcome=UploadArchiveVerificationOutcome.LEASE_LOST,
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            verification_attempt_count=claimed.verification_attempt_count,
        )

    return UploadArchiveVerificationResult(
        outcome=UploadArchiveVerificationOutcome.VERIFIED,
        batch_id=claimed.batch_id,
        archive_key=claimed.archive_key,
        status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
        verification_attempt_count=claimed.verification_attempt_count,
        verified_at=verified_at,
        archive_size_bytes=summary.archive_size_bytes,
        records_sha256=summary.records_sha256,
        manifest_sha256=summary.manifest_sha256,
        archive_sha256=summary.archive_sha256,
    )


__all__ = [
    "ArchiveIntegrityVerificationError",
    "ArchiveVerificationLeaseLostError",
    "UploadArchiveVerificationOutcome",
    "UploadArchiveVerificationResult",
    "UploadArchiveVerifierConfig",
    "VerifiedArchiveSummary",
    "renew_archive_verification_lease",
    "verify_archive_payload",
    "verify_next_upload_archive_batch",
]
