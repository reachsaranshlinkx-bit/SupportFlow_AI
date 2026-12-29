"""PostgreSQL integration tests for the independent archive verifier."""

from __future__ import annotations

import asyncio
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
)
from app.models.workspace import Workspace
from app.services import knowledge_document_upload_archive_verifier as verifier_service
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    create_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerificationOutcome,
    UploadArchiveVerifierConfig,
    renew_archive_verification_lease,
    verify_next_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriteOutcome,
    UploadArchiveWriterConfig,
    write_next_upload_archive_batch,
)
from app.services.storage.base import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import StorageOperationError
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


async def _seed_written_batch(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    storage: StorageBackend,
    suffix: str,
) -> tuple[UUID, UUID, UUID]:
    async with session_factory() as session:
        workspace = Workspace(
            name=f"Archive Verifier WS {suffix}",
            slug=f"archive-verifier-ws-{suffix}",
        )
        session.add(workspace)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=workspace.id,
            name=f"Archive Verifier KB {suffix}",
            slug=f"archive-verifier-kb-{suffix}",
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
            original_filename="verifier-test.pdf",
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
        reason=f"verifier-test-{suffix}",
        now=lambda: FIXED_NOW,
    )
    assert batch_result is not None

    write_result = await write_next_upload_archive_batch(
        session_factory=session_factory,
        storage=storage,
        config=UploadArchiveWriterConfig(heartbeat_interval_seconds=None),
        batch_id=batch_result.batch_id,
        now=lambda: FIXED_NOW,
    )
    assert write_result.outcome == UploadArchiveWriteOutcome.WRITTEN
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


class _FailingReadStorage(StorageBackend):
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
        raise NotImplementedError

    async def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        if False:
            yield b""
        raise self._exc

    async def delete(self, storage_key: str) -> None:
        raise NotImplementedError

    async def exists(self, storage_key: str) -> bool:
        return True


class _SlowReadLocalStorage(LocalStorage):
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

    async def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        self._started_event.set()
        await self._release_event.wait()
        async for chunk in super().open_read(storage_key, chunk_size=chunk_size):
            yield chunk


@pytest.mark.asyncio
async def test_successful_verification_persists_verified_at_event_and_leaves_source_untouched(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    storage = LocalStorage(tmp_path)
    workspace_id, op_id, batch_id = await _seed_written_batch(
        session_factory, storage=storage, suffix=suffix
    )

    try:
        # Even if writer attempt_count reached max_attempts, verifier uses its own counter.
        async with session_factory() as session, session.begin():
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            batch.attempt_count = 5

        verify_at = FIXED_NOW + timedelta(minutes=1)
        result = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=UploadArchiveVerifierConfig(
                heartbeat_interval_seconds=None,
                max_attempts=5,
            ),
            batch_id=batch_id,
            now=lambda: verify_at,
        )

        assert result.outcome == UploadArchiveVerificationOutcome.VERIFIED
        assert result.batch_id == batch_id
        assert result.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
        assert result.verification_attempt_count == 1
        assert result.verified_at == verify_at

        async with session_factory() as session:
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
            )
            assert batch.verified_at == verify_at
            assert batch.attempt_count == 5
            assert batch.verification_attempt_count == 1
            assert batch.next_attempt_at is None
            assert batch.archive_lease_token is None
            assert batch.archive_lease_expires_at is None

            verified_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id,
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value,
                        )
                    )
                ).all()
            )
            assert len(verified_events) == 1
            assert verified_events[0].details is not None
            assert verified_events[0].details["archive_sha256"] == result.archive_sha256

            source_op = await session.get(KnowledgeDocumentUploadOperation, op_id)
            assert source_op is not None
            assert (
                source_op.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value
            )
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_missing_or_tampered_archive_transitions_to_manual_review(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    config = UploadArchiveVerifierConfig(heartbeat_interval_seconds=None)

    ws_missing, _, batch_missing = await _seed_written_batch(
        session_factory, storage=storage, suffix=uuid4().hex[:12]
    )
    ws_tampered, _, batch_tampered = await _seed_written_batch(
        session_factory, storage=storage, suffix=uuid4().hex[:12]
    )

    try:
        # Delete the physical object to simulate missing archive object.
        await storage.delete(f"knowledge-upload-archives/{batch_missing.hex}")
        missing_res = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_missing,
            now=lambda: FIXED_NOW,
        )
        assert missing_res.outcome == UploadArchiveVerificationOutcome.MANUAL_REVIEW
        assert missing_res.error_code == "ObjectNotFoundError"

        # Tamper stored bytes to simulate checksum/size mismatch.
        tampered_key = f"knowledge-upload-archives/{batch_tampered.hex}"
        await storage.delete(tampered_key)

        async def _tampered_stream():
            yield b"tampered-bytes\n"

        await storage.put(
            _tampered_stream(),
            namespace="knowledge-upload-archives",
            storage_key=tampered_key,
        )
        tampered_res = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_tampered,
            now=lambda: FIXED_NOW,
        )
        assert tampered_res.outcome == UploadArchiveVerificationOutcome.MANUAL_REVIEW
        assert tampered_res.error_code == "ArchiveSizeMismatch"
    finally:
        await _cleanup_workspace(session_factory, workspace_id=ws_missing)
        await _cleanup_workspace(session_factory, workspace_id=ws_tampered)


