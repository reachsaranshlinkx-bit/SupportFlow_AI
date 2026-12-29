"""Offline unit tests for knowledge ingestion job claiming, leasing, retry, and recovery."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Self
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Update
from sqlalchemy.sql.elements import BinaryExpression, BooleanClauseList

import app.services.knowledge_ingestion_worker as ingestion_service
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)
from app.services.knowledge_ingestion_worker import (
    LEASE_EXPIRED_ERROR_CODE,
    ClaimedKnowledgeIngestionJob,
    KnowledgeIngestionJobOutcome,
    KnowledgeIngestionWorkerConfig,
    PermanentIngestionError,
    RetryableIngestionError,
    claim_next_knowledge_ingestion_job,
    classify_ingestion_exception,
    complete_knowledge_ingestion_job,
    compute_ingestion_retry_delay_seconds,
    fail_knowledge_ingestion_job,
    process_next_knowledge_ingestion_job,
    recover_expired_knowledge_ingestion_jobs,
    renew_knowledge_ingestion_lease,
)

pytestmark = pytest.mark.unit


class _FakeScalarResult:
    def __init__(self, items: list[KnowledgeIngestionJob]) -> None:
        self._items = items

    def all(self) -> list[KnowledgeIngestionJob]:
        return self._items


class _FakeIngestionDatabase:
    """In-memory transactional store simulating KnowledgeIngestionJob SQL."""

    def __init__(self, *, now_fn: Callable[[], datetime] | None = None) -> None:
        self.jobs: dict[UUID, KnowledgeIngestionJob] = {}
        self.now_fn = now_fn or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self.now_fn()

    def session_factory(self) -> _FakeIngestionSessionContext:
        return _FakeIngestionSessionContext(self)


class _FakeIngestionSessionContext:
    def __init__(self, db: _FakeIngestionDatabase) -> None:
        self._session = _FakeIngestionSession(db)

    async def __aenter__(self) -> _FakeIngestionSession:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            await self._session.rollback()
        return False


class _FakeBeginContext:
    def __init__(self, session: _FakeIngestionSession) -> None:
        self._session = session

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            await self._session.commit()
        else:
            await self._session.rollback()
        return False


class _FakeIngestionSession:
    def __init__(self, db: _FakeIngestionDatabase) -> None:
        self._db = db
        self._staged: dict[UUID, KnowledgeIngestionJob] = {}

    def begin(self) -> _FakeBeginContext:
        return _FakeBeginContext(self)

    async def flush(self) -> None:
        return None

    async def execute(self, stmt) -> None:
        if isinstance(stmt, Update):
            versions = getattr(self._db, "versions", None)
            if versions is None:
                return
            compiled = stmt.compile(dialect=postgresql.dialect())
            params = compiled.params
            ver_id = params.get("id_1")
            if ver_id in versions:
                ver = versions[ver_id]
                if "processing_status" in params:
                    ver.processing_status = params["processing_status"]
                if "updated_at" in params:
                    ver.updated_at = params["updated_at"]
        return

    async def commit(self) -> None:
        for job_id, job in self._staged.items():
            self._db.jobs[job_id] = deepcopy(job)
        self._staged.clear()

    async def rollback(self) -> None:
        self._staged.clear()

    def _current_jobs(self) -> list[KnowledgeIngestionJob]:
        merged = {k: deepcopy(v) for k, v in self._db.jobs.items()}
        merged.update({k: deepcopy(v) for k, v in self._staged.items()})
        return list(merged.values())

    async def scalar(self, stmt):
        if isinstance(stmt, Update):
            return self._execute_update(stmt)

        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        where_sql = str(stmt.whereclause)

        if (
            "knowledge_ingestion_jobs.id =" in where_sql
            and "status IN" not in where_sql
        ):
            job_id = params["id_1"]
            ws_id = params.get("workspace_id_1")
            job = self._staged.get(job_id) or self._db.jobs.get(job_id)
            if job is None or (ws_id is not None and job.workspace_id != ws_id):
                return None
            return str(job.status)

        if "status IN" in where_sql:
            # claim_next_knowledge_ingestion_job
            allowed_statuses = set(params["status_1"])
            now_val = params["next_attempt_at_1"]
            max_attempts = params["attempt_count_1"]
            eligible = [
                job
                for job in self._current_jobs()
                if str(job.status) in allowed_statuses
                and (job.next_attempt_at is None or job.next_attempt_at <= now_val)
                and job.attempt_count < max_attempts
            ]
            eligible.sort(
                key=lambda j: (
                    j.next_attempt_at is not None,
                    j.next_attempt_at or datetime.min.replace(tzinfo=UTC),
                    j.created_at,
                    j.id,
                )
            )
            if not eligible:
                return None
            chosen = eligible[0]
            self._staged[chosen.id] = chosen
            return chosen

        raise AssertionError(f"Unexpected scalar query in fake ingestion DB: {stmt}")

    async def scalars(self, stmt) -> _FakeScalarResult:
        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        where_sql = str(stmt.whereclause)

        if "lease_expires_at <=" in where_sql:
            expected_status = str(params["status_1"])
            now_val = params["lease_expires_at_1"]
            limit_val = int(params["param_1"])
            eligible = [
                job
                for job in self._current_jobs()
                if str(job.status) == expected_status
                and job.lease_expires_at is not None
                and job.lease_expires_at <= now_val
            ]
            eligible.sort(
                key=lambda j: (
                    j.lease_expires_at or datetime.min.replace(tzinfo=UTC),
                    j.created_at,
                    j.id,
                )
            )
            chosen = eligible[:limit_val]
            for job in chosen:
                self._staged[job.id] = job
            return _FakeScalarResult(chosen)

        raise AssertionError(f"Unexpected scalars query in fake ingestion DB: {stmt}")

    def _execute_update(self, stmt: Update):
        compiled = stmt.compile(dialect=postgresql.dialect())
        params = compiled.params
        job_id = params["id_1"]
        expected_status = str(params["status_1"])
        expected_token = params["lease_token_1"]
        now_val = params["lease_expires_at_1"]

        job = self._staged.get(job_id) or self._db.jobs.get(job_id)
        if job is None:
            return None

        matches = (
            str(job.status) == expected_status
            and job.lease_token == expected_token
            and job.lease_expires_at is not None
            and job.lease_expires_at > now_val
        )
        if not matches:
            return None

        updated = deepcopy(job)
        for col, expr in stmt._values.items():
            val = expr.value if hasattr(expr, "value") else expr
            if type(expr) in (BinaryExpression, BooleanClauseList):
                raise TypeError(f"Unexpected SQL expression in update: {expr}")
            setattr(updated, col.key, val)
        self._staged[job_id] = updated
        return updated.id


def _make_job(
    *,
    status: KnowledgeIngestionJobStatus = KnowledgeIngestionJobStatus.PENDING,
    attempt_count: int = 0,
    next_attempt_at: datetime | None = None,
    lease_token: UUID | None = None,
    lease_expires_at: datetime | None = None,
    started_at: datetime | None = None,
    created_at: datetime | None = None,
) -> KnowledgeIngestionJob:
    now = created_at or datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
    return KnowledgeIngestionJob(
        id=uuid4(),
        workspace_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
        status=status.value,
        attempt_count=attempt_count,
        next_attempt_at=next_attempt_at,
        lease_token=lease_token,
        lease_expires_at=lease_expires_at,
        started_at=started_at,
        created_at=now,
        updated_at=now,
    )


class TestRetryAndExceptionClassification:
    def test_exponential_backoff_bounds(self) -> None:
        # First retry (attempt 1, capped=30, min=15)
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=1,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 0.0,
            )
            == 15
        )
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=1,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 0.5,
            )
            == 23
        )
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=1,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 1.0,
            )
            == 30
        )
        # Higher retry attempt (attempt 2, capped=60, min=30)
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=2,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 1.0,
            )
            == 60
        )
        # Maximum backoff cap (attempt 10, capped=1800, min=900)
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=10,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 0.0,
            )
            == 900
        )
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=10,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 1.0,
            )
            == 1800
        )
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=3,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 1.0,
            )
            == 120
        )
        assert (
            compute_ingestion_retry_delay_seconds(
                attempt_count=10,
                base_backoff_seconds=30,
                max_backoff_seconds=1800,
                jitter_fn=lambda: 1.0,
            )
            == 1800
        )

    def test_classify_ingestion_exception_sanitizes_and_never_leaks_messages(
        self,
    ) -> None:
        perm = PermanentIngestionError(
            "secret document text or password=123",
            error_code="UnsupportedMimeType",
        )
        is_perm, code = classify_ingestion_exception(perm)
        assert is_perm is True
        assert code == "UnsupportedMimeType"

        retryable = RetryableIngestionError("sensitive stack trace details")
        is_perm_r, code_r = classify_ingestion_exception(retryable)
        assert is_perm_r is False
        assert code_r == "RetryableIngestionError"

        unknown = RuntimeError("raw db connection string postgres://user:pass@host/db")
        is_perm_u, code_u = classify_ingestion_exception(unknown)
        assert is_perm_u is False
        assert code_u == "RuntimeError"
        assert "postgres://" not in code_u


class TestKnowledgeIngestionJobClaimingAndLeasing:
    @pytest.mark.asyncio
    async def test_pending_job_selection_increments_attempt_and_sets_fresh_lease(
        self,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING, attempt_count=0)
        db.jobs[job.id] = job
        config = KnowledgeIngestionWorkerConfig(lease_seconds=120, max_attempts=5)

        claimed = await claim_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            now=db.now,
        )

        assert claimed is not None
        assert claimed.job_id == job.id
        assert claimed.workspace_id == job.workspace_id
        assert claimed.document_id == job.document_id
        assert claimed.version_id == job.version_id
        assert claimed.attempt_count == 1
        assert isinstance(claimed.lease_token, UUID)

        stored = db.jobs[job.id]
        assert stored.status == KnowledgeIngestionJobStatus.PROCESSING.value
        assert stored.attempt_count == 1
        assert stored.lease_token == claimed.lease_token
        assert stored.lease_expires_at == now + timedelta(seconds=120)
        assert stored.last_attempt_at == now
        assert stored.started_at == now
        assert stored.next_attempt_at is None

    @pytest.mark.asyncio
    async def test_due_retry_selection_and_future_retry_exclusion(self) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)

        future_job = _make_job(
            status=KnowledgeIngestionJobStatus.RETRY_WAIT,
            attempt_count=1,
            next_attempt_at=now + timedelta(seconds=60),
            created_at=now - timedelta(minutes=10),
        )
        due_job = _make_job(
            status=KnowledgeIngestionJobStatus.RETRY_WAIT,
            attempt_count=2,
            next_attempt_at=now - timedelta(seconds=1),
            created_at=now - timedelta(minutes=5),
        )
        db.jobs[future_job.id] = future_job
        db.jobs[due_job.id] = due_job

        config = KnowledgeIngestionWorkerConfig(max_attempts=5)

        first_claim = await claim_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            now=db.now,
        )
        assert first_claim is not None
        assert first_claim.job_id == due_job.id
        assert first_claim.attempt_count == 3

        second_claim = await claim_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            now=db.now,
        )
        assert second_claim is None

    @pytest.mark.asyncio
    async def test_max_attempt_exclusion(self) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        exhausted_job = _make_job(
            status=KnowledgeIngestionJobStatus.RETRY_WAIT,
            attempt_count=5,
            next_attempt_at=now - timedelta(seconds=5),
        )
        db.jobs[exhausted_job.id] = exhausted_job

        claimed = await claim_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=KnowledgeIngestionWorkerConfig(max_attempts=5),
            now=db.now,
        )
        assert claimed is None

    @pytest.mark.asyncio
    async def test_lease_renewal_valid_stale_and_expired(self) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        token = uuid4()
        job = _make_job(
            status=KnowledgeIngestionJobStatus.PROCESSING,
            attempt_count=1,
            lease_token=token,
            lease_expires_at=now + timedelta(seconds=60),
            started_at=now,
        )
        db.jobs[job.id] = job
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120, heartbeat_interval_seconds=30
        )

        # Valid renewal
        assert (
            await renew_knowledge_ingestion_lease(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                job_id=job.id,
                lease_token=token,
                config=config,
                now=db.now,
            )
            is True
        )
        assert db.jobs[job.id].lease_expires_at == now + timedelta(seconds=120)

        # Stale token rejected
        assert (
            await renew_knowledge_ingestion_lease(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                job_id=job.id,
                lease_token=uuid4(),
                config=config,
                now=db.now,
            )
            is False
        )

        # Expired lease rejected
        expired_now = now + timedelta(seconds=121)
        assert (
            await renew_knowledge_ingestion_lease(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                job_id=job.id,
                lease_token=token,
                config=config,
                now=lambda: expired_now,
            )
            is False
        )

    @pytest.mark.asyncio
    async def test_completion_with_correct_and_stale_lease(self) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        token = uuid4()
        job = _make_job(
            status=KnowledgeIngestionJobStatus.PROCESSING,
            attempt_count=1,
            lease_token=token,
            lease_expires_at=now + timedelta(seconds=60),
            started_at=now,
        )
        db.jobs[job.id] = job

        assert (
            await complete_knowledge_ingestion_job(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                job_id=job.id,
                lease_token=uuid4(),
                now=db.now,
            )
            is False
        )
        assert db.jobs[job.id].status == KnowledgeIngestionJobStatus.PROCESSING.value

        assert (
            await complete_knowledge_ingestion_job(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                job_id=job.id,
                lease_token=token,
                now=db.now,
            )
            is True
        )
        stored = db.jobs[job.id]
        assert stored.status == KnowledgeIngestionJobStatus.COMPLETED.value
        assert stored.completed_at == now
        assert stored.lease_token is None
        assert stored.lease_expires_at is None
        assert stored.next_attempt_at is None
        assert stored.last_error_code is None

    @pytest.mark.asyncio
    async def test_retry_scheduling_and_dead_letter_after_exhausted_attempts(
        self,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=120,
            heartbeat_interval_seconds=30,
            max_attempts=2,
            base_backoff_seconds=30,
            max_backoff_seconds=1800,
        )

        # Attempt 1 fails retryably -> retry_wait
        token_1 = uuid4()
        job = _make_job(
            status=KnowledgeIngestionJobStatus.PROCESSING,
            attempt_count=1,
            lease_token=token_1,
            lease_expires_at=now + timedelta(seconds=120),
            started_at=now,
        )
        db.jobs[job.id] = job
        claimed_1 = ClaimedKnowledgeIngestionJob(
            job_id=job.id,
            workspace_id=job.workspace_id,
            document_id=job.document_id,
            version_id=job.version_id,
            attempt_count=1,
            lease_token=token_1,
        )

        res_1 = await fail_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            claimed=claimed_1,
            config=config,
            error=RetryableIngestionError("transient failure"),
            now=db.now,
        )
        assert res_1.outcome == KnowledgeIngestionJobOutcome.RETRY_SCHEDULED
        assert res_1.next_attempt_at is not None
        assert (
            now + timedelta(seconds=15)
            <= res_1.next_attempt_at
            <= now + timedelta(seconds=30)
        )
        assert db.jobs[job.id].status == KnowledgeIngestionJobStatus.RETRY_WAIT.value
        assert db.jobs[job.id].lease_token is None
        assert db.jobs[job.id].last_error_code == "RetryableIngestionError"

        # Attempt 2 (== max_attempts) fails -> dead_letter
        token_2 = uuid4()
        job_2 = deepcopy(db.jobs[job.id])
        job_2.status = KnowledgeIngestionJobStatus.PROCESSING.value
        job_2.attempt_count = 2
        job_2.lease_token = token_2
        job_2.lease_expires_at = now + timedelta(seconds=120)
        job_2.next_attempt_at = None
        db.jobs[job.id] = job_2

        claimed_2 = ClaimedKnowledgeIngestionJob(
            job_id=job.id,
            workspace_id=job.workspace_id,
            document_id=job.document_id,
            version_id=job.version_id,
            attempt_count=2,
            lease_token=token_2,
        )
        res_2 = await fail_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            claimed=claimed_2,
            config=config,
            error=RuntimeError("unexpected error"),
            now=db.now,
        )
        assert res_2.outcome == KnowledgeIngestionJobOutcome.DEAD_LETTERED
        assert db.jobs[job.id].status == KnowledgeIngestionJobStatus.DEAD_LETTER.value
        assert db.jobs[job.id].dead_lettered_at == now
        assert db.jobs[job.id].next_attempt_at is None
        assert db.jobs[job.id].lease_token is None
        assert db.jobs[job.id].last_error_code == "RuntimeError"

    @pytest.mark.asyncio
    async def test_recover_expired_jobs_and_protect_active_leases(self) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)

        expired_retryable = _make_job(
            status=KnowledgeIngestionJobStatus.PROCESSING,
            attempt_count=1,
            lease_token=uuid4(),
            lease_expires_at=now - timedelta(seconds=5),
            started_at=now - timedelta(minutes=3),
        )
        expired_exhausted = _make_job(
            status=KnowledgeIngestionJobStatus.PROCESSING,
            attempt_count=5,
            lease_token=uuid4(),
            lease_expires_at=now,
            started_at=now - timedelta(minutes=3),
        )
        active_token = uuid4()
        active_job = _make_job(
            status=KnowledgeIngestionJobStatus.PROCESSING,
            attempt_count=1,
            lease_token=active_token,
            lease_expires_at=now + timedelta(seconds=30),
            started_at=now - timedelta(seconds=10),
        )
        db.jobs[expired_retryable.id] = expired_retryable
        db.jobs[expired_exhausted.id] = expired_exhausted
        db.jobs[active_job.id] = active_job

        config = KnowledgeIngestionWorkerConfig(
            max_attempts=5,
            base_backoff_seconds=30,
            max_backoff_seconds=1800,
            recovery_batch_size=10,
        )
        result = await recover_expired_knowledge_ingestion_jobs(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            now=db.now,
        )

        assert result.recovered_count == 2
        assert result.retried_count == 1
        assert result.dead_lettered_count == 1
        assert set(result.recovered_job_ids) == {
            expired_retryable.id,
            expired_exhausted.id,
        }

        # Attempt count must NOT be incremented during recovery.
        retried = db.jobs[expired_retryable.id]
        assert retried.status == KnowledgeIngestionJobStatus.RETRY_WAIT.value
        assert retried.attempt_count == 1
        assert retried.last_error_code == LEASE_EXPIRED_ERROR_CODE
        assert retried.lease_token is None
        assert retried.lease_expires_at is None
        assert retried.next_attempt_at is not None
        assert (
            now + timedelta(seconds=15)
            <= retried.next_attempt_at
            <= now + timedelta(seconds=30)
        )

        dead = db.jobs[expired_exhausted.id]
        assert dead.status == KnowledgeIngestionJobStatus.DEAD_LETTER.value
        assert dead.attempt_count == 5
        assert dead.last_error_code == LEASE_EXPIRED_ERROR_CODE
        assert dead.dead_lettered_at == now
        assert dead.next_attempt_at is None

        # Active lease must remain untouched.
        still_active = db.jobs[active_job.id]
        assert still_active.status == KnowledgeIngestionJobStatus.PROCESSING.value
        assert still_active.lease_token == active_token

    @pytest.mark.asyncio
    async def test_process_next_job_propagates_handler_cancellation(self) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        async def cancelling_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await process_next_knowledge_ingestion_job(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                config=KnowledgeIngestionWorkerConfig(
                    lease_seconds=120, heartbeat_interval_seconds=None
                ),
                handler=cancelling_handler,
                now=db.now,
            )

        assert db.jobs[job.id].status == KnowledgeIngestionJobStatus.PROCESSING.value


class TestKnowledgeIngestionLeaseHeartbeatSafety:
    @pytest.mark.asyncio
    async def test_repeated_renewal_exceptions_trigger_lease_loss_and_cancel_handler(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        renew_calls = 0

        async def failing_renew(**_kwargs: object) -> bool:
            nonlocal renew_calls
            renew_calls += 1
            raise RuntimeError("transient database error")

        complete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(
            ingestion_service, "renew_knowledge_ingestion_lease", failing_renew
        )
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )

        handler_cancelled = False

        async def slow_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_cancelled
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                handler_cancelled = True
                raise

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.12,
            heartbeat_interval_seconds=0.02,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=slow_handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST
        assert handler_cancelled is True
        assert renew_calls >= 2
        complete_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_renewal_returning_false_immediately_signals_lease_loss(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        renew_calls = 0

        async def lost_renew(**_kwargs: object) -> bool:
            nonlocal renew_calls
            renew_calls += 1
            return False

        complete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(
            ingestion_service, "renew_knowledge_ingestion_lease", lost_renew
        )
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )

        handler_cancelled = False

        async def slow_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_cancelled
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                handler_cancelled = True
                raise

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.20,
            heartbeat_interval_seconds=0.02,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=slow_handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST
        assert renew_calls == 1
        assert handler_cancelled is True
        complete_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_successful_renewal_after_transient_failure_refreshes_deadline(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        renew_calls = 0

        async def flaky_then_healthy_renew(**_kwargs: object) -> bool:
            nonlocal renew_calls
            renew_calls += 1
            if renew_calls == 1:
                raise RuntimeError("transient connection drop")
            return True

        monkeypatch.setattr(
            ingestion_service,
            "renew_knowledge_ingestion_lease",
            flaky_then_healthy_renew,
        )

        # Initial conservative window is 0.12 - 0.015 = 0.105s.
        # Handler runs for 0.14s (> initial 0.105s), which only succeeds because
        # the second heartbeat at ~0.06s refreshed the conservative deadline.
        async def handler_past_initial_deadline(
            _claimed: ClaimedKnowledgeIngestionJob,
        ) -> None:
            await asyncio.sleep(0.14)

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.12,
            heartbeat_interval_seconds=0.03,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=handler_past_initial_deadline,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.COMPLETED
        assert renew_calls >= 2
        assert db.jobs[job.id].status == KnowledgeIngestionJobStatus.COMPLETED.value

    @pytest.mark.asyncio
    async def test_hanging_renewal_is_bounded_by_conservative_deadline(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        renewal_cancelled = False
        handler_cancelled = False

        async def hanging_renew(**_kwargs: object) -> bool:
            nonlocal renewal_cancelled
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                renewal_cancelled = True
                raise
            return True

        complete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(
            ingestion_service, "renew_knowledge_ingestion_lease", hanging_renew
        )
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )

        async def slow_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_cancelled
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                handler_cancelled = True
                raise

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.10,
            heartbeat_interval_seconds=0.02,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=slow_handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST
        assert renewal_cancelled is True
        assert handler_cancelled is True
        complete_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_worker_cancellation_propagates_without_retry_or_completion(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        fail_mock = AsyncMock()
        complete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(
            ingestion_service, "fail_knowledge_ingestion_job", fail_mock
        )
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )

        handler_started = asyncio.Event()
        handler_cancelled = False

        async def blocking_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_cancelled
            handler_started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                handler_cancelled = True
                raise

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.20,
            heartbeat_interval_seconds=0.05,
        )
        task = asyncio.create_task(
            process_next_knowledge_ingestion_job(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                config=config,
                handler=blocking_handler,
                now=db.now,
            )
        )
        await handler_started.wait()
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert handler_cancelled is True
        fail_mock.assert_not_awaited()
        complete_mock.assert_not_awaited()
        assert db.jobs[job.id].status == KnowledgeIngestionJobStatus.PROCESSING.value

    @pytest.mark.asyncio
    async def test_initial_deadline_anchored_to_claim_start_across_claim_delay(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        orig_claim = ingestion_service.claim_next_knowledge_ingestion_job

        async def slow_claim(**kwargs: object) -> ClaimedKnowledgeIngestionJob | None:
            claimed = await orig_claim(**kwargs)  # type: ignore[arg-type]
            # Consume 0.14s of the 0.175s effective lease window before returning.
            await asyncio.sleep(0.14)
            return claimed

        renew_mock = AsyncMock(return_value=True)
        complete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(
            ingestion_service, "claim_next_knowledge_ingestion_job", slow_claim
        )
        monkeypatch.setattr(
            ingestion_service, "renew_knowledge_ingestion_lease", renew_mock
        )
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )

        handler_cancelled = False

        async def slow_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_cancelled
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                handler_cancelled = True
                raise

        # effective_lease_window = 0.20 - 0.025 = 0.175s.
        # After 0.14s claim delay, only ~0.035s remains (< 0.05s heartbeat interval),
        # so the heartbeat must hit the claim-anchored deadline before any renewal.
        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.20,
            heartbeat_interval_seconds=0.05,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=slow_handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST
        assert handler_cancelled is True
        renew_mock.assert_not_awaited()
        complete_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_expired_initial_deadline_at_heartbeat_start_signals_lease_loss(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        orig_claim = ingestion_service.claim_next_knowledge_ingestion_job

        async def expired_claim(
            **kwargs: object,
        ) -> ClaimedKnowledgeIngestionJob | None:
            claimed = await orig_claim(**kwargs)  # type: ignore[arg-type]
            # Exceed the entire 0.09s effective lease window before heartbeat starts.
            await asyncio.sleep(0.11)
            return claimed

        renew_mock = AsyncMock(return_value=True)
        complete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(
            ingestion_service, "claim_next_knowledge_ingestion_job", expired_claim
        )
        monkeypatch.setattr(
            ingestion_service, "renew_knowledge_ingestion_lease", renew_mock
        )
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )

        handler_invocations = 0

        async def slow_handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_invocations
            handler_invocations += 1
            await asyncio.sleep(5)

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.10,
            heartbeat_interval_seconds=0.02,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=slow_handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST
        assert handler_invocations == 0
        renew_mock.assert_not_awaited()
        complete_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_initial_deadline_with_heartbeat_enabled_is_rejected(
        self,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        claimed = ClaimedKnowledgeIngestionJob(
            job_id=uuid4(),
            workspace_id=uuid4(),
            document_id=uuid4(),
            version_id=uuid4(),
            attempt_count=1,
            lease_token=uuid4(),
        )
        handler_invocations = 0

        async def handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_invocations
            handler_invocations += 1

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.20,
            heartbeat_interval_seconds=0.05,
        )
        with pytest.raises(ValueError, match="initial_conservative_deadline"):
            await ingestion_service._run_handler_with_lease_heartbeat(
                session_factory=db.session_factory,  # type: ignore[arg-type]
                claimed=claimed,
                config=config,
                handler=handler,
                now=db.now,
                initial_conservative_deadline=None,
            )

        assert handler_invocations == 0

    @pytest.mark.asyncio
    async def test_guarded_handler_not_invoked_if_lease_expires_after_startup_check(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        real_loop = asyncio.get_running_loop()
        time_calls = 0

        class _ClockProxyLoop:
            def time(self) -> float:
                nonlocal time_calls
                time_calls += 1
                # Calls 1-4: claim start, pre-task check, heartbeat initial check,
                # and post-startup_ready check see t=100.0.
                # Call 5+: inside _guarded_handler(), clock has advanced past deadline.
                if time_calls <= 4:
                    return 100.0
                return 101.0

            def __getattr__(self, name: str) -> object:
                return getattr(real_loop, name)

        proxy_loop = _ClockProxyLoop()
        monkeypatch.setattr(asyncio, "get_running_loop", lambda: proxy_loop)

        complete_mock = AsyncMock(return_value=True)
        fail_mock = AsyncMock()
        monkeypatch.setattr(
            ingestion_service, "complete_knowledge_ingestion_job", complete_mock
        )
        monkeypatch.setattr(
            ingestion_service, "fail_knowledge_ingestion_job", fail_mock
        )

        handler_invocations = 0

        async def handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            nonlocal handler_invocations
            handler_invocations += 1
            await asyncio.sleep(5)

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.20,
            heartbeat_interval_seconds=0.05,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.LEASE_LOST
        assert handler_invocations == 0
        complete_mock.assert_not_awaited()
        fail_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heartbeat_stops_cleanly_when_job_already_completed(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        db = _FakeIngestionDatabase(now_fn=lambda: now)
        job = _make_job(status=KnowledgeIngestionJobStatus.PENDING)
        db.jobs[job.id] = job

        async def fake_renew(**_kwargs: object) -> bool:
            # Simulate atomic completion occurring concurrently before renewal.
            db.jobs[job.id].status = KnowledgeIngestionJobStatus.COMPLETED.value
            db.jobs[job.id].completed_at = now
            db.jobs[job.id].lease_token = None
            db.jobs[job.id].lease_expires_at = None
            return False

        monkeypatch.setattr(
            ingestion_service, "renew_knowledge_ingestion_lease", fake_renew
        )

        # Handler waits long enough for at least one heartbeat tick, then returns.
        async def handler(_claimed: ClaimedKnowledgeIngestionJob) -> None:
            await asyncio.sleep(0.06)

        config = KnowledgeIngestionWorkerConfig(
            lease_seconds=0.20,
            heartbeat_interval_seconds=0.02,
        )
        result = await process_next_knowledge_ingestion_job(
            session_factory=db.session_factory,  # type: ignore[arg-type]
            config=config,
            handler=handler,
            now=db.now,
        )

        assert result.outcome == KnowledgeIngestionJobOutcome.COMPLETED


def test_compute_ingestion_retry_delay_seconds_bounded_jitter() -> None:
    """Retry delay must apply bounded jitter, never be immediate, and never exceed max."""
    from app.services.knowledge_ingestion_worker import (
        compute_ingestion_retry_delay_seconds,
    )

    low = compute_ingestion_retry_delay_seconds(
        attempt_count=3,
        base_backoff_seconds=10,
        max_backoff_seconds=60,
        jitter_fn=lambda: 0.0,
    )
    mid = compute_ingestion_retry_delay_seconds(
        attempt_count=3,
        base_backoff_seconds=10,
        max_backoff_seconds=60,
        jitter_fn=lambda: 0.5,
    )
    high = compute_ingestion_retry_delay_seconds(
        attempt_count=3,
        base_backoff_seconds=10,
        max_backoff_seconds=60,
        jitter_fn=lambda: 1.0,
    )

    assert 1 <= low <= mid <= high <= 60
    assert low == 20
    assert mid == 30
    assert high == 40
