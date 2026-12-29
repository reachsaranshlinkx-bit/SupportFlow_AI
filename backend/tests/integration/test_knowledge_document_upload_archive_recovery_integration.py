"""PostgreSQL integration tests for archive lease recovery reconciliation."""

from __future__ import annotations

import asyncio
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
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    create_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_pipeline import (
    run_upload_archive_pipeline_cycle,
)
from app.services.knowledge_document_upload_archive_recovery import (
    VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
    WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
    reconcile_expired_archive_leases,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerificationOutcome,
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriteOutcome,
    UploadArchiveWriterConfig,
    write_next_upload_archive_batch,
)
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


async def _seed_prepared_batch(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        workspace = Workspace(
            name=f"Archive Recovery WS {suffix}",
            slug=f"archive-recovery-ws-{suffix}",
        )
        session.add(workspace)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=workspace.id,
            name=f"Archive Recovery KB {suffix}",
            slug=f"archive-recovery-kb-{suffix}",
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
            original_filename="recovery-test.pdf",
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
        reason=f"recovery-test-{suffix}",
        now=lambda: FIXED_NOW,
    )
    assert batch_result is not None
    return workspace_id, batch_result.batch_id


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


@pytest.mark.asyncio
async def test_expired_writer_and_verifier_leases_at_max_attempts_reconcile_idempotently(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    writer_config = UploadArchiveWriterConfig(
        heartbeat_interval_seconds=None, max_attempts=3
    )
    verifier_config = UploadArchiveVerifierConfig(
        heartbeat_interval_seconds=None, max_attempts=3
    )

    ws_writer, batch_writer = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_verifier, batch_verifier = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )

    try:
        # Write batch_verifier so it enters ARCHIVE_WRITTEN with real stored object.
        write_res = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=writer_config,
            batch_id=batch_verifier,
            now=lambda: FIXED_NOW,
        )
        assert write_res.outcome == UploadArchiveWriteOutcome.WRITTEN

        # Simulate process crash after final-attempt claim on both batches.
        async with session_factory() as session, session.begin():
            w_row = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_writer)
            v_row = await session.get(
                KnowledgeDocumentUploadArchiveBatch, batch_verifier
            )
            assert w_row is not None and v_row is not None

            w_row.attempt_count = 3
            w_row.archive_lease_token = uuid4()
            w_row.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=10)
            w_row.next_attempt_at = FIXED_NOW + timedelta(minutes=5)

            v_row.verification_attempt_count = 3
            v_row.archive_lease_token = uuid4()
            v_row.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=10)
            v_row.next_attempt_at = FIXED_NOW + timedelta(minutes=5)

        first = await reconcile_expired_archive_leases(
            session_factory=session_factory,
            writer_config=writer_config,
            verifier_config=verifier_config,
            now=lambda: FIXED_NOW,
        )
        assert first.writer_recovered_count == 1
        assert first.verifier_recovered_count == 1
        assert first.total_recovered_count == 2
        assert batch_writer in first.writer_batch_ids
        assert batch_verifier in first.verifier_batch_ids

        # Repeated run is idempotent and creates no duplicate events.
        second = await reconcile_expired_archive_leases(
            session_factory=session_factory,
            writer_config=writer_config,
            verifier_config=verifier_config,
            now=lambda: FIXED_NOW,
        )
        assert second.total_recovered_count == 0

        async with session_factory() as session:
            w_row = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_writer)
            v_row = await session.get(
                KnowledgeDocumentUploadArchiveBatch, batch_verifier
            )
            assert w_row is not None and v_row is not None

            assert (
                w_row.status
                == KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
            )
            assert w_row.last_error_code == WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE
            assert w_row.next_attempt_at is None
            assert w_row.archive_lease_token is None
            assert w_row.archive_lease_expires_at is None

            assert (
                v_row.status
                == KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
            )
            assert (
                v_row.last_error_code == VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE
            )
            assert v_row.next_attempt_at is None
            assert v_row.archive_lease_token is None
            assert v_row.archive_lease_expires_at is None
            # Existing archive metadata and stored object remain untouched.
            assert v_row.archive_sha256 == write_res.archive_sha256
            assert await storage.exists(v_row.archive_key)

            w_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == batch_writer,
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
                        )
                    )
                ).all()
            )
            v_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == batch_verifier,
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
                        )
                    )
                ).all()
            )
            assert len(w_events) == 1
            assert w_events[0].details is not None
            assert w_events[0].details["stage"] == "writer"
            assert w_events[0].details["attempt_count"] == 3

            assert len(v_events) == 1
            assert v_events[0].details is not None
            assert v_events[0].details["stage"] == "verifier"
            assert v_events[0].details["verification_attempt_count"] == 3
    finally:
        await _cleanup_workspace(session_factory, workspace_id=ws_writer)
        await _cleanup_workspace(session_factory, workspace_id=ws_verifier)


