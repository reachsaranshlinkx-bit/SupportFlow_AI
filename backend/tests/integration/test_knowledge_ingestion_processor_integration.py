"""PostgreSQL integration tests for the real knowledge ingestion processor."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)
from app.models.workspace import Workspace
from app.services.embeddings import PermanentEmbeddingError, TransientEmbeddingError
from app.services.knowledge_ingestion_processor import (
    build_knowledge_ingestion_handler,
)
from app.services.knowledge_ingestion_worker import (
    KnowledgeIngestionJobOutcome,
    KnowledgeIngestionWorkerConfig,
    process_next_knowledge_ingestion_job,
)
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration


class _FakeEmbeddingProvider:
    def __init__(
        self,
        *,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
        side_effect: Exception | None = None,
    ) -> None:
        self._model = model
        self._dimensions = dimensions
        self._side_effect = side_effect

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed_texts(self, texts) -> list[list[float]]:
        if self._side_effect is not None:
            raise self._side_effect
        return [[0.01 * (i + 1)] * self._dimensions for i in range(len(texts))]

    async def aclose(self) -> None:
        return None


async def _seed_uploaded_version(
    session_factory: async_sessionmaker[AsyncSession],
    storage: LocalStorage,
    *,
    content: bytes,
    mime_type: str = "text/plain",
    filename: str = "policy.txt",
) -> tuple[UUID, UUID, UUID, UUID]:
    suffix = uuid4().hex[:12]
    storage_key = f"knowledge-documents/{uuid4().hex}"

    async def _chunks():
        yield content

    stored = await storage.put(
        _chunks(),
        namespace="knowledge-documents",
        storage_key=storage_key,
    )

    async with session_factory() as session, session.begin():
        ws = Workspace(name=f"Proc WS {suffix}", slug=f"proc-ws-{suffix}")
        session.add(ws)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=ws.id,
            name=f"Proc KB {suffix}",
            slug=f"proc-kb-{suffix}",
        )
        session.add(kb)
        await session.flush()

        doc = KnowledgeDocument(
            workspace_id=ws.id,
            knowledge_base_id=kb.id,
            display_id=f"DOC-{uuid4().hex[:8].upper()}",
            title="Processor Integration Doc",
            slug=f"proc-doc-{suffix}",
            category="General",
        )
        session.add(doc)
        await session.flush()

        ver = KnowledgeDocumentVersion(
            workspace_id=ws.id,
            document_id=doc.id,
            version_number=1,
            version_label="v1.0",
            source_type=KnowledgeSourceType.UPLOAD.value,
            storage_key=stored.storage_key,
            original_filename=filename,
            mime_type=mime_type,
            size_bytes=stored.size_bytes,
            source_file_sha256=stored.sha256,
            processing_status=KnowledgeProcessingStatus.PENDING.value,
        )
        session.add(ver)
        await session.flush()

        job = KnowledgeIngestionJob(
            workspace_id=ws.id,
            document_id=doc.id,
            version_id=ver.id,
            status=KnowledgeIngestionJobStatus.PENDING.value,
        )
        session.add(job)
        await session.flush()

        return ws.id, doc.id, ver.id, job.id


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest.mark.asyncio
async def test_end_to_end_ingestion_persists_text_chunks_embeddings_and_completes(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify full ingestion persists extracted_text, sha256, chunks, vectors, and COMPLETED."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    raw_text = b"SupportFlow policy: refunds are processed within 5 business days.\r\n\r\nContact support for help."
    ws_id, _doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=raw_text
    )

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=30,
            max_attempts=5,
        )
        handler = build_knowledge_ingestion_handler(
            session_factory=session_factory,
            storage=storage,
            embedding_provider=_FakeEmbeddingProvider(),
        )

        result = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=handler,
        )
        assert result.outcome == KnowledgeIngestionJobOutcome.COMPLETED
        assert result.job_id == job_id

        async with session_factory() as verify_session:
            ver = await verify_session.get(KnowledgeDocumentVersion, ver_id)
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk)
                        .where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                        .order_by(DocumentChunk.chunk_index.asc())
                    )
                ).all()
            )
            assert ver is not None and job is not None
            assert ver.processing_status == KnowledgeProcessingStatus.INDEXED.value
            assert ver.extracted_text is not None
            assert (
                ver.extracted_text_sha256
                == hashlib.sha256(ver.extracted_text.encode("utf-8")).hexdigest()
            )
            assert ver.chunk_count == len(chunks) >= 1
            assert ver.token_count == sum(c.token_count for c in chunks)
            assert job.status == KnowledgeIngestionJobStatus.COMPLETED.value
            assert job.completed_at is not None
            assert job.lease_token is None
            for idx, chunk in enumerate(chunks):
                assert chunk.chunk_index == idx
                assert chunk.embedding is not None
                assert len(chunk.embedding) == 1536
                assert chunk.embedding_model == "text-embedding-3-small"
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_reprocessing_replaces_chunks_atomically_and_preserves_on_failure(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify reprocessing replaces chunks without duplicates and preserves valid chunks on failure."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, _doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Original policy content."
    )

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120, heartbeat_interval_seconds=30, max_attempts=5
        )
        # First run succeeds
        res1 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(),
            ),
        )
        assert res1.outcome == KnowledgeIngestionJobOutcome.COMPLETED

        # Re-queue same job for reprocessing, but fail embedding transiently:
        # existing chunks must remain untouched!
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, job_id)
            assert job is not None
            job.status = KnowledgeIngestionJobStatus.PENDING.value
            job.completed_at = None

        res2 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(
                    side_effect=TransientEmbeddingError("rate limit", error_code="429")
                ),
            ),
        )
        assert res2.outcome != KnowledgeIngestionJobOutcome.COMPLETED

        async with session_factory() as verify_session:
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            assert len(chunks) == 1

        # Re-queue and succeed: old chunks replaced atomically, still 1 chunk (no duplicates)
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, job_id)
            assert job is not None
            job.status = KnowledgeIngestionJobStatus.PENDING.value
            job.next_attempt_at = None

        res3 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(),
            ),
        )
        assert res3.outcome == KnowledgeIngestionJobOutcome.COMPLETED

        async with session_factory() as verify_session:
            chunks_after = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            assert len(chunks_after) == 1
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_stale_lease_prevents_persistence_and_preserves_newer_worker_state(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify a stale worker cannot persist chunks or overwrite a newer worker's job."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, _doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Fenced persistence test content."
    )

    try:
        new_token = uuid4()

        class _HijackingProvider(_FakeEmbeddingProvider):
            async def embed_texts(self, texts) -> list[list[float]]:
                # Simulate lease expiration & replacement by a newer worker mid-embedding.
                async with session_factory() as s, s.begin():
                    job = await s.get(KnowledgeIngestionJob, job_id)
                    assert job is not None
                    job.lease_token = new_token
                    job.lease_expires_at = datetime.now(UTC) + timedelta(minutes=5)
                    ver = await s.get(KnowledgeDocumentVersion, ver_id)
                    assert ver is not None
                    ver.processing_status = KnowledgeProcessingStatus.EXTRACTING.value
                return await super().embed_texts(texts)

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=None,
            max_attempts=5,
        )
        res = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_HijackingProvider(),
            ),
        )
        assert res.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST

        async with session_factory() as verify_session:
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            ver = await verify_session.get(KnowledgeDocumentVersion, ver_id)
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            assert chunks == []
            assert ver is not None
            assert ver.processing_status == KnowledgeProcessingStatus.EXTRACTING.value
            assert job is not None
            assert job.status == KnowledgeIngestionJobStatus.PROCESSING.value
            assert job.lease_token == new_token
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_permanent_error_dead_letters_job_in_postgres(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify permanent embedding/extraction errors dead-letter immediately."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, _doc_id, _ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Permanent failure test."
    )

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120, heartbeat_interval_seconds=30, max_attempts=5
        )
        res = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(
                    side_effect=PermanentEmbeddingError(
                        "bad auth", error_code="OpenAIAuthenticationError"
                    )
                ),
            ),
        )
        assert res.outcome == KnowledgeIngestionJobOutcome.DEAD_LETTERED

        async with session_factory() as verify_session:
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            assert job is not None
            assert job.status == KnowledgeIngestionJobStatus.DEAD_LETTER.value
            assert job.last_error_code == "OpenAIAuthenticationError"
            assert job.dead_lettered_at is not None
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_database_rollback_on_chunk_flush_failure_preserves_existing_chunks(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify genuine PostgreSQL rollback during chunk insert preserves prior chunks and version."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, _doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Initial valid policy."
    )

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120, heartbeat_interval_seconds=30, max_attempts=5
        )
        res1 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(),
            ),
        )
        assert res1.outcome == KnowledgeIngestionJobOutcome.COMPLETED

        # Snapshot existing chunk and version state before reprocessing.
        async with session_factory() as snap_session:
            orig_chunks = list(
                (
                    await snap_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            orig_ver = await snap_session.get(KnowledgeDocumentVersion, ver_id)
            assert len(orig_chunks) == 1
            assert orig_ver is not None
            orig_chunk_content = orig_chunks[0].content
            orig_chunk_embedding = list(orig_chunks[0].embedding)  # type: ignore[arg-type]
            orig_extracted_text = orig_ver.extracted_text
            orig_extracted_sha256 = orig_ver.extracted_text_sha256
            orig_chunk_count = orig_ver.chunk_count
            orig_token_count = orig_ver.token_count
            orig_processing_status = orig_ver.processing_status

        # Re-queue and force a genuine PostgreSQL DBAPIError during chunk insert
        # by returning 3-dim vectors while reporting dimensions=3 to pass the
        # processor check and fail at PostgreSQL Vector(1536) insert after DELETE.
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, job_id)
            assert job is not None
            job.status = KnowledgeIngestionJobStatus.PENDING.value
            job.completed_at = None

        res2 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(dimensions=3),
            ),
        )
        assert res2.outcome == KnowledgeIngestionJobOutcome.RETRY_SCHEDULED

        async with session_factory() as verify_session:
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            ver = await verify_session.get(KnowledgeDocumentVersion, ver_id)
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            assert len(chunks) == 1
            assert chunks[0].content == orig_chunk_content
            assert list(chunks[0].embedding) == orig_chunk_embedding  # type: ignore[arg-type]
            assert ver is not None
            assert ver.extracted_text == orig_extracted_text
            assert ver.extracted_text_sha256 == orig_extracted_sha256
            assert ver.chunk_count == orig_chunk_count
            assert ver.token_count == orig_token_count
            assert ver.processing_status == orig_processing_status
            assert ver.processing_status == KnowledgeProcessingStatus.INDEXED.value
            assert job is not None
            assert job.status == KnowledgeIngestionJobStatus.RETRY_WAIT.value
            assert job.status != KnowledgeIngestionJobStatus.COMPLETED.value
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_expired_lease_with_same_token_prevents_persistence_in_postgres(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify an expired lease with the same token cannot persist results in PostgreSQL."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, _doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Expired lease test content."
    )

    try:

        class _ExpiringProvider(_FakeEmbeddingProvider):
            async def embed_texts(self, texts) -> list[list[float]]:
                # Expire lease_expires_at while keeping the exact same lease_token.
                async with session_factory() as s, s.begin():
                    job = await s.get(KnowledgeIngestionJob, job_id)
                    assert job is not None
                    job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
                return await super().embed_texts(texts)

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=None,
            max_attempts=5,
        )
        res = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_ExpiringProvider(),
            ),
        )
        assert res.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST

        async with session_factory() as verify_session:
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            ver = await verify_session.get(KnowledgeDocumentVersion, ver_id)
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            assert chunks == []
            assert ver is not None
            assert ver.processing_status == KnowledgeProcessingStatus.EMBEDDING.value
            assert job is not None
            assert job.status == KnowledgeIngestionJobStatus.PROCESSING.value
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_lease_expires_while_waiting_for_row_lock_in_postgres(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify clock_timestamp() catches lease expiry that occurs while waiting on FOR UPDATE."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, _doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Lock-wait expiry test content."
    )

    try:
        from app.services.knowledge_ingestion_worker import (
            claim_next_knowledge_ingestion_job,
        )

        # Claim with a 1.5s lease so it is valid when Transaction B starts,
        # then expires while Transaction B is blocked waiting on Transaction A's row lock.
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=1.5,
            heartbeat_interval_seconds=None,
            max_attempts=5,
        )
        claimed = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        assert claimed is not None

        async with session_factory() as s:
            job_row = await s.get(KnowledgeIngestionJob, job_id)
            assert job_row is not None and job_row.lease_expires_at is not None
            lease_expires_at = job_row.lease_expires_at

        lock_acquired = asyncio.Event()
        release_lock = asyncio.Event()
        holder_pid: int | None = None

        async def transaction_a_holder() -> None:
            nonlocal holder_pid
            async with session_factory() as sess_a, sess_a.begin():
                holder_pid = await sess_a.scalar(text("SELECT pg_backend_pid()"))
                row = await sess_a.scalar(
                    select(KnowledgeIngestionJob)
                    .where(KnowledgeIngestionJob.id == job_id)
                    .with_for_update()
                )
                assert row is not None
                lock_acquired.set()
                await release_lock.wait()

        holder_task = asyncio.create_task(transaction_a_holder())
        processor_task: asyncio.Task[None] | None = None
        try:
            await asyncio.wait_for(lock_acquired.wait(), timeout=5.0)
            assert holder_pid is not None

            handler = build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(),
            )
            processor_task = asyncio.create_task(handler(claimed))

            # Poll pg_stat_activity until the processor transaction is active,
            # waiting on a Lock, blocked by Transaction A's PID, and xact_start < lease_expires_at.
            lock_wait_confirmed = False
            for _ in range(100):
                async with session_factory() as obs_session:
                    row = (
                        await obs_session.execute(
                            text(
                                "SELECT xact_start, clock_timestamp() "
                                "FROM pg_stat_activity "
                                "WHERE datname = current_database() "
                                "  AND state = 'active' "
                                "  AND wait_event_type = 'Lock' "
                                "  AND :holder_pid = ANY(pg_blocking_pids(pid)) "
                                "  AND query LIKE '%knowledge_ingestion_jobs%FOR UPDATE%'"
                            ),
                            {"holder_pid": holder_pid},
                        )
                    ).first()
                if row is not None:
                    xact_start, db_clock = row
                    assert xact_start < lease_expires_at
                    if db_clock > lease_expires_at:
                        lock_wait_confirmed = True
                        break
                    lock_wait_confirmed = True
                    # Wait until PostgreSQL clock_timestamp() passes lease_expires_at.
                    remaining = (lease_expires_at - db_clock).total_seconds()
                    if remaining > 0:
                        await asyncio.sleep(remaining + 0.1)
                    break
                await asyncio.sleep(0.02)

            assert lock_wait_confirmed, (
                "Processor transaction was not observed blocked by Transaction A in pg_stat_activity"
            )
        except BaseException:
            if processor_task is not None and not processor_task.done():
                processor_task.cancel()
                await asyncio.gather(processor_task, return_exceptions=True)
            raise
        finally:
            release_lock.set()
            await holder_task

        assert processor_task is not None
        from app.services.knowledge_ingestion_worker import IngestionLeaseLostError

        with pytest.raises(IngestionLeaseLostError, match="expired"):
            await processor_task

        async with session_factory() as verify_session:
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            ver = await verify_session.get(KnowledgeDocumentVersion, ver_id)
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            assert chunks == []
            assert ver is not None
            # The first lease-fenced transition (to EXTRACTING) blocks on the row lock
            # until the lease expires, so the version remains PENDING.
            assert ver.processing_status == KnowledgeProcessingStatus.PENDING.value
            assert job is not None
            assert job.status == KnowledgeIngestionJobStatus.PROCESSING.value
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_document_soft_deleted_during_embedding_rejects_persistence_in_postgres(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """Verify soft-deleting KnowledgeDocument mid-embedding dead-letters job and preserves chunks."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(root=tmp_path / "private-docs")
    ws_id, doc_id, ver_id, job_id = await _seed_uploaded_version(
        session_factory, storage, content=b"Initial indexed content."
    )

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120, heartbeat_interval_seconds=30, max_attempts=5
        )
        res1 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_FakeEmbeddingProvider(),
            ),
        )
        assert res1.outcome == KnowledgeIngestionJobOutcome.COMPLETED

        # Snapshot existing version state before reprocessing.
        async with session_factory() as snap_session:
            orig_ver = await snap_session.get(KnowledgeDocumentVersion, ver_id)
            assert orig_ver is not None
            orig_extracted_text = orig_ver.extracted_text
            orig_extracted_sha256 = orig_ver.extracted_text_sha256
            orig_chunk_count = orig_ver.chunk_count
            orig_token_count = orig_ver.token_count

        # Re-queue and soft-delete the parent document during embedding.
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, job_id)
            assert job is not None
            job.status = KnowledgeIngestionJobStatus.PENDING.value
            job.completed_at = None

        class _DeletingProvider(_FakeEmbeddingProvider):
            async def embed_texts(self, texts) -> list[list[float]]:
                async with session_factory() as s, s.begin():
                    doc = await s.get(KnowledgeDocument, doc_id)
                    assert doc is not None
                    doc.deleted_at = datetime.now(UTC)
                return await super().embed_texts(texts)

        res2 = await process_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
            handler=build_knowledge_ingestion_handler(
                session_factory=session_factory,
                storage=storage,
                embedding_provider=_DeletingProvider(),
            ),
        )
        assert res2.outcome == KnowledgeIngestionJobOutcome.DEAD_LETTERED

        async with session_factory() as verify_session:
            chunks = list(
                (
                    await verify_session.scalars(
                        select(DocumentChunk).where(
                            DocumentChunk.workspace_id == ws_id,
                            DocumentChunk.version_id == ver_id,
                        )
                    )
                ).all()
            )
            ver = await verify_session.get(KnowledgeDocumentVersion, ver_id)
            job = await verify_session.get(KnowledgeIngestionJob, job_id)
            assert len(chunks) == 1
            assert chunks[0].content == "Initial indexed content."
            assert ver is not None
            assert ver.extracted_text == orig_extracted_text
            assert ver.extracted_text_sha256 == orig_extracted_sha256
            assert ver.chunk_count == orig_chunk_count
            assert ver.token_count == orig_token_count
            assert ver.processing_status == KnowledgeProcessingStatus.INDEXED.value
            assert job is not None
            assert job.status == KnowledgeIngestionJobStatus.DEAD_LETTER.value
            assert job.last_error_code == "DocumentDeletedOrNotFound"
    finally:
        await _cleanup_workspace(session_factory, ws_id)
