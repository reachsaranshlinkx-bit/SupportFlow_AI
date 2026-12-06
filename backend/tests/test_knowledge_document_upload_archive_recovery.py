"""Unit tests for archive lease recovery reconciliation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.services.knowledge_document_upload_archive_recovery as recovery_service
from app.services.knowledge_document_upload_archive_recovery import (
    _validate_aware_now,
    reconcile_expired_archive_leases,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriterConfig,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("bad_batch_size", [0, -1, -10, True, False, "1", 1.5, None])
@pytest.mark.asyncio
async def test_reconcile_rejects_invalid_batch_size(bad_batch_size: object) -> None:
    with pytest.raises(ValueError, match="batch_size must be a positive integer"):
        await reconcile_expired_archive_leases(
            session_factory=cast(async_sessionmaker[AsyncSession], object()),
            writer_config=UploadArchiveWriterConfig(),
            verifier_config=UploadArchiveVerifierConfig(),
            batch_size=bad_batch_size,  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_reconcile_accepts_positive_batch_size_and_interleaves_stages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer_ids = [uuid4(), uuid4()]
    verifier_ids = [uuid4()]
    calls: list[str] = []

    async def fake_reconcile_one(**kwargs: object) -> object:
        stage = str(kwargs["stage"])
        calls.append(stage)
        if stage == "writer" and writer_ids:
            return writer_ids.pop(0)
        if stage == "verifier" and verifier_ids:
            return verifier_ids.pop(0)
        return None

    monkeypatch.setattr(recovery_service, "_reconcile_one_batch", fake_reconcile_one)

    result = await reconcile_expired_archive_leases(
        session_factory=cast(async_sessionmaker[AsyncSession], object()),
        writer_config=UploadArchiveWriterConfig(),
        verifier_config=UploadArchiveVerifierConfig(),
        batch_size=2,
    )

    assert calls == ["writer", "verifier"]
    assert result.writer_recovered_count == 1
    assert result.verifier_recovered_count == 1
    assert result.total_recovered_count == 2


def test_validate_aware_now_rejects_naive_and_none() -> None:
    with pytest.raises(RuntimeError, match="Unable to determine"):
        _validate_aware_now(None)

    with pytest.raises(ValueError, match="timezone-aware"):
        _validate_aware_now(datetime(2026, 12, 3, 12, 0, 0))


def test_validate_aware_now_accepts_timezone_aware_datetimes() -> None:
    utc_dt = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
    offset_dt = datetime(
        2026, 12, 3, 17, 30, 0, tzinfo=timezone(timedelta(hours=5, minutes=30))
    )

    assert _validate_aware_now(utc_dt) == utc_dt
    assert _validate_aware_now(offset_dt) == offset_dt


@pytest.mark.asyncio
async def test_reconcile_one_batch_rejects_naive_now_clock() -> None:
    class _FakeSessionContext:
        async def __aenter__(self) -> object:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        def begin(self) -> _FakeSessionContext:
            return self

        scalar = AsyncMock()

    with pytest.raises(ValueError, match="timezone-aware"):
        await reconcile_expired_archive_leases(
            session_factory=cast(
                async_sessionmaker[AsyncSession],
                lambda: _FakeSessionContext(),
            ),
            writer_config=UploadArchiveWriterConfig(),
            verifier_config=UploadArchiveVerifierConfig(),
            batch_size=1,
            now=lambda: datetime(2026, 12, 3, 12, 0, 0),
        )
