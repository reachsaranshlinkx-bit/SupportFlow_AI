"""Unit tests for the archive pipeline coordinator."""

from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.services.knowledge_document_upload_archive_pipeline as pipeline
from app.services.knowledge_document_upload_archive_recovery import (
    UploadArchiveRecoveryResult,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerificationOutcome,
    UploadArchiveVerificationResult,
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriteOutcome,
    UploadArchiveWriterConfig,
    UploadArchiveWriteResult,
)
from app.services.storage import StorageBackend

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "writer_outcome",
    [
        UploadArchiveWriteOutcome.WRITTEN,
        UploadArchiveWriteOutcome.RECOVERED_EXISTING,
    ],
)
@pytest.mark.asyncio
async def test_successful_writer_targets_same_batch_for_verification(
    monkeypatch: pytest.MonkeyPatch,
    writer_outcome: UploadArchiveWriteOutcome,
) -> None:
    batch_id = uuid4()
    actor_user_id = uuid4()

    writer_result = UploadArchiveWriteResult(
        outcome=writer_outcome,
        batch_id=batch_id,
    )
    verifier_result = UploadArchiveVerificationResult(
        outcome=UploadArchiveVerificationOutcome.VERIFIED,
        batch_id=batch_id,
    )

    recovery_result = UploadArchiveRecoveryResult(
        writer_recovered_count=0,
        verifier_recovered_count=0,
        total_recovered_count=0,
        writer_batch_ids=(),
        verifier_batch_ids=(),
    )
    recovery_mock = AsyncMock(return_value=recovery_result)
    writer_mock = AsyncMock(return_value=writer_result)
    verifier_mock = AsyncMock(return_value=verifier_result)

    monkeypatch.setattr(
        pipeline,
        "reconcile_expired_archive_leases",
        recovery_mock,
    )
    monkeypatch.setattr(
        pipeline,
        "write_next_upload_archive_batch",
        writer_mock,
    )
    monkeypatch.setattr(
        pipeline,
        "verify_next_upload_archive_batch",
        verifier_mock,
    )

    session_factory = cast(async_sessionmaker[AsyncSession], object())
    storage = cast(StorageBackend, object())
    writer_config = UploadArchiveWriterConfig()
    verifier_config = UploadArchiveVerifierConfig()

    now = lambda: datetime(2026, 12, 4, tzinfo=UTC)

    result = await pipeline.run_upload_archive_pipeline_cycle(
        session_factory=session_factory,
        storage=storage,
        writer_config=writer_config,
        verifier_config=verifier_config,
        actor_user_id=actor_user_id,
        now=now,
    )

    assert result.writer_result is writer_result
    assert result.verifier_result is verifier_result
    assert result.verification_batch_id == batch_id
    assert result.recovery_result is recovery_result

    recovery_mock.assert_awaited_once()
    writer_mock.assert_awaited_once()
    verifier_mock.assert_awaited_once()

    assert writer_mock.await_args.kwargs["session_factory"] is session_factory
    assert writer_mock.await_args.kwargs["storage"] is storage
    assert writer_mock.await_args.kwargs["config"] is writer_config

    assert verifier_mock.await_args.kwargs["batch_id"] == batch_id
    assert verifier_mock.await_args.kwargs["config"] is verifier_config
    assert verifier_mock.await_args.kwargs["actor_user_id"] == actor_user_id
    assert verifier_mock.await_args.kwargs["now"] is now


