"""PostgreSQL integration tests for M1 knowledge ingestion worker infrastructure."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.knowledge import (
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
from app.services.knowledge_ingestion_worker import (
    LEASE_EXPIRED_ERROR_CODE,
    KnowledgeIngestionJobOutcome,
    KnowledgeIngestionWorkerConfig,
    PermanentIngestionError,
    RetryableIngestionError,
    claim_next_knowledge_ingestion_job,
    complete_knowledge_ingestion_job,
    fail_knowledge_ingestion_job,
    recover_expired_knowledge_ingestion_jobs,
    renew_knowledge_ingestion_lease,
)

pytestmark = pytest.mark.integration


async def _seed_jobs(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    count: int = 1,
    status: KnowledgeIngestionJobStatus = KnowledgeIngestionJobStatus.PENDING,
    attempt_count: int = 0,
    next_attempt_at: datetime | None = None,
    lease_token: UUID | None = None,
    lease_expires_at: datetime | None = None,
    started_at: datetime | None = None,
) -> tuple[UUID, list[UUID]]:
    """Create an isolated workspace, KB, documents, versions, and ingestion jobs."""
    suffix = uuid4().hex[:12]
    job_ids: list[UUID] = []

    async with session_factory() as session, session.begin():
        ws = Workspace(
            name=f"Ingest WS {suffix}",
            slug=f"ingest-ws-{suffix}",
        )
        session.add(ws)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=ws.id,
            name=f"Ingest KB {suffix}",
            slug=f"ingest-kb-{suffix}",
        )
        session.add(kb)
        await session.flush()

        for idx in range(count):
            doc = KnowledgeDocument(
                workspace_id=ws.id,
                knowledge_base_id=kb.id,
                display_id=f"DOC-{uuid4().hex[:8].upper()}",
                title=f"Doc {idx}",
                slug=f"doc-{idx}-{suffix}",
                category="General",
            )
            session.add(doc)
            await session.flush()

            ver = KnowledgeDocumentVersion(
                workspace_id=ws.id,
                document_id=doc.id,
                version_number=1,
                version_label="v1.0",
                source_type=KnowledgeSourceType.UPLOAD,
                storage_key=f"knowledge-documents/test-{uuid4().hex}",
                original_filename="test.pdf",
                mime_type="application/pdf",
                size_bytes=128,
                source_file_sha256="a" * 64,
                processing_status=KnowledgeProcessingStatus.PENDING,
            )
            session.add(ver)
            await session.flush()

            job = KnowledgeIngestionJob(
                workspace_id=ws.id,
                document_id=doc.id,
                version_id=ver.id,
                status=status.value,
                attempt_count=attempt_count,
                next_attempt_at=next_attempt_at,
                lease_token=lease_token,
                lease_expires_at=lease_expires_at,
                started_at=started_at,
            )
            session.add(job)
            await session.flush()
            job_ids.append(job.id)

        return ws.id, job_ids


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest.mark.asyncio
async def test_claim_pending_and_due_retry_jobs_in_postgres(
    test_engine: AsyncEngine,
) -> None:
    """Verify claiming pending and due retry_wait jobs in PostgreSQL."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_id, job_ids = await _seed_jobs(session_factory, count=1)

    try:
        config = KnowledgeIngestionWorkerConfig(lease_seconds=120, max_attempts=5)
        claimed = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
        )
        assert claimed is not None
        assert claimed.job_id == job_ids[0]
        assert claimed.attempt_count == 1

        # Move to due retry_wait and verify it can be claimed again.
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, job_ids[0])
            assert job is not None
            db_now = await session.scalar(select(func.now()))
            assert db_now is not None
            job.status = KnowledgeIngestionJobStatus.RETRY_WAIT.value
            job.lease_token = None
            job.lease_expires_at = None
            job.next_attempt_at = db_now - timedelta(seconds=5)

        claimed_retry = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
        )
        assert claimed_retry is not None
        assert claimed_retry.job_id == job_ids[0]
        assert claimed_retry.attempt_count == 2
        assert claimed_retry.lease_token != claimed.lease_token
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_concurrent_workers_cannot_claim_same_job_and_skip_locked_claims_next(
    test_engine: AsyncEngine,
) -> None:
    """Verify FOR UPDATE SKIP LOCKED prevents double-claim and lets worker 2 claim job 2."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_id, job_ids = await _seed_jobs(session_factory, count=2)

    try:
        # Hold an explicit row lock on job 1 in an overlapping PostgreSQL transaction.
        async with session_factory() as lock_session, lock_session.begin():
            locked = await lock_session.scalar(
                select(KnowledgeIngestionJob)
                .where(KnowledgeIngestionJob.id == job_ids[0])
                .with_for_update()
            )
            assert locked is not None

            # Worker B runs concurrently while job 1 is locked: SKIP LOCKED must claim job 2.
            worker_b_claim = await claim_next_knowledge_ingestion_job(
                session_factory=session_factory,
                config=KnowledgeIngestionWorkerConfig(
                    lease_seconds=120, max_attempts=5
                ),
            )
            assert worker_b_claim is not None
            assert worker_b_claim.job_id == job_ids[1]

            # A third worker running concurrently while job 1 is locked and job 2 is processing gets None.
            worker_c_claim = await claim_next_knowledge_ingestion_job(
                session_factory=session_factory,
                config=KnowledgeIngestionWorkerConfig(
                    lease_seconds=120, max_attempts=5
                ),
            )
            assert worker_c_claim is None
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_concurrent_claim_race_awards_single_job_to_one_worker(
    test_engine: AsyncEngine,
) -> None:
    """Verify two concurrent workers racing for one pending job never both claim it."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_id, job_ids = await _seed_jobs(session_factory, count=1)

    try:
        config = KnowledgeIngestionWorkerConfig(lease_seconds=120, max_attempts=5)
        results = await asyncio.gather(
            claim_next_knowledge_ingestion_job(
                session_factory=session_factory, config=config
            ),
            claim_next_knowledge_ingestion_job(
                session_factory=session_factory, config=config
            ),
        )
        non_none = [r for r in results if r is not None]
        assert len(non_none) == 1
        assert non_none[0].job_id == job_ids[0]
        assert non_none[0].attempt_count == 1
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_lease_renewal_and_completion_fencing_after_replacement_in_postgres(
    test_engine: AsyncEngine,
) -> None:
    """Verify token fencing blocks stale renewals and old-owner completions."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_id, _job_ids = await _seed_jobs(session_factory, count=1)

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=30,
            max_attempts=5,
        )
        old_claim = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
        )
        assert old_claim is not None

        # Valid token renews; wrong token fails.
        assert (
            await renew_knowledge_ingestion_lease(
                session_factory=session_factory,
                job_id=old_claim.job_id,
                lease_token=old_claim.lease_token,
                config=config,
            )
            is True
        )
        assert (
            await renew_knowledge_ingestion_lease(
                session_factory=session_factory,
                job_id=old_claim.job_id,
                lease_token=uuid4(),
                config=config,
            )
            is False
        )

        # Simulate lease expiry + recovery + new worker claim.
        past = datetime.now(UTC) - timedelta(seconds=10)
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, old_claim.job_id)
            assert job is not None
            job.lease_expires_at = past

        recovery = await recover_expired_knowledge_ingestion_jobs(
            session_factory=session_factory,
            config=config,
        )
        assert recovery.recovered_count == 1

        # Make retry immediately due and claim by new worker.
        async with session_factory() as session, session.begin():
            job = await session.get(KnowledgeIngestionJob, old_claim.job_id)
            assert job is not None
            job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

        new_claim = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory,
            config=config,
        )
        assert new_claim is not None
        assert new_claim.lease_token != old_claim.lease_token

        # Old lease owner cannot complete after lease replacement.
        assert (
            await complete_knowledge_ingestion_job(
                session_factory=session_factory,
                job_id=old_claim.job_id,
                lease_token=old_claim.lease_token,
            )
            is False
        )

        # New lease owner CAN complete.
        assert (
            await complete_knowledge_ingestion_job(
                session_factory=session_factory,
                job_id=new_claim.job_id,
                lease_token=new_claim.lease_token,
            )
            is True
        )
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_retry_and_dead_letter_transitions_satisfy_postgres_constraints(
    test_engine: AsyncEngine,
) -> None:
    """Verify retry_wait and dead_letter updates satisfy all PostgreSQL CHECK constraints."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_id, job_ids = await _seed_jobs(session_factory, count=2)

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=30,
            max_attempts=2,
            base_backoff_seconds=30,
            max_backoff_seconds=1800,
        )

        # Claim both pending jobs first (next_attempt_at IS NULL sorts before retry_wait).
        c1 = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        c2 = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        assert c1 is not None and c2 is not None

        # Job 2: permanent failure on attempt 1 -> dead_letter immediately
        r2 = await fail_knowledge_ingestion_job(
            session_factory=session_factory,
            claimed=c2,
            config=config,
            error=PermanentIngestionError("bad format", error_code="CorruptPdf"),
        )
        assert r2.outcome == KnowledgeIngestionJobOutcome.DEAD_LETTERED

        # Job 1: retryable failure -> retry_wait -> second attempt -> dead_letter
        r1 = await fail_knowledge_ingestion_job(
            session_factory=session_factory,
            claimed=c1,
            config=config,
            error=RetryableIngestionError("transient"),
        )
        assert r1.outcome == KnowledgeIngestionJobOutcome.RETRY_SCHEDULED

        async with session_factory() as session, session.begin():
            j1 = await session.get(KnowledgeIngestionJob, c1.job_id)
            assert j1 is not None
            assert j1.status == KnowledgeIngestionJobStatus.RETRY_WAIT.value
            assert j1.next_attempt_at is not None
            assert j1.lease_token is None
            j1.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)

        c1_retry = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        assert c1_retry is not None
        assert c1_retry.job_id == c1.job_id
        assert c1_retry.attempt_count == 2
        r1_final = await fail_knowledge_ingestion_job(
            session_factory=session_factory,
            claimed=c1_retry,
            config=config,
            error=RetryableIngestionError("exhausted"),
        )
        assert r1_final.outcome == KnowledgeIngestionJobOutcome.DEAD_LETTERED

        async with session_factory() as verify_session:
            jobs = list(
                (
                    await verify_session.scalars(
                        select(KnowledgeIngestionJob).where(
                            KnowledgeIngestionJob.id.in_(job_ids)
                        )
                    )
                ).all()
            )
            assert len(jobs) == 2
            for job in jobs:
                assert job.status == KnowledgeIngestionJobStatus.DEAD_LETTER.value
                assert job.dead_lettered_at is not None
                assert job.next_attempt_at is None
                assert job.lease_token is None
                assert job.lease_expires_at is None
    finally:
        await _cleanup_workspace(session_factory, ws_id)


