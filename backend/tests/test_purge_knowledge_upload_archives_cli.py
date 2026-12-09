"""Unit tests for the operator-controlled upload archive purge CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.cli import purge_knowledge_upload_archives as cli
from app.core.config import Settings
from app.services.knowledge_document_upload_archive_purge import (
    UploadArchivePurgeCandidate,
    UploadArchivePurgeOutcome,
    UploadArchivePurgePreview,
    UploadArchivePurgeResult,
)

BATCH_ID = UUID("11111111-1111-4111-8111-111111111111")
ACTOR_ID = UUID("22222222-2222-4222-8222-222222222222")
VERIFIED_AT = datetime(2026, 1, 1, tzinfo=UTC)


def make_settings(
    *,
    enabled: bool = False,
    retention_days: int | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        UPLOAD_ARCHIVE_PURGE_ENABLED=enabled,
        UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS=retention_days,
        UPLOAD_ARCHIVE_PURGE_BATCH_SIZE=100,
    )


def parse_args(*values: str):
    return cli.build_arg_parser().parse_args(list(values))


def make_preview() -> UploadArchivePurgePreview:
    candidate = UploadArchivePurgeCandidate(
        batch_id=BATCH_ID,
        archive_key="private/internal/archive-key.jsonl",
        verified_at=VERIFIED_AT,
        item_count=3,
        completed_item_count=2,
        cleaned_item_count=1,
        age_days=120,
    )
    return UploadArchivePurgePreview(
        enabled=True,
        retention_days=90,
        cutoff_at=datetime(2026, 4, 1, tzinfo=UTC),
        batch_size=100,
        returned_count=1,
        has_more=False,
        items=(candidate,),
    )


def test_default_arguments_select_preview_mode():
    args = parse_args()

    batch_id, execute, actor_user_id = cli.validate_args(args)

    assert batch_id is None
    assert execute is False
    assert actor_user_id is None


def test_preview_rejects_batch_id_without_execute():
    args = parse_args("--batch-id", str(BATCH_ID))

    with pytest.raises(cli.InvalidPurgeCLIArgumentsError):
        cli.validate_args(args)


def test_execute_requires_batch_id():
    args = parse_args(
        "--execute",
        "--confirm-batch-id",
        str(BATCH_ID),
        "--actor-user-id",
        str(ACTOR_ID),
    )

    with pytest.raises(cli.InvalidPurgeCLIArgumentsError):
        cli.validate_args(args)


def test_execute_requires_matching_confirmation():
    args = parse_args(
        "--execute",
        "--batch-id",
        str(BATCH_ID),
        "--confirm-batch-id",
        "33333333-3333-4333-8333-333333333333",
        "--actor-user-id",
        str(ACTOR_ID),
    )

    with pytest.raises(cli.InvalidPurgeCLIArgumentsError):
        cli.validate_args(args)


def test_execute_requires_actor_user_id():
    args = parse_args(
        "--execute",
        "--batch-id",
        str(BATCH_ID),
        "--confirm-batch-id",
        str(BATCH_ID),
    )

    with pytest.raises(cli.InvalidPurgeCLIArgumentsError):
        cli.validate_args(args)


def test_execute_rejects_retention_override():
    args = parse_args(
        "--execute",
        "--batch-id",
        str(BATCH_ID),
        "--confirm-batch-id",
        str(BATCH_ID),
        "--actor-user-id",
        str(ACTOR_ID),
        "--retention-days",
        "90",
    )

    with pytest.raises(cli.InvalidPurgeCLIArgumentsError):
        cli.validate_args(args)


def test_preview_rejects_invalid_batch_uuid():
    args = parse_args("--batch-id", "not-a-uuid")

    with pytest.raises(cli.InvalidPurgeCLIArgumentsError):
        cli.validate_args(args)


def test_preview_serialization_does_not_expose_archive_key():
    payload = cli.serialize_preview(
        make_preview(),
        execution_enabled=False,
    )

    serialized = json.dumps(payload)

    assert payload["mode"] == "preview"
    assert payload["execution_enabled"] is False
    assert payload["returned_count"] == 1
    assert payload["items"][0]["batch_id"] == str(BATCH_ID)
    assert "private/internal/archive-key.jsonl" not in serialized
    assert "archive_key" not in serialized
    assert "snapshot" not in serialized


def test_purge_result_serialization_contains_safe_fields():
    result = UploadArchivePurgeResult(
        outcome=UploadArchivePurgeOutcome.PURGED,
        batch_id=BATCH_ID,
        status="purged",
        total_item_count=3,
        purged_count=3,
        error_code=None,
        purged_at=VERIFIED_AT,
    )

    payload = cli.serialize_purge_result(result)

    assert payload["outcome"] == "purged"
    assert payload["batch_id"] == str(BATCH_ID)
    assert payload["purged_count"] == 3
    assert "archive_key" not in payload


def test_main_blocks_execution_when_feature_flag_is_disabled(
    monkeypatch,
    capsys,
):
    def unexpected_database_call(*args, **kwargs):
        raise AssertionError("Database execution must not be attempted.")

    monkeypatch.setattr(cli.asyncio, "run", unexpected_database_call)

    exit_code = cli.main(
        [
            "--execute",
            "--batch-id",
            str(BATCH_ID),
            "--confirm-batch-id",
            str(BATCH_ID),
            "--actor-user-id",
            str(ACTOR_ID),
        ],
        settings_obj=make_settings(enabled=False),
        dispose_engine=False,
    )

    payload = json.loads(capsys.readouterr().out)

    assert exit_code == cli.EXIT_EXECUTION_BLOCKED
    assert payload["error_code"] == "ArchivePurgeDisabled"


def test_main_preview_works_when_execution_is_disabled(
    monkeypatch,
    capsys,
):
    preview = make_preview()
    captured = {}

    async def fake_run_purge_command(**kwargs):
        captured.update(kwargs)
        return preview

    monkeypatch.setattr(cli, "run_purge_command", fake_run_purge_command)

    exit_code = cli.main(
        ["--retention-days", "90"],
        settings_obj=make_settings(enabled=False),
        dispose_engine=False,
    )

    payload = json.loads(capsys.readouterr().out)

    assert exit_code == cli.EXIT_OK
    assert payload["mode"] == "preview"
    assert payload["execution_enabled"] is False
    assert captured["execute"] is False
    assert captured["config"].enabled is True
    assert captured["config"].retention_days == 90


def test_main_rejects_preview_retention_override(
    capsys,
):
    exit_code = cli.main(
        ["--retention-days", "30"],
        settings_obj=make_settings(
            enabled=False,
            retention_days=90,
        ),
        dispose_engine=False,
    )

    payload = json.loads(capsys.readouterr().out)

    assert exit_code == cli.EXIT_INVALID_ARGS
    assert payload["error_code"] == "ConfiguredRetentionCannotBeOverridden"


def test_main_passes_actor_to_confirmed_purge_command(
    monkeypatch,
    capsys,
):
    result = UploadArchivePurgeResult(
        outcome=UploadArchivePurgeOutcome.PURGED,
        batch_id=BATCH_ID,
        status="purged",
        total_item_count=3,
        purged_count=3,
        purged_at=VERIFIED_AT,
    )
    captured = {}

    async def fake_run_purge_command(**kwargs):
        captured.update(kwargs)
        return result

    monkeypatch.setattr(cli, "run_purge_command", fake_run_purge_command)

    exit_code = cli.main(
        [
            "--execute",
            "--batch-id",
            str(BATCH_ID),
            "--confirm-batch-id",
            str(BATCH_ID),
            "--actor-user-id",
            str(ACTOR_ID),
        ],
        settings_obj=make_settings(
            enabled=True,
            retention_days=90,
        ),
        storage=object(),
        dispose_engine=False,
    )

    payload = json.loads(capsys.readouterr().out)

    assert exit_code == cli.EXIT_OK
    assert payload["outcome"] == "purged"
    assert captured["execute"] is True
    assert captured["batch_id"] == BATCH_ID
    assert captured["actor_user_id"] == ACTOR_ID
    assert captured["config"].retention_days == 90
