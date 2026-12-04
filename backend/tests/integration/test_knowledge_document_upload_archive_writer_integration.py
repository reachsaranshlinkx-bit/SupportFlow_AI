"""PostgreSQL integration tests for the knowledge upload archive file writer."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterable, AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.knowledge import KnowledgeBase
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
from app.models.workspace import Workspace
from app.services import knowledge_document_upload_archive_writer as writer_service
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    create_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_format import (
    serialize_archive_batch,
)
from app.services.knowledge_document_upload_archive_writer import (
    ARCHIVE_OBJECT_CONFLICT_ERROR_CODE,
    UploadArchiveWriteOutcome,
    UploadArchiveWriterConfig,
    renew_archive_lease,
    write_next_upload_archive_batch,
)
from app.services.storage.base import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import StorageOperationError
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


async def _seed_prepared_batch(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
) -> tuple[UUID, UUID, UUID]:
    async with session_factory() as session:
        workspace = Workspace(
            name=f"Archive Writer WS {suffix}",
            slug=f"archive-writer-ws-{suffix}",
        )
        session.add(workspace)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=workspace.id,
            name=f"Archive Writer KB {suffix}",
            slug=f"archive-writer-kb-{suffix}",
        )
        session.add(kb)
        await session.flush()

        op_id = uuid4()
        resolved_at = FIXED_NOW - timedelta(days=90)
        operation = KnowledgeDocumentUploadOperation(
            id=op_id,
            workspace_id=workspace.id,
            knowledge_base_id=kb.id,
            document_id=None,
            version_id=None,
            storage_key=f"knowledge-documents/{op_id.hex}",
            original_filename="writer-test.pdf",
            mime_type="application/pdf",
            size_bytes=1024,
            source_file_sha256=None,
            status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
            attempt_count=1,
            completed_at=None,
            cleaned_at=resolved_at,
            created_at=resolved_at,
            updated_at=resolved_at,
        )
        session.add(operation)
        await session.commit()
        workspace_id = workspace.id

    batch_result = await create_upload_archive_batch(
        session_factory=session_factory,
        config=UploadArchiveSelectionConfig(
            enabled=True,
            retention_days=30,
            batch_size=10,
        ),
        reason=f"writer-test-{suffix}",
        now=lambda: FIXED_NOW,
    )
    assert batch_result is not None
    return workspace_id, op_id, batch_result.batch_id


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
        await session.commit()


class _FailingPutStorage(StorageBackend):
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        async for _ in chunks:
            pass
        raise self._exc

    async def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        if False:
            yield b""

    async def delete(self, storage_key: str) -> None:
        return None

    async def exists(self, storage_key: str) -> bool:
        return False


class _SlowLocalStorage(LocalStorage):
    def __init__(
        self,
        root: Path,
        *,
        started_event: asyncio.Event,
        release_event: asyncio.Event,
    ) -> None:
        super().__init__(root)
        self._started_event = started_event
        self._release_event = release_event

    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        self._started_event.set()
        await self._release_event.wait()
        return await super().put(
            chunks,
            namespace=namespace,
            storage_key=storage_key,
            max_bytes=max_bytes,
        )


@pytest.mark.asyncio
async def test_successful_archive_write_persists_checksums_event_and_leaves_source_untouched(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, op_id, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )
    storage = LocalStorage(tmp_path)

    try:
        result = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=UploadArchiveWriterConfig(heartbeat_interval_seconds=None),
            batch_id=batch_id,
            now=lambda: FIXED_NOW,
        )

        assert result.outcome == UploadArchiveWriteOutcome.WRITTEN
        assert result.batch_id == batch_id
        assert result.archive_key == f"knowledge-upload-archives/{batch_id.hex}"
        assert (
            result.status
            == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
        )
        assert result.attempt_count == 1
        assert result.archive_size_bytes is not None and result.archive_size_bytes > 0

        stored_bytes = b"".join(
            [chunk async for chunk in storage.open_read(result.archive_key)]
        )
        assert len(stored_bytes) == result.archive_size_bytes
        assert hashlib.sha256(stored_bytes).hexdigest() == result.archive_sha256

        async with session_factory() as session:
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            assert (
                batch.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
            )
            assert batch.verified_at is None
            assert batch.archive_lease_token is None
            assert batch.archive_lease_expires_at is None
            assert batch.archive_size_bytes == result.archive_size_bytes
            assert batch.records_sha256 == result.records_sha256
            assert batch.manifest_sha256 == result.manifest_sha256
            assert batch.archive_sha256 == result.archive_sha256

            written_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id,
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.ARCHIVE_WRITTEN.value,
                        )
                    )
                ).all()
            )
            assert len(written_events) == 1
            assert written_events[0].details is not None
            assert written_events[0].details["recovered_existing"] is False

            source_op = await session.get(KnowledgeDocumentUploadOperation, op_id)
            assert source_op is not None
            assert (
                source_op.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value
            )
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_concurrent_workers_cannot_claim_same_batch_and_active_lease_blocks_stealing(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, _, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )

    started = asyncio.Event()
    release = asyncio.Event()
    slow_storage = _SlowLocalStorage(
        tmp_path,
        started_event=started,
        release_event=release,
    )
    fast_storage = LocalStorage(tmp_path)
    config = UploadArchiveWriterConfig(heartbeat_interval_seconds=None)

    try:
        worker_one = asyncio.create_task(
            write_next_upload_archive_batch(
                session_factory=session_factory,
                storage=slow_storage,
                config=config,
                batch_id=batch_id,
                now=lambda: FIXED_NOW,
            )
        )
        await started.wait()

        # Worker two cannot steal the active lease.
        worker_two_result = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=fast_storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(seconds=10),
        )
        assert worker_two_result.outcome == UploadArchiveWriteOutcome.NO_CANDIDATE

        release.set()
        worker_one_result = await worker_one
        assert worker_one_result.outcome == UploadArchiveWriteOutcome.WRITTEN
    finally:
        release.set()
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_expired_lease_can_be_reclaimed_and_heartbeat_renews_only_owned_lease(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, _, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )
    storage = LocalStorage(tmp_path)
    config = UploadArchiveWriterConfig(
        lease_seconds=60, heartbeat_interval_seconds=None
    )

    try:
        stale_token = uuid4()
        async with session_factory() as session, session.begin():
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            batch.archive_lease_token = stale_token
            batch.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=5)

        # Wrong token or expired lease cannot be renewed.
        assert (
            await renew_archive_lease(
                session_factory=session_factory,
                batch_id=batch_id,
                lease_token=stale_token,
                config=config,
                now=lambda: FIXED_NOW,
            )
            is False
        )
        assert (
            await renew_archive_lease(
                session_factory=session_factory,
                batch_id=batch_id,
                lease_token=uuid4(),
                config=config,
                now=lambda: FIXED_NOW,
            )
            is False
        )

        # Active owned lease renews cleanly.
        active_token = uuid4()
        async with session_factory() as session, session.begin():
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            batch.archive_lease_token = active_token
            batch.archive_lease_expires_at = FIXED_NOW + timedelta(seconds=30)

        assert (
            await renew_archive_lease(
                session_factory=session_factory,
                batch_id=batch_id,
                lease_token=active_token,
                config=config,
                now=lambda: FIXED_NOW,
            )
            is True
        )

        # Once expired, write_next_upload_archive_batch reclaims it safely.
        result = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(minutes=5),
        )
        assert result.outcome == UploadArchiveWriteOutcome.WRITTEN
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_lease_loss_prevents_finalization_and_idempotent_retry_recovers_written_object(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, _, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )
    storage = LocalStorage(tmp_path)
    config = UploadArchiveWriterConfig(heartbeat_interval_seconds=None)

    original_finalize = writer_service._finalize_archive_written

    async def simulate_lease_loss_before_finalize(**kwargs):
        claimed = kwargs["claimed"]
        async with session_factory() as session, session.begin():
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch, claimed.batch_id
            )
            assert batch is not None
            batch.archive_lease_token = uuid4()
        return await original_finalize(**kwargs)

    try:
        monkeypatch.setattr(
            writer_service,
            "_finalize_archive_written",
            simulate_lease_loss_before_finalize,
        )
        lost_result = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW,
        )
        assert lost_result.outcome == UploadArchiveWriteOutcome.LEASE_LOST
        assert await storage.exists(f"knowledge-upload-archives/{batch_id.hex}")

        # Batch must still be PREPARED with no archive_written event.
        async with session_factory() as session:
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
            )

        # Restore finalization and expire lease: retry recovers existing identical object.
        monkeypatch.setattr(
            writer_service,
            "_finalize_archive_written",
            original_finalize,
        )
        recovered = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(minutes=10),
        )
        assert recovered.outcome == UploadArchiveWriteOutcome.RECOVERED_EXISTING
        assert (
            recovered.status
            == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
        )
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_existing_conflicting_object_triggers_manual_review_without_overwriting(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, _, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )
    storage = LocalStorage(tmp_path)
    archive_key = f"knowledge-upload-archives/{batch_id.hex}"

    async def _conflict_stream():
        yield b"conflicting-archive-payload"

    try:
        await storage.put(
            _conflict_stream(),
            namespace="knowledge-upload-archives",
            storage_key=archive_key,
        )

        result = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=UploadArchiveWriterConfig(heartbeat_interval_seconds=None),
            batch_id=batch_id,
            now=lambda: FIXED_NOW,
        )

        assert result.outcome == UploadArchiveWriteOutcome.MANUAL_REVIEW
        assert (
            result.status
            == KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
        )
        assert result.error_code == ARCHIVE_OBJECT_CONFLICT_ERROR_CODE

        # Existing object was not overwritten or deleted.
        stored = b"".join([c async for c in storage.open_read(archive_key)])
        assert stored == b"conflicting-archive-payload"

        async with session_factory() as session:
            events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id,
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
                        )
                    )
                ).all()
            )
            assert len(events) == 1
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_storage_failure_leaves_batch_retryable_with_sanitized_error_code(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, _, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )
    failing_storage = _FailingPutStorage(
        StorageOperationError("SENSITIVE_SECRET_TOKEN=abc123")
    )
    local_storage = LocalStorage(tmp_path)
    config = UploadArchiveWriterConfig(heartbeat_interval_seconds=None)

    try:
        failed = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=failing_storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW,
        )

        assert failed.outcome == UploadArchiveWriteOutcome.RETRYABLE_FAILURE
        assert failed.status == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
        assert failed.error_code == "StorageOperationError"
        assert failed.attempt_count == 1

        async with session_factory() as session:
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
            )
            assert batch.last_error_code == "StorageOperationError"
            assert batch.archive_lease_token is None
            assert batch.archive_lease_expires_at is None

            failed_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id,
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.BATCH_FAILED.value,
                        )
                    )
                ).all()
            )
            assert len(failed_events) == 1

        # Subsequent retry with healthy storage succeeds.
        retried = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=local_storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(seconds=5),
        )
        assert retried.outcome == UploadArchiveWriteOutcome.WRITTEN
        assert retried.attempt_count == 2
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_finalization_rollback_allows_recovery_from_written_object(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, _, batch_id = await _seed_prepared_batch(
        session_factory, suffix=suffix
    )
    storage = LocalStorage(tmp_path)
    config = UploadArchiveWriterConfig(heartbeat_interval_seconds=None)

    original_finalize = writer_service._finalize_archive_written

    async def failing_finalize(**kwargs):
        raise RuntimeError("Simulated DB finalization outage")

    try:
        monkeypatch.setattr(
            writer_service, "_finalize_archive_written", failing_finalize
        )
        with pytest.raises(RuntimeError, match="Simulated DB finalization outage"):
            await write_next_upload_archive_batch(
                session_factory=session_factory,
                storage=storage,
                config=config,
                batch_id=batch_id,
                now=lambda: FIXED_NOW,
            )

        assert await storage.exists(f"knowledge-upload-archives/{batch_id.hex}")

        monkeypatch.setattr(
            writer_service, "_finalize_archive_written", original_finalize
        )
        recovered = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(minutes=5),
        )
        assert recovered.outcome == UploadArchiveWriteOutcome.RECOVERED_EXISTING
        assert (
            recovered.status
            == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
        )

        # Verify stored bytes match serialize_archive_batch output.
        async with session_factory() as session:
            items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem).where(
                            KnowledgeDocumentUploadArchiveItem.batch_id == batch_id
                        )
                    )
                ).all()
            )
        expected = serialize_archive_batch(
            archive_batch_id=batch_id,
            snapshots=[item.snapshot for item in items],
        )
        assert recovered.archive_sha256 == expected.archive_sha256
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)
