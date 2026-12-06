"""Unit tests for the knowledge upload archive worker."""

import asyncio
import json
import logging
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.workers.knowledge_upload_archive_worker as worker
from app.core.logging_config import StructuredJsonFormatter
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    UploadArchiveBatchCreationResult,
)
from app.services.knowledge_document_upload_archive_pipeline import (
    UploadArchivePipelineCycleResult,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriterConfig,
)
from app.services.storage import StorageBackend
from app.workers.health_state import WorkerHealthReporter
from app.workers.knowledge_upload_archive_worker import (
    UploadArchiveWorkerCycleResult,
)

pytestmark = pytest.mark.unit


def _fake_session_factory() -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], object())


def _fake_storage() -> StorageBackend:
    return cast(StorageBackend, object())


def _fake_worker_cycle_result() -> UploadArchiveWorkerCycleResult:
    """Build a valid result for worker-loop tests."""

    return cast(
        UploadArchiveWorkerCycleResult,
        SimpleNamespace(
            created_batch=None,
            pipeline_result=SimpleNamespace(
                writer_result=SimpleNamespace(outcome="no_candidate"),
                verifier_result=SimpleNamespace(outcome="no_candidate"),
                verification_batch_id=None,
            ),
        ),
    )


@pytest.mark.asyncio
async def test_worker_creates_batch_before_running_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    batch_result = cast(UploadArchiveBatchCreationResult, object())
    pipeline_result = cast(UploadArchivePipelineCycleResult, object())

    async def fake_create_batch(**kwargs: object) -> UploadArchiveBatchCreationResult:
        calls.append("create_batch")
        return batch_result

    async def fake_run_pipeline(**kwargs: object) -> UploadArchivePipelineCycleResult:
        calls.append("run_pipeline")
        return pipeline_result

    monkeypatch.setattr(
        worker,
        "create_upload_archive_batch",
        fake_create_batch,
    )
    monkeypatch.setattr(
        worker,
        "run_upload_archive_pipeline_cycle",
        fake_run_pipeline,
    )

    selection_config = UploadArchiveSelectionConfig(
        enabled=True,
        retention_days=30,
        batch_size=50,
    )
    writer_config = UploadArchiveWriterConfig()
    verifier_config = UploadArchiveVerifierConfig()

    result = await worker.run_upload_archive_worker_once(
        session_factory=_fake_session_factory(),
        storage=_fake_storage(),
        selection_config=selection_config,
        writer_config=writer_config,
        verifier_config=verifier_config,
    )

    assert calls == ["create_batch", "run_pipeline"]
    assert result.created_batch is batch_result
    assert result.pipeline_result is pipeline_result


@pytest.mark.asyncio
async def test_pipeline_runs_when_new_batch_selection_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_batch_mock = AsyncMock(return_value=None)
    pipeline_result = cast(UploadArchivePipelineCycleResult, object())
    pipeline_mock = AsyncMock(return_value=pipeline_result)

    monkeypatch.setattr(
        worker,
        "create_upload_archive_batch",
        create_batch_mock,
    )
    monkeypatch.setattr(
        worker,
        "run_upload_archive_pipeline_cycle",
        pipeline_mock,
    )

    result = await worker.run_upload_archive_worker_once(
        session_factory=_fake_session_factory(),
        storage=_fake_storage(),
        selection_config=UploadArchiveSelectionConfig(enabled=False),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
    )

    assert result.created_batch is None
    assert result.pipeline_result is pipeline_result
    create_batch_mock.assert_awaited_once()
    pipeline_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_worker_loop_continues_after_a_failed_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_event = asyncio.Event()
    call_count = 0

    async def fake_run_once(
        **kwargs: object,
    ) -> UploadArchiveWorkerCycleResult:
        nonlocal call_count
        call_count += 1

        if call_count == 1:
            raise RuntimeError("simulated temporary failure")

        stop_event.set()
        return _fake_worker_cycle_result()

    monkeypatch.setattr(
        worker,
        "run_upload_archive_worker_once",
        fake_run_once,
    )

    await worker.run_upload_archive_worker_loop(
        session_factory=_fake_session_factory(),
        storage=_fake_storage(),
        selection_config=UploadArchiveSelectionConfig(enabled=False),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
        poll_interval_seconds=0.001,
        stop_event=stop_event,
    )

    assert call_count == 2