@pytest.mark.asyncio
async def test_expired_lease_recovery_protects_active_and_concurrent_recoverers(
    test_engine: AsyncEngine,
) -> None:
    """Verify recovery protects active leases and concurrent recoverers don't double-recover."""
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    ws_id, _job_ids = await _seed_jobs(session_factory, count=3)

    try:
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=30,
            max_attempts=5,
            recovery_batch_size=10,
        )
        c1 = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        c2 = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        c3 = await claim_next_knowledge_ingestion_job(
            session_factory=session_factory, config=config
        )
        assert c1 is not None and c2 is not None and c3 is not None

        # Expire c1 and c2; keep c3 active.
        past = datetime.now(UTC) - timedelta(seconds=10)
        async with session_factory() as session, session.begin():
            for jid in (c1.job_id, c2.job_id):
                j = await session.get(KnowledgeIngestionJob, jid)
                assert j is not None
                j.lease_expires_at = past

        # Lock c1 in an overlapping transaction while recovery runs.
        async with session_factory() as lock_session, lock_session.begin():
            locked = await lock_session.scalar(
                select(KnowledgeIngestionJob)
                .where(KnowledgeIngestionJob.id == c1.job_id)
                .with_for_update()
            )
            assert locked is not None

            rec_a = await recover_expired_knowledge_ingestion_jobs(
                session_factory=session_factory,
                config=config,
            )
            # Only c2 is unlocked & expired; c3 is active; c1 is locked.
            assert rec_a.recovered_job_ids == (c2.job_id,)

        # Now c1 is unlocked: concurrent recovery workers must not recover c1 twice.
        rec_b, rec_c = await asyncio.gather(
            recover_expired_knowledge_ingestion_jobs(
                session_factory=session_factory, config=config
            ),
            recover_expired_knowledge_ingestion_jobs(
                session_factory=session_factory, config=config
            ),
        )
        recovered_second_round = list(rec_b.recovered_job_ids) + list(
            rec_c.recovered_job_ids
        )
        assert recovered_second_round == [c1.job_id]

        # Verify c3 (active) is still processing and c1/c2 did not increment attempt_count.
        async with session_factory() as verify_session:
            j1 = await verify_session.get(KnowledgeIngestionJob, c1.job_id)
            j2 = await verify_session.get(KnowledgeIngestionJob, c2.job_id)
            j3 = await verify_session.get(KnowledgeIngestionJob, c3.job_id)
            assert j1 is not None and j2 is not None and j3 is not None
            assert j1.status == KnowledgeIngestionJobStatus.RETRY_WAIT.value
            assert j1.attempt_count == 1
            assert j1.last_error_code == LEASE_EXPIRED_ERROR_CODE
            assert j2.status == KnowledgeIngestionJobStatus.RETRY_WAIT.value
            assert j2.attempt_count == 1
            assert j3.status == KnowledgeIngestionJobStatus.PROCESSING.value
            assert j3.lease_token == c3.lease_token
    finally:
        await _cleanup_workspace(session_factory, ws_id)