@pytest.mark.asyncio
async def test_active_leases_and_below_max_attempts_are_not_reconciled(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    writer_config = UploadArchiveWriterConfig(
        heartbeat_interval_seconds=None, max_attempts=3
    )
    verifier_config = UploadArchiveVerifierConfig(
        heartbeat_interval_seconds=None, max_attempts=3
    )

    ws_active_w, batch_active_w = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_below_w, batch_below_w = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_active_v, batch_active_v = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_below_v, batch_below_v = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )

    try:
        for batch_id in (batch_active_v, batch_below_v):
            w_res = await write_next_upload_archive_batch(
                session_factory=session_factory,
                storage=storage,
                config=writer_config,
                batch_id=batch_id,
                now=lambda: FIXED_NOW,
            )
            assert w_res.outcome == UploadArchiveWriteOutcome.WRITTEN

        active_w_token = uuid4()
        below_w_token = uuid4()
        active_v_token = uuid4()
        below_v_token = uuid4()

        async with session_factory() as session, session.begin():
            aw = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_active_w)
            bw = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_below_w)
            av = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_active_v)
            bv = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_below_v)
            assert aw is not None and bw is not None
            assert av is not None and bv is not None

            aw.attempt_count = 3
            aw.archive_lease_token = active_w_token
            aw.archive_lease_expires_at = FIXED_NOW + timedelta(seconds=60)

            bw.attempt_count = 2
            bw.archive_lease_token = below_w_token
            bw.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=10)

            av.verification_attempt_count = 3
            av.archive_lease_token = active_v_token
            av.archive_lease_expires_at = FIXED_NOW + timedelta(seconds=60)

            bv.verification_attempt_count = 2
            bv.archive_lease_token = below_v_token
            bv.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=10)

        res = await reconcile_expired_archive_leases(
            session_factory=session_factory,
            writer_config=writer_config,
            verifier_config=verifier_config,
            now=lambda: FIXED_NOW,
        )
        assert res.total_recovered_count == 0

        async with session_factory() as session:
            aw = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_active_w)
            bw = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_below_w)
            av = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_active_v)
            bv = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_below_v)
            assert aw is not None and bw is not None
            assert av is not None and bv is not None

            assert aw.status == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
            assert aw.archive_lease_token == active_w_token
            assert bw.status == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
            assert bw.archive_lease_token == below_w_token
            assert (
                av.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
            )
            assert av.archive_lease_token == active_v_token
            assert (
                bv.status
                == KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
            )
            assert bv.archive_lease_token == below_v_token
    finally:
        await _cleanup_workspace(session_factory, workspace_id=ws_active_w)
        await _cleanup_workspace(session_factory, workspace_id=ws_below_w)
        await _cleanup_workspace(session_factory, workspace_id=ws_active_v)
        await _cleanup_workspace(session_factory, workspace_id=ws_below_v)