@pytest.mark.asyncio
async def test_worker_loop_rejects_invalid_poll_interval() -> None:
    with pytest.raises(ValueError, match="positive finite number"):
        await worker.run_upload_archive_worker_loop(
            session_factory=_fake_session_factory(),
            storage=_fake_storage(),
            selection_config=UploadArchiveSelectionConfig(enabled=False),
            writer_config=UploadArchiveWriterConfig(),
            verifier_config=UploadArchiveVerifierConfig(),
            poll_interval_seconds=0,
        )


@pytest.mark.asyncio
async def test_worker_loop_stops_after_shutdown_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop_event = asyncio.Event()
    call_count = 0

    async def fake_run_once(
        **kwargs: object,
    ) -> UploadArchiveWorkerCycleResult:
        nonlocal call_count
        call_count += 1

        # Simulate a shutdown request after the current cycle.
        stop_event.set()
        return _fake_worker_cycle_result()

    monkeypatch.setattr(
        worker,
        "run_upload_archive_worker_once",
        fake_run_once,
    )

    await worker.run_upload_archive_worker_loop(
        session_factory=_fake_session_factory(),
        storage=_fake_storage(),
        selection_config=UploadArchiveSelectionConfig(enabled=False),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
        poll_interval_seconds=60,
        stop_event=stop_event,
    )

    assert call_count == 1
    assert stop_event.is_set()


@pytest.mark.asyncio
async def test_worker_loop_propagates_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cycle_started = asyncio.Event()
    never_finish = asyncio.Event()

    async def fake_run_once(**kwargs: object) -> object:
        cycle_started.set()
        await never_finish.wait()
        return object()

    monkeypatch.setattr(
        worker,
        "run_upload_archive_worker_once",
        fake_run_once,
    )

    task = asyncio.create_task(
        worker.run_upload_archive_worker_loop(
            session_factory=_fake_session_factory(),
            storage=_fake_storage(),
            selection_config=UploadArchiveSelectionConfig(enabled=False),
            writer_config=UploadArchiveWriterConfig(),
            verifier_config=UploadArchiveVerifierConfig(),
            poll_interval_seconds=60,
        )
    )

    try:
        await asyncio.wait_for(
            cycle_started.wait(),
            timeout=2,
        )

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert task.cancelled()

    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def test_log_cycle_result_includes_operational_context(
    caplog: pytest.LogCaptureFixture,
) -> None:
    batch_id = uuid4()
    verification_batch_id = uuid4()

    result = worker.UploadArchiveWorkerCycleResult(
        created_batch=cast(
            UploadArchiveBatchCreationResult,
            SimpleNamespace(batch_id=batch_id),
        ),
        pipeline_result=cast(
            UploadArchivePipelineCycleResult,
            SimpleNamespace(
                writer_result=SimpleNamespace(outcome="written"),
                verifier_result=SimpleNamespace(outcome="verified"),
                verification_batch_id=verification_batch_id,
            ),
        ),
    )

    with caplog.at_level(logging.INFO, logger=worker.logger.name):
        worker._log_cycle_result(result)

    assert len(caplog.records) == 1

    message = caplog.records[0].getMessage()

    assert "archive_batch_created=True" in message
    assert f"archive_batch_id={batch_id}" in message
    assert "archive_writer_outcome=written" in message
    assert "archive_verifier_outcome=verified" in message
    assert f"verification_batch_id={verification_batch_id}" in message


def test_log_cycle_result_emits_structured_json_with_recovery_and_error_codes() -> None:
    import io

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())

    previous_handlers = list(worker.logger.handlers)
    previous_propagate = worker.logger.propagate
    previous_level = worker.logger.level
    worker.logger.handlers = [handler]
    worker.logger.propagate = False
    worker.logger.setLevel(logging.INFO)

    try:
        batch_id = uuid4()
        result = worker.UploadArchiveWorkerCycleResult(
            created_batch=None,
            pipeline_result=cast(
                UploadArchivePipelineCycleResult,
                SimpleNamespace(
                    recovery_result=SimpleNamespace(
                        writer_recovered_count=1,
                        verifier_recovered_count=2,
                        total_recovered_count=3,
                    ),
                    writer_result=SimpleNamespace(
                        outcome="manual_review",
                        batch_id=batch_id,
                        error_code="ArchiveObjectConflict",
                    ),
                    verifier_result=SimpleNamespace(
                        outcome="retryable_failure",
                        batch_id=None,
                        error_code="StorageOperationError",
                    ),
                    verification_batch_id=None,
                ),
            ),
        )

        worker._log_cycle_result(result)
    finally:
        worker.logger.handlers = previous_handlers
        worker.logger.propagate = previous_propagate
        worker.logger.setLevel(previous_level)

    parsed = json.loads(stream.getvalue().strip())
    assert parsed["level"] == "WARNING"
    assert parsed["archive_writer_outcome"] == "manual_review"
    assert parsed["archive_verifier_outcome"] == "retryable_failure"
    assert parsed["archive_writer_batch_id"] == str(batch_id)
    assert parsed["writer_recovered_count"] == 1
    assert parsed["verifier_recovered_count"] == 2
    assert parsed["total_recovered_count"] == 3
    assert parsed["writer_error_code"] == "ArchiveObjectConflict"
    assert parsed["verifier_error_code"] == "StorageOperationError"


