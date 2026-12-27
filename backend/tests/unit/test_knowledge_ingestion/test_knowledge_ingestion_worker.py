"""Unit tests for knowledge ingestion worker orchestration, health, and config."""

from __future__ import annotations

import asyncio
import json
import signal
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.workers.knowledge_ingestion_worker as worker
from app.core.config import Settings
from app.services.knowledge_ingestion_worker import (
    ClaimedKnowledgeIngestionJob,
    KnowledgeIngestionJobExecutionResult,
    KnowledgeIngestionJobOutcome,
    KnowledgeIngestionRecoveryResult,
    KnowledgeIngestionWorkerConfig,
    KnowledgeIngestionWorkerCycleResult,
)
from app.workers.health_state import WorkerHealthReporter
from app.workers.knowledge_ingestion_health_check import (
    evaluate_knowledge_ingestion_worker_health,
)

pytestmark = pytest.mark.unit


def _fake_session_factory() -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], object())


def _idle_cycle_result() -> KnowledgeIngestionWorkerCycleResult:
    return KnowledgeIngestionWorkerCycleResult(
        recovery_result=KnowledgeIngestionRecoveryResult(
            recovered_count=0,
            retried_count=0,
            dead_lettered_count=0,
            recovered_job_ids=(),
        ),
        execution_result=KnowledgeIngestionJobExecutionResult(
            outcome=KnowledgeIngestionJobOutcome.NO_CANDIDATE,
        ),
    )


