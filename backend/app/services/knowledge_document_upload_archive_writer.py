"""Reliable archive file writer for prepared knowledge upload archive batches."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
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
    ARCHIVE_STORAGE_NAMESPACE,
    validate_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_format import (
    SerializedArchiveBatch,
    serialize_archive_batch,
)
from app.services.storage.base import StorageBackend
from app.services.storage.exceptions import (
    InvalidStorageKeyError,
    ObjectAlreadyExistsError,
    ObjectNotFoundError,
    StorageError,
    StorageLimitExceededError,
)

logger = logging.getLogger("supportflow.knowledge_upload_archive_writer")

DEFAULT_ARCHIVE_CHUNK_SIZE = 1024 * 1024
ARCHIVE_OBJECT_CONFLICT_ERROR_CODE = "ArchiveObjectConflict"
ARCHIVE_VALIDATION_ERROR_CODE = "ArchiveValidationError"
ARCHIVE_PAYLOAD_TOO_LARGE_ERROR_CODE = "ArchivePayloadTooLarge"


class ArchiveLeaseLostError(Exception):
    """The archive writer lost ownership of its fenced batch lease."""


class _ArchiveObjectConflictError(Exception):
    """An existing object at archive_key does not match the expected payload."""


class _ArchiveValidationError(Exception):
    """Persisted batch or item metadata failed pre-write validation."""


class _ArchivePayloadTooLargeError(Exception):
    """Serialized archive payload exceeds configured max_archive_bytes."""


class UploadArchiveWriteOutcome(StrEnum):
    """Outcome of attempting to write one prepared archive batch."""

    WRITTEN = "written"
    RECOVERED_EXISTING = "recovered_existing"
    NO_CANDIDATE = "no_candidate"
    LEASE_LOST = "lease_lost"
    RETRYABLE_FAILURE = "retryable_failure"
    MANUAL_REVIEW = "manual_review"


@dataclass(frozen=True, slots=True)
class UploadArchiveWriterConfig:
    """Validated lease, heartbeat, chunking, and payload-size settings."""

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
                "max_backoff_seconds must be greater than or equal to base_backoff_seconds."
            )

    @classmethod
    def from_settings(cls, settings_obj: Settings) -> UploadArchiveWriterConfig:
        """Build an archive writer configuration from application settings."""
        return cls(
            lease_seconds=settings_obj.UPLOAD_ARCHIVE_LEASE_SECONDS,
            heartbeat_interval_seconds=settings_obj.UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS,
            max_archive_bytes=settings_obj.UPLOAD_ARCHIVE_MAX_BYTES,
            max_attempts=settings_obj.UPLOAD_ARCHIVE_MAX_ATTEMPTS,
            base_backoff_seconds=settings_obj.UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS,
            max_backoff_seconds=settings_obj.UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS,
        )


@dataclass(frozen=True, slots=True)
class _ClaimedArchiveBatch:
    """Detached snapshot of one claimed archive batch."""

    batch_id: UUID
    archive_key: str
    format_version: int
    item_count: int
    attempt_count: int
    lease_token: UUID


@dataclass(frozen=True, slots=True)
class UploadArchiveWriteResult:
    """Structured result of writing one prepared archive batch."""

    outcome: UploadArchiveWriteOutcome
    batch_id: UUID | None = None
    archive_key: str | None = None
    status: str | None = None
    attempt_count: int | None = None
    archive_size_bytes: int | None = None
    records_sha256: str | None = None
    manifest_sha256: str | None = None
    archive_sha256: str | None = None
    error_code: str | None = None
    next_attempt_at: datetime | None = None


def compute_archive_retry_delay_seconds(
    *,
    attempt_count: int,
    base_backoff_seconds: int,
    max_backoff_seconds: int,
) -> int:
    """Compute bounded exponential backoff in seconds for archive write retries."""
    exponent = max(0, attempt_count - 1)
    delay = base_backoff_seconds * (2**exponent)
    return min(delay, max_backoff_seconds)


def _db_now_expr(now: Callable[[], datetime] | None) -> Any:
    return func.now() if now is None else now()


def _validate_aware_now(value: datetime | None) -> datetime:
    if value is None:
        raise RuntimeError("Unable to determine the archive writer clock.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Archive writer clock must be timezone-aware.")
    return value


def _sanitize_error_code(exc: BaseException) -> str:
    if isinstance(exc, _ArchiveObjectConflictError):
        return ARCHIVE_OBJECT_CONFLICT_ERROR_CODE
    if isinstance(exc, _ArchivePayloadTooLargeError):
        return ARCHIVE_PAYLOAD_TOO_LARGE_ERROR_CODE
    if isinstance(exc, _ArchiveValidationError):
        return ARCHIVE_VALIDATION_ERROR_CODE
    name = type(exc).__name__.strip() or "ArchiveWriteError"
    return name[:128]


async def _iter_bytes_chunks(
    payload: bytes,
    *,
    chunk_size: int,
) -> AsyncIterator[bytes]:
    for offset in range(0, len(payload), chunk_size):
        yield payload[offset : offset + chunk_size]


async def _claim_prepared_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: UploadArchiveWriterConfig,
    batch_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> _ClaimedArchiveBatch | None:
    """Claim one prepared batch with SKIP LOCKED and a fenced lease token."""
    lease_delta = timedelta(seconds=config.lease_seconds)

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        lease_expires_at = effective_now + lease_delta

        predicates: list[Any] = [
            KnowledgeDocumentUploadArchiveBatch.status
            == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
            KnowledgeDocumentUploadArchiveBatch.attempt_count < config.max_attempts,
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
        batch.attempt_count += 1
        batch.next_attempt_at = lease_expires_at
        batch.archive_lease_token = lease_token
        batch.archive_lease_expires_at = lease_expires_at
        batch.updated_at = effective_now
        await session.flush()

        return _ClaimedArchiveBatch(
            batch_id=batch.id,
            archive_key=batch.archive_key,
            format_version=batch.format_version,
            item_count=batch.item_count,
            attempt_count=batch.attempt_count,
            lease_token=lease_token,
        )


async def _load_and_serialize_claimed_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedArchiveBatch,
    config: UploadArchiveWriterConfig,
) -> SerializedArchiveBatch:
    """Load persisted archive items, validate invariants, and serialize."""
    try:
        validate_archive_storage_key(claimed.archive_key)
    except InvalidStorageKeyError as exc:
        raise _ArchiveValidationError("Invalid archive storage key.") from exc

    async with session_factory() as session:
        items = list(
            (
                await session.scalars(
                    select(KnowledgeDocumentUploadArchiveItem)
                    .where(
                        KnowledgeDocumentUploadArchiveItem.batch_id == claimed.batch_id
                    )
                    .order_by(KnowledgeDocumentUploadArchiveItem.operation_id.asc())
                )
            ).all()
        )

    if len(items) != claimed.item_count or not items:
        raise _ArchiveValidationError(
            "Persisted archive item count does not match batch item_count."
        )

    for item in items:
        if item.batch_id != claimed.batch_id:
            raise _ArchiveValidationError("Archive item batch_id mismatch.")

    try:
        serialized = serialize_archive_batch(
            archive_batch_id=claimed.batch_id,
            snapshots=[item.snapshot for item in items],
            schema_version=claimed.format_version,
        )
    except (TypeError, ValueError) as exc:
        raise _ArchiveValidationError("Invalid archive item snapshot.") from exc

    if serialized.archive_size_bytes > config.max_archive_bytes:
        raise _ArchivePayloadTooLargeError(
            "Serialized archive exceeds configured max_archive_bytes."
        )

    return serialized


async def renew_archive_lease(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: UUID,
    lease_token: UUID,
    config: UploadArchiveWriterConfig,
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
                == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                KnowledgeDocumentUploadArchiveBatch.archive_lease_token == lease_token,
                KnowledgeDocumentUploadArchiveBatch.archive_lease_expires_at
                > effective_now,
            )
            .values(
                archive_lease_expires_at=new_expiry,
                next_attempt_at=new_expiry,
                updated_at=effective_now,
            )
            .returning(KnowledgeDocumentUploadArchiveBatch.id)
        )
        renewed_id = await session.scalar(stmt)
        return renewed_id is not None


async def _run_archive_lease_heartbeat(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedArchiveBatch,
    config: UploadArchiveWriterConfig,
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
            renewed = await renew_archive_lease(
                session_factory=session_factory,
                batch_id=claimed.batch_id,
                lease_token=claimed.lease_token,
                config=config,
                now=now,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "Archive lease heartbeat failed transiently.",
                extra={"batch_id": str(claimed.batch_id)},
            )
            continue

        if not renewed:
            logger.warning(
                "Archive lease ownership lost during storage I/O.",
                extra={"batch_id": str(claimed.batch_id)},
            )
            lease_lost_event.set()
            return


async def _run_storage_with_archive_heartbeat[T](
    coro: Coroutine[Any, Any, T],
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedArchiveBatch,
    config: UploadArchiveWriterConfig,
    now: Callable[[], datetime] | None,
) -> T:
    if config.heartbeat_interval_seconds is None:
        return await coro

    stop_event = asyncio.Event()
    lease_lost_event = asyncio.Event()
    io_task = asyncio.create_task(coro)
    lease_lost_task = asyncio.create_task(lease_lost_event.wait())
    heartbeat_task = asyncio.create_task(
        _run_archive_lease_heartbeat(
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
            raise ArchiveLeaseLostError(
                "Archive lease ownership lost during storage I/O."
            )

        result = await io_task
        if lease_lost_event.is_set():
            raise ArchiveLeaseLostError(
                "Archive lease ownership lost during storage I/O."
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


async def _verify_existing_archive_object(
    *,
    storage: StorageBackend,
    archive_key: str,
    serialized: SerializedArchiveBatch,
    chunk_size: int,
) -> None:
    """Verify an existing stored object matches expected bytes and SHA-256."""
    digest = hashlib.sha256()
    total_bytes = 0
    chunks: list[bytes] = []

    async for chunk in storage.open_read(archive_key, chunk_size=chunk_size):
        digest.update(chunk)
        total_bytes += len(chunk)
        chunks.append(chunk)
        if total_bytes > serialized.archive_size_bytes:
            raise _ArchiveObjectConflictError(
                "Existing archive object is larger than expected payload."
            )

    if (
        total_bytes != serialized.archive_size_bytes
        or digest.hexdigest() != serialized.archive_sha256
        or b"".join(chunks) != serialized.archive_bytes
    ):
        raise _ArchiveObjectConflictError(
            "Existing archive object does not match expected deterministic payload."
        )


async def _write_or_verify_archive_object(
    *,
    storage: StorageBackend,
    archive_key: str,
    serialized: SerializedArchiveBatch,
    config: UploadArchiveWriterConfig,
) -> bool:
    """Write archive bytes or verify an identical existing object.

    Returns True when recovered from an existing identical object, False on a
    fresh write.
    """
    if await storage.exists(archive_key):
        await _verify_existing_archive_object(
            storage=storage,
            archive_key=archive_key,
            serialized=serialized,
            chunk_size=config.chunk_size,
        )
        return True

    try:
        stored_meta = await storage.put(
            _iter_bytes_chunks(serialized.archive_bytes, chunk_size=config.chunk_size),
            namespace=ARCHIVE_STORAGE_NAMESPACE,
            storage_key=archive_key,
            max_bytes=config.max_archive_bytes,
        )
    except ObjectAlreadyExistsError:
        await _verify_existing_archive_object(
            storage=storage,
            archive_key=archive_key,
            serialized=serialized,
            chunk_size=config.chunk_size,
        )
        return True

    if (
        stored_meta.storage_key != archive_key
        or stored_meta.size_bytes != serialized.archive_size_bytes
        or stored_meta.sha256 != serialized.archive_sha256
    ):
        raise _ArchiveObjectConflictError(
            "Stored archive metadata does not match serialized payload."
        )

    return False


async def _finalize_archive_written(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedArchiveBatch,
    serialized: SerializedArchiveBatch,
    recovered_existing: bool,
    actor_user_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> bool:
    """Conditionally transition the batch to archive_written if lease is still held."""
    db_now = _db_now_expr(now)

    stmt = (
        update(KnowledgeDocumentUploadArchiveBatch)
        .where(
            KnowledgeDocumentUploadArchiveBatch.id == claimed.batch_id,
            KnowledgeDocumentUploadArchiveBatch.status
            == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
            KnowledgeDocumentUploadArchiveBatch.archive_lease_token
            == claimed.lease_token,
        )
        .values(
            status=KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
            archive_size_bytes=serialized.archive_size_bytes,
            records_sha256=serialized.records_sha256,
            manifest_sha256=serialized.manifest_sha256,
            archive_sha256=serialized.archive_sha256,
            last_error_code=None,
            next_attempt_at=None,
            archive_lease_token=None,
            archive_lease_expires_at=None,
            updated_at=db_now,
        )
        .returning(KnowledgeDocumentUploadArchiveBatch.id)
    )

    async with session_factory() as session, session.begin():
        updated_id = await session.scalar(stmt)
        if updated_id is None:
            return False

        event = KnowledgeDocumentUploadArchiveEvent(
            batch_id=claimed.batch_id,
            operation_id=None,
            actor_user_id=actor_user_id,
            event_type=KnowledgeDocumentUploadArchiveEventType.ARCHIVE_WRITTEN.value,
            details={
                "archive_key": claimed.archive_key,
                "archive_size_bytes": serialized.archive_size_bytes,
                "records_sha256": serialized.records_sha256,
                "manifest_sha256": serialized.manifest_sha256,
                "archive_sha256": serialized.archive_sha256,
                "recovered_existing": recovered_existing,
            },
        )
        session.add(event)
        await session.flush()
        return True


@dataclass(frozen=True, slots=True)
class _RecordedFailureState:
    recorded: bool
    manual_review: bool
    next_attempt_at: datetime | None


async def _record_batch_failure(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: _ClaimedArchiveBatch,
    config: UploadArchiveWriterConfig,
    error_code: str,
    manual_review: bool,
    actor_user_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> _RecordedFailureState:
    """Conditionally release the lease and schedule retry or manual review."""
    exhausted = not manual_review and claimed.attempt_count >= config.max_attempts
    effective_manual_review = manual_review or exhausted
    target_status = (
        KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
        if effective_manual_review
        else KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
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
                attempt_count=claimed.attempt_count,
                base_backoff_seconds=config.base_backoff_seconds,
                max_backoff_seconds=config.max_backoff_seconds,
            )
            next_attempt_at = effective_now + timedelta(seconds=delay_seconds)

        stmt = (
            update(KnowledgeDocumentUploadArchiveBatch)
            .where(
                KnowledgeDocumentUploadArchiveBatch.id == claimed.batch_id,
                KnowledgeDocumentUploadArchiveBatch.status
                == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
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
            return _RecordedFailureState(
                recorded=False,
                manual_review=False,
                next_attempt_at=None,
            )

        details: dict[str, Any] = {
            "archive_key": claimed.archive_key,
            "error_code": error_code,
            "attempt_count": claimed.attempt_count,
        }
        if exhausted:
            details["max_attempts_exhausted"] = True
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
        return _RecordedFailureState(
            recorded=True,
            manual_review=effective_manual_review,
            next_attempt_at=next_attempt_at,
        )


async def write_next_upload_archive_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    config: UploadArchiveWriterConfig,
    batch_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchiveWriteResult:
    """Claim, serialize, and write one prepared archive batch safely."""
    claimed = await _claim_prepared_batch(
        session_factory=session_factory,
        config=config,
        batch_id=batch_id,
        now=now,
    )
    if claimed is None:
        return UploadArchiveWriteResult(
            outcome=UploadArchiveWriteOutcome.NO_CANDIDATE,
            batch_id=batch_id,
        )

    try:
        serialized = await _load_and_serialize_claimed_batch(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
        )
    except (_ArchiveValidationError, _ArchivePayloadTooLargeError) as exc:
        error_code = _sanitize_error_code(exc)
        failure_state = await _record_batch_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error_code=error_code,
            manual_review=True,
            actor_user_id=actor_user_id,
            now=now,
        )
        return UploadArchiveWriteResult(
            outcome=(
                UploadArchiveWriteOutcome.MANUAL_REVIEW
                if failure_state.recorded
                else UploadArchiveWriteOutcome.LEASE_LOST
            ),
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            status=(
                KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
                if failure_state.recorded
                else None
            ),
            attempt_count=claimed.attempt_count,
            error_code=error_code if failure_state.recorded else None,
        )

    try:
        recovered_existing = await _run_storage_with_archive_heartbeat(
            _write_or_verify_archive_object(
                storage=storage,
                archive_key=claimed.archive_key,
                serialized=serialized,
                config=config,
            ),
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
        )
    except ArchiveLeaseLostError:
        return UploadArchiveWriteResult(
            outcome=UploadArchiveWriteOutcome.LEASE_LOST,
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            attempt_count=claimed.attempt_count,
        )
    except _ArchiveObjectConflictError as exc:
        error_code = _sanitize_error_code(exc)
        failure_state = await _record_batch_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error_code=error_code,
            manual_review=True,
            actor_user_id=actor_user_id,
            now=now,
        )
        return UploadArchiveWriteResult(
            outcome=(
                UploadArchiveWriteOutcome.MANUAL_REVIEW
                if failure_state.recorded
                else UploadArchiveWriteOutcome.LEASE_LOST
            ),
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            status=(
                KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
                if failure_state.recorded
                else None
            ),
            attempt_count=claimed.attempt_count,
            error_code=error_code if failure_state.recorded else None,
        )
    except asyncio.CancelledError:
        error_code = _sanitize_error_code(asyncio.CancelledError())
        with suppress(Exception):
            await asyncio.shield(
                _record_batch_failure(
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
    except (StorageLimitExceededError, InvalidStorageKeyError) as exc:
        error_code = _sanitize_error_code(exc)
        failure_state = await _record_batch_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error_code=error_code,
            manual_review=True,
            actor_user_id=actor_user_id,
            now=now,
        )
        return UploadArchiveWriteResult(
            outcome=(
                UploadArchiveWriteOutcome.MANUAL_REVIEW
                if failure_state.recorded
                else UploadArchiveWriteOutcome.LEASE_LOST
            ),
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            status=(
                KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
                if failure_state.recorded
                else None
            ),
            attempt_count=claimed.attempt_count,
            error_code=error_code if failure_state.recorded else None,
        )
    except (StorageError, ObjectNotFoundError, OSError) as exc:
        error_code = _sanitize_error_code(exc)
        logger.warning(
            "Archive storage write failed.",
            extra={
                "batch_id": str(claimed.batch_id),
                "error_code": error_code,
            },
        )
        failure_state = await _record_batch_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error_code=error_code,
            manual_review=False,
            actor_user_id=actor_user_id,
            now=now,
        )
        if not failure_state.recorded:
            return UploadArchiveWriteResult(
                outcome=UploadArchiveWriteOutcome.LEASE_LOST,
                batch_id=claimed.batch_id,
                archive_key=claimed.archive_key,
                attempt_count=claimed.attempt_count,
            )
        return UploadArchiveWriteResult(
            outcome=(
                UploadArchiveWriteOutcome.MANUAL_REVIEW
                if failure_state.manual_review
                else UploadArchiveWriteOutcome.RETRYABLE_FAILURE
            ),
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            status=(
                KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
                if failure_state.manual_review
                else KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
            ),
            attempt_count=claimed.attempt_count,
            error_code=error_code,
            next_attempt_at=failure_state.next_attempt_at,
        )

    finalized = await _finalize_archive_written(
        session_factory=session_factory,
        claimed=claimed,
        serialized=serialized,
        recovered_existing=recovered_existing,
        actor_user_id=actor_user_id,
        now=now,
    )
    if not finalized:
        return UploadArchiveWriteResult(
            outcome=UploadArchiveWriteOutcome.LEASE_LOST,
            batch_id=claimed.batch_id,
            archive_key=claimed.archive_key,
            attempt_count=claimed.attempt_count,
        )

    return UploadArchiveWriteResult(
        outcome=(
            UploadArchiveWriteOutcome.RECOVERED_EXISTING
            if recovered_existing
            else UploadArchiveWriteOutcome.WRITTEN
        ),
        batch_id=claimed.batch_id,
        archive_key=claimed.archive_key,
        status=KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value,
        attempt_count=claimed.attempt_count,
        archive_size_bytes=serialized.archive_size_bytes,
        records_sha256=serialized.records_sha256,
        manifest_sha256=serialized.manifest_sha256,
        archive_sha256=serialized.archive_sha256,
    )


__all__ = [
    "ARCHIVE_OBJECT_CONFLICT_ERROR_CODE",
    "ARCHIVE_PAYLOAD_TOO_LARGE_ERROR_CODE",
    "ARCHIVE_VALIDATION_ERROR_CODE",
    "DEFAULT_ARCHIVE_CHUNK_SIZE",
    "ArchiveLeaseLostError",
    "UploadArchiveWriteOutcome",
    "UploadArchiveWriteResult",
    "UploadArchiveWriterConfig",
    "compute_archive_retry_delay_seconds",
    "renew_archive_lease",
    "write_next_upload_archive_batch",
]
