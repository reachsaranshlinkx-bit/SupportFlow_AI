"""Unit tests for the operator-controlled archive restoration CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli import restore_knowledge_upload_archives as cli
from app.core.config import Settings
from app.services.knowledge_document_upload_archive_restoration_service import (
    UploadArchiveRestorationOutcome,
    UploadArchiveRestorationResult,
)
from app.services.storage.base import StorageBackend

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


def _make_settings(*, restoration_enabled: bool = False) -> Settings:
    return cast(
        Settings,
        SimpleNamespace(
            DEBUG=False,
            UPLOAD_ARCHIVE_RESTORATION_ENABLED=restoration_enabled,
            UPLOAD_ARCHIVE_MAX_BYTES=50 * 1024 * 1024,
            DOCUMENT_STORAGE_BACKEND="local",
        ),
    )


def test_default_invocation_is_read_only_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_id = uuid4()
    called: list[str] = []

    async def fake_preview(**kwargs: Any) -> UploadArchiveRestorationResult:
        called.append("preview")
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.DRY_RUN_READY,
            batch_id=batch_id,
            status="purged",
            total_item_count=2,
            restored_count=2,
            already_restored_count=0,
            actor_references_cleared_count=1,
        )

    async def forbidden_execute(**kwargs: Any) -> UploadArchiveRestorationResult:
        raise AssertionError("restore_purged_archive_batch must not run in dry-run.")

    monkeypatch.setattr(cli, "preview_purged_archive_batch_restoration", fake_preview)
    monkeypatch.setattr(cli, "restore_purged_archive_batch", forbidden_execute)

    exit_code = cli.main(
        ["--batch-id", str(batch_id)],
        settings_obj=_make_settings(restoration_enabled=False),
        session_factory=cast(async_sessionmaker[AsyncSession], SimpleNamespace()),
        storage=cast(StorageBackend, SimpleNamespace()),
        dispose_engine=False,
    )

    assert exit_code == cli.EXIT_OK
    assert called == ["preview"]
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "mode": "dry_run",
        "outcome": "dry_run_ready",
        "batch_id": str(batch_id),
        "status": "purged",
        "total_item_count": 2,
        "restored_count": 2,
        "already_restored_count": 0,
        "actor_references_cleared_count": 1,
        "error_code": None,
        "restored_at": None,
    }


def test_execute_blocked_when_feature_flag_disabled(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_id = uuid4()

    async def forbidden_execute(**kwargs: Any) -> UploadArchiveRestorationResult:
        raise AssertionError("Execution must be blocked when setting is false.")

    monkeypatch.setattr(cli, "restore_purged_archive_batch", forbidden_execute)

    exit_code = cli.main(
        [
            "--batch-id",
            str(batch_id),
            "--execute",
            "--confirm-batch-id",
            str(batch_id),
        ],
        settings_obj=_make_settings(restoration_enabled=False),
        session_factory=cast(async_sessionmaker[AsyncSession], SimpleNamespace()),
        storage=cast(StorageBackend, SimpleNamespace()),
        dispose_engine=False,
    )

    assert exit_code == cli.EXIT_EXECUTION_BLOCKED
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "execute"
    assert payload["outcome"] == "execution_blocked"
    assert payload["error_code"] == "ArchiveRestorationDisabled"


def test_execute_requires_confirmation_and_exact_uuid_match() -> None:
    batch_id = uuid4()
    other_id = uuid4()

    assert (
        cli.main(
            ["--batch-id", str(batch_id), "--execute"],
            settings_obj=_make_settings(restoration_enabled=True),
            dispose_engine=False,
        )
        == cli.EXIT_INVALID_ARGS
    )

    assert (
        cli.main(
            [
                "--batch-id",
                str(batch_id),
                "--execute",
                "--confirm-batch-id",
                str(other_id),
            ],
            settings_obj=_make_settings(restoration_enabled=True),
            dispose_engine=False,
        )
        == cli.EXIT_INVALID_ARGS
    )

    assert (
        cli.main(
            ["--batch-id", str(batch_id), "--confirm-batch-id", str(batch_id)],
            settings_obj=_make_settings(restoration_enabled=True),
            dispose_engine=False,
        )
        == cli.EXIT_INVALID_ARGS
    )


def test_invalid_uuids_rejected() -> None:
    batch_id = uuid4()
    assert (
        cli.main(["--batch-id", "not-a-uuid"], dispose_engine=False)
        == cli.EXIT_INVALID_ARGS
    )
    assert (
        cli.main(
            ["--batch-id", str(batch_id), "--actor-user-id", "bad-actor-uuid"],
            dispose_engine=False,
        )
        == cli.EXIT_INVALID_ARGS
    )


@pytest.mark.parametrize(
    ("outcome", "error_code"),
    [
        (UploadArchiveRestorationOutcome.INELIGIBLE_STATUS, "ArchiveBatchNotPurged"),
        (
            UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
            "ArchiveChecksumMismatch",
        ),
        (UploadArchiveRestorationOutcome.STORAGE_ERROR, "ObjectNotFoundError"),
        (
            UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR,
            "MissingWorkspaceReference",
        ),
        (UploadArchiveRestorationOutcome.CONFLICT, "StorageKeyConflict"),
    ],
)
def test_failure_outcomes_return_nonzero_and_safe_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: UploadArchiveRestorationOutcome,
    error_code: str,
) -> None:
    batch_id = uuid4()

    async def fake_execute(**kwargs: Any) -> UploadArchiveRestorationResult:
        return UploadArchiveRestorationResult(
            outcome=outcome,
            batch_id=batch_id,
            status="purged",
            total_item_count=1,
            error_code=error_code,
        )

    monkeypatch.setattr(cli, "restore_purged_archive_batch", fake_execute)

    exit_code = cli.main(
        [
            "--batch-id",
            str(batch_id),
            "--execute",
            "--confirm-batch-id",
            str(batch_id),
        ],
        settings_obj=_make_settings(restoration_enabled=True),
        session_factory=cast(async_sessionmaker[AsyncSession], SimpleNamespace()),
        storage=cast(StorageBackend, SimpleNamespace()),
        dispose_engine=False,
    )

    assert exit_code == cli.EXIT_RESTORATION_FAILED
    raw_out = capsys.readouterr().out
    payload = json.loads(raw_out)
    assert payload["outcome"] == outcome.value
    assert payload["error_code"] == error_code
    assert "archive_key" not in raw_out
    assert "storage_key" not in raw_out


def test_execute_success_passes_actor_user_id_and_returns_ok(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_id = uuid4()
    actor_id = uuid4()
    captured: dict[str, Any] = {}

    async def fake_execute(**kwargs: Any) -> UploadArchiveRestorationResult:
        captured.update(kwargs)
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.RESTORED,
            batch_id=batch_id,
            status="purged",
            total_item_count=1,
            restored_count=1,
            already_restored_count=0,
            actor_references_cleared_count=0,
            restored_at=FIXED_NOW,
        )

    monkeypatch.setattr(cli, "restore_purged_archive_batch", fake_execute)

    exit_code = cli.main(
        [
            "--batch-id",
            str(batch_id),
            "--execute",
            "--confirm-batch-id",
            str(batch_id),
            "--actor-user-id",
            str(actor_id),
        ],
        settings_obj=_make_settings(restoration_enabled=True),
        session_factory=cast(async_sessionmaker[AsyncSession], SimpleNamespace()),
        storage=cast(StorageBackend, SimpleNamespace()),
        dispose_engine=False,
    )

    assert exit_code == cli.EXIT_OK
    assert captured["actor_user_id"] == actor_id
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "execute"
    assert payload["outcome"] == "restored"
    assert payload["restored_count"] == 1
    assert payload["restored_at"] == FIXED_NOW.isoformat()