class TestKnowledgeIngestionWorkerOrchestration:
    @pytest.mark.asyncio
    async def test_run_once_recovers_before_processing_with_injected_handler(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[str] = []
        recovery_result = KnowledgeIngestionRecoveryResult(0, 0, 0, ())
        execution_result = KnowledgeIngestionJobExecutionResult(
            outcome=KnowledgeIngestionJobOutcome.COMPLETED,
            job_id=uuid4(),
        )

        async def fake_recover(**kwargs: object) -> KnowledgeIngestionRecoveryResult:
            calls.append("recover")
            return recovery_result

        async def fake_process(
            **kwargs: object,
        ) -> KnowledgeIngestionJobExecutionResult:
            calls.append("process")
            return execution_result

        async def fake_handler(_job: ClaimedKnowledgeIngestionJob) -> None:
            return None

        monkeypatch.setattr(
            worker, "recover_expired_knowledge_ingestion_jobs", fake_recover
        )
        monkeypatch.setattr(
            worker, "process_next_knowledge_ingestion_job", fake_process
        )

        result = await worker.run_knowledge_ingestion_worker_once(
            session_factory=_fake_session_factory(),
            config=KnowledgeIngestionWorkerConfig(),
            handler=fake_handler,
        )

        assert calls == ["recover", "process"]
        assert result.recovery_result is recovery_result
        assert result.execution_result is execution_result

    @pytest.mark.asyncio
    async def test_worker_loop_continues_after_cycle_error_and_stops_gracefully(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        stop_event = asyncio.Event()
        health_path = tmp_path / "ingestion-health.json"
        reporter = WorkerHealthReporter(path=health_path)
        calls = 0

        async def fake_run_once(
            **kwargs: object,
        ) -> KnowledgeIngestionWorkerCycleResult:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("transient database outage")
            stop_event.set()
            return _idle_cycle_result()

        async def fake_handler(_job: ClaimedKnowledgeIngestionJob) -> None:
            return None

        monkeypatch.setattr(
            worker, "run_knowledge_ingestion_worker_once", fake_run_once
        )

        await worker.run_knowledge_ingestion_worker_loop(
            session_factory=_fake_session_factory(),
            config=KnowledgeIngestionWorkerConfig(),
            handler=fake_handler,
            poll_interval_seconds=0.01,
            stop_event=stop_event,
            health_reporter=reporter,
            heartbeat_interval_seconds=0.01,
        )

        assert calls == 2
        snapshot = json.loads(health_path.read_text(encoding="utf-8"))
        assert snapshot["status"] == "stopping"
        assert snapshot["consecutive_cycle_exceptions"] == 0

    @pytest.mark.asyncio
    async def test_worker_loop_propagates_cancellation_and_stops_health_reporter(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        health_path = tmp_path / "ingestion-health.json"
        reporter = WorkerHealthReporter(path=health_path)

        async def cancelling_run_once(
            **kwargs: object,
        ) -> KnowledgeIngestionWorkerCycleResult:
            raise asyncio.CancelledError

        async def fake_handler(_job: ClaimedKnowledgeIngestionJob) -> None:
            return None

        monkeypatch.setattr(
            worker, "run_knowledge_ingestion_worker_once", cancelling_run_once
        )

        with pytest.raises(asyncio.CancelledError):
            await worker.run_knowledge_ingestion_worker_loop(
                session_factory=_fake_session_factory(),
                config=KnowledgeIngestionWorkerConfig(),
                handler=fake_handler,
                poll_interval_seconds=0.01,
                health_reporter=reporter,
                heartbeat_interval_seconds=0.01,
            )

        snapshot = json.loads(health_path.read_text(encoding="utf-8"))
        assert snapshot["status"] == "stopping"

    @pytest.mark.asyncio
    async def test_production_entrypoint_requires_openai_api_key_when_no_handler(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dispose_mock = AsyncMock()
        monkeypatch.setattr(worker, "engine", SimpleNamespace(dispose=dispose_mock))
        monkeypatch.setattr(worker.settings, "OPENAI_API_KEY", None)

        with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
            await worker.run_knowledge_ingestion_worker_process()

        dispose_mock.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_process_registers_sigint_and_sigterm_and_restores_them(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dispose_mock = AsyncMock()
        monkeypatch.setattr(worker, "engine", SimpleNamespace(dispose=dispose_mock))
        registered: dict[int, object] = {}
        orig_sigint = signal.getsignal(signal.SIGINT)

        async def fake_loop(**kwargs: object) -> None:
            registered["handler"] = signal.getsignal(signal.SIGINT)
            stop_event = cast(asyncio.Event, kwargs["stop_event"])
            stop_event.set()

        async def fake_handler(_job: ClaimedKnowledgeIngestionJob) -> None:
            return None

        monkeypatch.setattr(worker, "run_knowledge_ingestion_worker_loop", fake_loop)

        await worker.run_knowledge_ingestion_worker_process(handler=fake_handler)

        assert registered["handler"] is not orig_sigint
        assert signal.getsignal(signal.SIGINT) is orig_sigint
        dispose_mock.assert_awaited_once()


class TestKnowledgeIngestionHealthAndConfig:
    def test_ingestion_health_file_is_isolated_from_archive_health_file(self) -> None:
        assert (
            str(worker.DEFAULT_INGESTION_HEALTH_FILE)
            == "/tmp/supportflow-knowledge-ingestion-worker-health.json"
        )

    def test_evaluate_ingestion_worker_health(self, tmp_path: Path) -> None:
        now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        path = tmp_path / "ingestion-health.json"
        reporter = WorkerHealthReporter(path=path, clock=lambda: now)
        reporter.start()

        healthy = evaluate_knowledge_ingestion_worker_health(path, now=now)
        assert healthy.healthy is True

        stale = evaluate_knowledge_ingestion_worker_health(
            path,
            now=now + timedelta(seconds=60),
            stale_after_seconds=45,
        )
        assert stale.healthy is False
        assert stale.reason == "heartbeat_stale"

    def test_settings_defaults_and_validation_reject_invalid_values(self) -> None:
        cfg = Settings(_env_file=None)
        assert cfg.KNOWLEDGE_INGESTION_WORKER_POLL_INTERVAL_SECONDS == 30
        assert cfg.KNOWLEDGE_INGESTION_LEASE_SECONDS == 120
        assert cfg.KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS == 30
        assert cfg.KNOWLEDGE_INGESTION_MAX_ATTEMPTS == 5
        assert cfg.KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS == 30
        assert cfg.KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS == 1800
        assert cfg.KNOWLEDGE_INGESTION_RECOVERY_BATCH_SIZE == 50

        with pytest.raises(ValidationError):
            Settings(_env_file=None, KNOWLEDGE_INGESTION_LEASE_SECONDS=True)

        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                KNOWLEDGE_INGESTION_LEASE_SECONDS=30,
                KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS=30,
            )

        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS=60,
                KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS=30,
            )