@pytest.mark.parametrize(
    "writer_outcome",
    [
        UploadArchiveWriteOutcome.NO_CANDIDATE,
        UploadArchiveWriteOutcome.LEASE_LOST,
        UploadArchiveWriteOutcome.RETRYABLE_FAILURE,
        UploadArchiveWriteOutcome.MANUAL_REVIEW,
    ],
)
@pytest.mark.asyncio
async def test_other_writer_outcomes_allow_verifier_backlog_processing(
    monkeypatch: pytest.MonkeyPatch,
    writer_outcome: UploadArchiveWriteOutcome,
) -> None:
    writer_result = UploadArchiveWriteResult(
        outcome=writer_outcome,
    )
    verifier_result = UploadArchiveVerificationResult(
        outcome=UploadArchiveVerificationOutcome.NO_CANDIDATE,
    )

    recovery_mock = AsyncMock(
        return_value=UploadArchiveRecoveryResult(
            writer_recovered_count=0,
            verifier_recovered_count=0,
            total_recovered_count=0,
            writer_batch_ids=(),
            verifier_batch_ids=(),
        )
    )
    writer_mock = AsyncMock(return_value=writer_result)
    verifier_mock = AsyncMock(return_value=verifier_result)

    monkeypatch.setattr(
        pipeline,
        "reconcile_expired_archive_leases",
        recovery_mock,
    )
    monkeypatch.setattr(
        pipeline,
        "write_next_upload_archive_batch",
        writer_mock,
    )
    monkeypatch.setattr(
        pipeline,
        "verify_next_upload_archive_batch",
        verifier_mock,
    )

    await pipeline.run_upload_archive_pipeline_cycle(
        session_factory=cast(async_sessionmaker[AsyncSession], object()),
        storage=cast(StorageBackend, object()),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
    )

    verifier_mock.assert_awaited_once()
    assert verifier_mock.await_args.kwargs["batch_id"] is None


@pytest.mark.asyncio
async def test_writer_unexpected_exception_propagates_without_running_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recovery_mock = AsyncMock(
        return_value=UploadArchiveRecoveryResult(
            writer_recovered_count=0,
            verifier_recovered_count=0,
            total_recovered_count=0,
            writer_batch_ids=(),
            verifier_batch_ids=(),
        )
    )
    writer_mock = AsyncMock(side_effect=RuntimeError("unexpected writer failure"))
    verifier_mock = AsyncMock()

    monkeypatch.setattr(
        pipeline,
        "reconcile_expired_archive_leases",
        recovery_mock,
    )
    monkeypatch.setattr(
        pipeline,
        "write_next_upload_archive_batch",
        writer_mock,
    )
    monkeypatch.setattr(
        pipeline,
        "verify_next_upload_archive_batch",
        verifier_mock,
    )

    with pytest.raises(RuntimeError, match="unexpected writer failure"):
        await pipeline.run_upload_archive_pipeline_cycle(
            session_factory=cast(async_sessionmaker[AsyncSession], object()),
            storage=cast(StorageBackend, object()),
            writer_config=UploadArchiveWriterConfig(),
            verifier_config=UploadArchiveVerifierConfig(),
        )

    writer_mock.assert_awaited_once()
    verifier_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconciliation_runs_before_writer_and_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_order: list[str] = []

    async def fake_reconcile(**kwargs: object) -> UploadArchiveRecoveryResult:
        call_order.append("reconcile")
        return UploadArchiveRecoveryResult(
            writer_recovered_count=1,
            verifier_recovered_count=0,
            total_recovered_count=1,
            writer_batch_ids=(uuid4(),),
            verifier_batch_ids=(),
        )

    async def fake_write(**kwargs: object) -> UploadArchiveWriteResult:
        call_order.append("write")
        return UploadArchiveWriteResult(outcome=UploadArchiveWriteOutcome.NO_CANDIDATE)

    async def fake_verify(**kwargs: object) -> UploadArchiveVerificationResult:
        call_order.append("verify")
        return UploadArchiveVerificationResult(
            outcome=UploadArchiveVerificationOutcome.NO_CANDIDATE
        )

    monkeypatch.setattr(pipeline, "reconcile_expired_archive_leases", fake_reconcile)
    monkeypatch.setattr(pipeline, "write_next_upload_archive_batch", fake_write)
    monkeypatch.setattr(pipeline, "verify_next_upload_archive_batch", fake_verify)

    result = await pipeline.run_upload_archive_pipeline_cycle(
        session_factory=cast(async_sessionmaker[AsyncSession], object()),
        storage=cast(StorageBackend, object()),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
    )

    assert call_order == ["reconcile", "write", "verify"]
    assert result.recovery_result is not None
    assert result.recovery_result.total_recovered_count == 1