@pytest.mark.asyncio
async def test_worker_updates_health_after_successful_cycle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    stop_event = asyncio.Event()
    health_path = tmp_path / "worker-health.json"

    async def fake_run_once(**kwargs: object) -> object:
        stop_event.set()
        return _fake_worker_cycle_result()

    monkeypatch.setattr(worker, "run_upload_archive_worker_once", fake_run_once)
    monkeypatch.setattr(worker, "_log_cycle_result", lambda result: None)

    reporter = WorkerHealthReporter(path=health_path)

    await worker.run_upload_archive_worker_loop(
        session_factory=_fake_session_factory(),
        storage=_fake_storage(),
        selection_config=UploadArchiveSelectionConfig(enabled=False),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
        stop_event=stop_event,
        health_reporter=reporter,
        heartbeat_interval_seconds=0.01,
    )

    state = json.loads(health_path.read_text(encoding="utf-8"))

    assert state["status"] == "stopping"
    assert state["cycle_in_progress"] is False
    assert state["last_cycle_completed_at"] is not None
    assert state["last_successful_cycle_at"] is not None
    assert state["consecutive_cycle_exceptions"] == 0


@pytest.mark.asyncio
async def test_worker_records_failed_cycle_in_health_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    stop_event = asyncio.Event()
    health_path = tmp_path / "worker-health.json"

    async def fake_run_once(**kwargs: object) -> object:
        stop_event.set()
        raise RuntimeError("simulated archive failure")

    monkeypatch.setattr(worker, "run_upload_archive_worker_once", fake_run_once)

    reporter = WorkerHealthReporter(path=health_path)

    await worker.run_upload_archive_worker_loop(
        session_factory=_fake_session_factory(),
        storage=_fake_storage(),
        selection_config=UploadArchiveSelectionConfig(enabled=False),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
        stop_event=stop_event,
        health_reporter=reporter,
        heartbeat_interval_seconds=0.01,
    )

    state = json.loads(health_path.read_text(encoding="utf-8"))

    assert state["status"] == "stopping"
    assert state["cycle_in_progress"] is False
    assert state["last_cycle_completed_at"] is not None
    assert state["last_successful_cycle_at"] is None
    assert state["last_cycle_exception_at"] is not None
    assert state["consecutive_cycle_exceptions"] == 1


@pytest.mark.asyncio
async def test_heartbeat_continues_during_processing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    stop_event = asyncio.Event()
    cycle_started = asyncio.Event()
    release_cycle = asyncio.Event()

    health_path = tmp_path / "worker-health.json"

    async def fake_run_once(**kwargs: object) -> object:
        cycle_started.set()
        await release_cycle.wait()
        stop_event.set()
        return _fake_worker_cycle_result()

    monkeypatch.setattr(worker, "run_upload_archive_worker_once", fake_run_once)
    monkeypatch.setattr(worker, "_log_cycle_result", lambda result: None)

    reporter = WorkerHealthReporter(path=health_path)

    task = asyncio.create_task(
        worker.run_upload_archive_worker_loop(
            session_factory=_fake_session_factory(),
            storage=_fake_storage(),
            selection_config=UploadArchiveSelectionConfig(enabled=False),
            writer_config=UploadArchiveWriterConfig(),
            verifier_config=UploadArchiveVerifierConfig(),
            stop_event=stop_event,
            health_reporter=reporter,
            heartbeat_interval_seconds=0.01,
        )
    )

    try:
        await asyncio.wait_for(cycle_started.wait(), timeout=2)

        initial_state = json.loads(health_path.read_text(encoding="utf-8"))

        await asyncio.sleep(0.05)

        heartbeat_state = json.loads(health_path.read_text(encoding="utf-8"))

        assert heartbeat_state["heartbeat_at"] > initial_state["heartbeat_at"]

    finally:
        release_cycle.set()

        await asyncio.wait_for(task, timeout=2)

    final_state = json.loads(health_path.read_text(encoding="utf-8"))

    assert final_state["status"] == "stopping"
    assert final_state["cycle_in_progress"] is False