@pytest.mark.asyncio
async def test_fair_interleaved_recovery_across_writer_and_verifier_stages(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    writer_config = UploadArchiveWriterConfig(
        heartbeat_interval_seconds=None, max_attempts=3
    )
    verifier_config = UploadArchiveVerifierConfig(
        heartbeat_interval_seconds=None, max_attempts=3
    )

    ws_w1, batch_w1 = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_w2, batch_w2 = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_v1, batch_v1 = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )

    try:
        write_res = await write_next_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            config=writer_config,
            batch_id=batch_v1,
            now=lambda: FIXED_NOW,
        )
        assert write_res.outcome == UploadArchiveWriteOutcome.WRITTEN

        async with session_factory() as session, session.begin():
            w1 = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_w1)
            w2 = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_w2)
            v1 = await session.get(KnowledgeDocumentUploadArchiveBatch, batch_v1)
            assert w1 is not None and w2 is not None and v1 is not None

            for idx, w_row in enumerate((w1, w2)):
                w_row.attempt_count = 3
                w_row.archive_lease_token = uuid4()
                w_row.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=20 - idx)

            v1.verification_attempt_count = 3
            v1.archive_lease_token = uuid4()
            v1.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=10)

        first = await reconcile_expired_archive_leases(
            session_factory=session_factory,
            writer_config=writer_config,
            verifier_config=verifier_config,
            batch_size=2,
            now=lambda: FIXED_NOW,
        )
        assert first.total_recovered_count == 2
        assert first.writer_recovered_count == 1
        assert first.verifier_recovered_count == 1
        assert batch_v1 in first.verifier_batch_ids

        # Remaining writer batch is recovered on the next call.
        second = await reconcile_expired_archive_leases(
            session_factory=session_factory,
            writer_config=writer_config,
            verifier_config=verifier_config,
            batch_size=2,
            now=lambda: FIXED_NOW,
        )
        assert second.writer_recovered_count == 1
        assert second.verifier_recovered_count == 0
    finally:
        await _cleanup_workspace(session_factory, workspace_id=ws_w1)
        await _cleanup_workspace(session_factory, workspace_id=ws_w2)
        await _cleanup_workspace(session_factory, workspace_id=ws_v1)


@pytest.mark.asyncio
async def test_concurrent_reconciliation_and_pipeline_continuation(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    writer_config = UploadArchiveWriterConfig(
        heartbeat_interval_seconds=None, max_attempts=2
    )
    verifier_config = UploadArchiveVerifierConfig(
        heartbeat_interval_seconds=None, max_attempts=2
    )

    ws_exhausted, batch_exhausted = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )
    ws_healthy, batch_healthy = await _seed_prepared_batch(
        session_factory, suffix=uuid4().hex[:12]
    )

    try:
        async with session_factory() as session, session.begin():
            row = await session.get(
                KnowledgeDocumentUploadArchiveBatch, batch_exhausted
            )
            assert row is not None
            row.attempt_count = 2
            row.archive_lease_token = uuid4()
            row.archive_lease_expires_at = FIXED_NOW - timedelta(seconds=5)

        # Two concurrent reconciliation calls must process the row at most once total.
        rec_a, rec_b = await asyncio.gather(
            reconcile_expired_archive_leases(
                session_factory=session_factory,
                writer_config=writer_config,
                verifier_config=verifier_config,
                now=lambda: FIXED_NOW,
            ),
            reconcile_expired_archive_leases(
                session_factory=session_factory,
                writer_config=writer_config,
                verifier_config=verifier_config,
                now=lambda: FIXED_NOW,
            ),
        )
        all_recovered_ids = rec_a.writer_batch_ids + rec_b.writer_batch_ids
        assert all_recovered_ids.count(batch_exhausted) == 1
        assert set(rec_a.writer_batch_ids).isdisjoint(set(rec_b.writer_batch_ids))

        # Pipeline cycle runs reconciliation and still writes & verifies batch_healthy.
        cycle = await run_upload_archive_pipeline_cycle(
            session_factory=session_factory,
            storage=storage,
            writer_config=writer_config,
            verifier_config=verifier_config,
            writer_batch_id=batch_healthy,
            now=lambda: FIXED_NOW,
        )
        assert cycle.recovery_result is not None
        assert cycle.recovery_result.total_recovered_count == 0
        assert cycle.writer_result.outcome == UploadArchiveWriteOutcome.WRITTEN
        assert (
            cycle.verifier_result.outcome == UploadArchiveVerificationOutcome.VERIFIED
        )
    finally:
        await _cleanup_workspace(session_factory, workspace_id=ws_exhausted)
        await _cleanup_workspace(session_factory, workspace_id=ws_healthy)