@pytest.mark.asyncio
async def test_transient_read_failures_schedule_backoff_and_exhaust_to_manual_review(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    workspace_id, _, batch_id = await _seed_written_batch(
        session_factory, storage=storage, suffix=uuid4().hex[:12]
    )
    failing_storage = _FailingReadStorage(
        StorageOperationError("SECRET_PATH=/var/private/archive")
    )
    config = UploadArchiveVerifierConfig(
        heartbeat_interval_seconds=None,
        max_attempts=2,
        base_backoff_seconds=45,
        max_backoff_seconds=120,
    )

    try:
        attempt_one = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=failing_storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW,
        )
        assert attempt_one.outcome == UploadArchiveVerificationOutcome.RETRYABLE_FAILURE
        assert attempt_one.verification_attempt_count == 1
        assert attempt_one.error_code == "StorageOperationError"
        assert attempt_one.next_attempt_at == FIXED_NOW + timedelta(seconds=45)

        too_early = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(seconds=20),
        )
        assert too_early.outcome == UploadArchiveVerificationOutcome.NO_CANDIDATE

        attempt_two = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=failing_storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(seconds=45),
        )
        assert attempt_two.outcome == UploadArchiveVerificationOutcome.MANUAL_REVIEW
        assert attempt_two.verification_attempt_count == 2
        assert attempt_two.next_attempt_at is None
    finally:
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_concurrent_verifiers_lease_expiry_heartbeat_and_stale_finalization(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    local_storage = LocalStorage(tmp_path)
    ws_a, _, batch_a = await _seed_written_batch(
        session_factory, storage=local_storage, suffix=uuid4().hex[:12]
    )
    ws_b, _, batch_b = await _seed_written_batch(
        session_factory, storage=local_storage, suffix=uuid4().hex[:12]
    )

    started = asyncio.Event()
    release = asyncio.Event()
    slow_storage = _SlowReadLocalStorage(
        tmp_path, started_event=started, release_event=release
    )
    config = UploadArchiveVerifierConfig(
        lease_seconds=60, heartbeat_interval_seconds=None
    )

    try:
        # Worker 1 claims batch_a and holds lease while reading.
        worker_one = asyncio.create_task(
            verify_next_upload_archive_batch(
                session_factory=session_factory,
                storage=slow_storage,
                config=config,
                batch_id=batch_a,
                now=lambda: FIXED_NOW,
            )
        )
        await started.wait()

        # Worker 2 cannot steal batch_a while lease is active.
        steal_attempt = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=local_storage,
            config=config,
            batch_id=batch_a,
            now=lambda: FIXED_NOW + timedelta(seconds=10),
        )
        assert steal_attempt.outcome == UploadArchiveVerificationOutcome.NO_CANDIDATE

        # Heartbeat renews only owned active lease.
        async with session_factory() as session:
            batch_row = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_a)
            assert batch_row is not None
            owned_token = batch_row.archive_lease_token
            assert owned_token is not None

        assert (
            await renew_archive_verification_lease(
                session_factory=session_factory,
                batch_id=batch_a,
                lease_token=owned_token,
                config=config,
                now=lambda: FIXED_NOW + timedelta(seconds=10),
            )
            is True
        )
        assert (
            await renew_archive_verification_lease(
                session_factory=session_factory,
                batch_id=batch_a,
                lease_token=uuid4(),
                config=config,
                now=lambda: FIXED_NOW + timedelta(seconds=10),
            )
            is False
        )

        # Simulate stale lease replacement before finalization.
        async with session_factory() as session, session.begin():
            batch_row = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_a)
            assert batch_row is not None
            batch_row.archive_lease_token = uuid4()
            batch_row.archive_lease_expires_at = FIXED_NOW + timedelta(seconds=30)

        release.set()
        stale_result = await worker_one
        assert stale_result.outcome == UploadArchiveVerificationOutcome.LEASE_LOST

        # Once expired, batch_a and batch_b can be verified concurrently.
        res_a, res_b = await asyncio.gather(
            verify_next_upload_archive_batch(
                session_factory=session_factory,
                storage=local_storage,
                config=config,
                batch_id=batch_a,
                now=lambda: FIXED_NOW + timedelta(minutes=5),
            ),
            verify_next_upload_archive_batch(
                session_factory=session_factory,
                storage=local_storage,
                config=config,
                batch_id=batch_b,
                now=lambda: FIXED_NOW + timedelta(minutes=5),
            ),
        )
        assert res_a.outcome == UploadArchiveVerificationOutcome.VERIFIED
        assert res_b.outcome == UploadArchiveVerificationOutcome.VERIFIED
    finally:
        release.set()
        await _cleanup_workspace(session_factory, workspace_id=ws_a)
        await _cleanup_workspace(session_factory, workspace_id=ws_b)


