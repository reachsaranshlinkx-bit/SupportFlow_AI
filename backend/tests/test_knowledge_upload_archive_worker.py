"""Unit tests for the knowledge upload archive worker."""

import asyncio
import logging
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.workers.knowledge_upload_archive_worker as worker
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

pytestmark = pytest.mark.unit


def _fake_session_factory() -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], object())


def _fake_storage() -> StorageBackend:
    return cast(StorageBackend, object())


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

    async def fake_run_once(**kwargs: object) -> object:
        nonlocal call_count
        call_count += 1

        if call_count == 1:
            raise RuntimeError("simulated temporary failure")

        stop_event.set()
        return object()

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

    async def fake_run_once(**kwargs: object) -> object:
        nonlocal call_count
        call_count += 1

        # Simulate a shutdown request after the current cycle.
        stop_event.set()
        return object()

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