@pytest.mark.asyncio
async def test_cancellation_and_db_rollback_preserve_verifiability(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    local_storage = LocalStorage(tmp_path)
    workspace_id, _, batch_id = await _seed_written_batch(
        session_factory, storage=local_storage, suffix=uuid4().hex[:12]
    )

    started = asyncio.Event()
    release = asyncio.Event()
    slow_storage = _SlowReadLocalStorage(
        tmp_path, started_event=started, release_event=release
    )
    config = UploadArchiveVerifierConfig(
        heartbeat_interval_seconds=None,
        max_attempts=5,
        base_backoff_seconds=30,
        max_backoff_seconds=300,
    )
    original_finalize = verifier_service._finalize_archive_verified

    async def failing_finalize(**kwargs):
        raise RuntimeError("Simulated DB finalization outage")

    try:
        # 1. Cancellation releases lease and schedules retry.
        task = asyncio.create_task(
            verify_next_upload_archive_batch(
                session_factory=session_factory,
                storage=slow_storage,
                config=config,
                batch_id=batch_id,
                now=lambda: FIXED_NOW,
            )
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        async with session_factory() as session:
            batch = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_id)
            assert batch is not None
            assert (
                batch.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
            )
            assert batch.archive_lease_token is None
            assert batch.next_attempt_at == FIXED_NOW + timedelta(seconds=30)

        # 2. DB finalization failure leaves batch ARCHIVE_WRITTEN, recoverable after lease expiry.
        monkeypatch.setattr(
            verifier_service, "_finalize_archive_verified", failing_finalize
        )
        with pytest.raises(RuntimeError, match="Simulated DB finalization outage"):
            await verify_next_upload_archive_batch(
                session_factory=session_factory,
                storage=local_storage,
                config=config,
                batch_id=batch_id,
                now=lambda: FIXED_NOW + timedelta(seconds=30),
            )

        monkeypatch.setattr(
            verifier_service, "_finalize_archive_verified", original_finalize
        )
        recovered = await verify_next_upload_archive_batch(
            session_factory=session_factory,
            storage=local_storage,
            config=config,
            batch_id=batch_id,
            now=lambda: FIXED_NOW + timedelta(minutes=5),
        )
        assert recovered.outcome == UploadArchiveVerificationOutcome.VERIFIED
    finally:
        release.set()
        await _cleanup_workspace(session_factory, workspace_id=workspace_id)
