"""Unit tests for the read-only manual-review archive batch inspection CLI."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli import inspect_knowledge_upload_archives as cli
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
)

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 12, 6, 10, 0, 0, tzinfo=UTC)


def _make_batch(
    *,
    last_error_code: str = "WriterLeaseExpiredMaxAttempts",
    reason: str | None = "scheduled_retention",
) -> KnowledgeDocumentUploadArchiveBatch:
    batch_id = uuid4()
    return KnowledgeDocumentUploadArchiveBatch(
        id=batch_id,
        status=KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
        archive_key=f"knowledge-upload-archives/{batch_id.hex}",
        format_version=1,
        item_count=2,
        completed_item_count=1,
        cleaned_item_count=1,
        archive_size_bytes=2048,
        records_sha256="a" * 64,
        manifest_sha256="b" * 64,
        archive_sha256="c" * 64,
        attempt_count=5,
        verification_attempt_count=0,
        last_error_code=last_error_code,
        reason=reason,
        archive_lease_token=uuid4(),
        archive_lease_expires_at=FIXED_NOW - timedelta(minutes=5),
        next_attempt_at=None,
        verified_at=None,
        purged_at=None,
        created_at=FIXED_NOW - timedelta(hours=1),
        updated_at=FIXED_NOW,
    )


def _make_event(
    *,
    batch_id,
    event_type: str,
    created_at: datetime,
    details: dict[str, object] | None,
) -> KnowledgeDocumentUploadArchiveEvent:
    return KnowledgeDocumentUploadArchiveEvent(
        id=uuid4(),
        batch_id=batch_id,
        operation_id=None,
        actor_user_id=None,
        event_type=event_type,
        details=details,
        created_at=created_at,
    )


def test_validate_args_defaults_and_bounds() -> None:
    parser = cli.build_arg_parser()

    default_args = parser.parse_args([])
    limit, batch_id = cli.validate_args(default_args)
    assert limit == 50
    assert batch_id is None

    valid_uuid = uuid4()
    custom_args = parser.parse_args(["--limit", "100", "--batch-id", str(valid_uuid)])
    limit, batch_id = cli.validate_args(custom_args)
    assert limit == 100
    assert batch_id == valid_uuid


@pytest.mark.parametrize("bad_limit", ["0", "-1", "101", "500"])
def test_main_rejects_out_of_bounds_limit(bad_limit: str) -> None:
    exit_code = cli.main(["--limit", bad_limit], dispose_engine=False)
    assert exit_code == cli.EXIT_INVALID_ARGS


def test_main_rejects_malformed_batch_uuid() -> None:
    exit_code = cli.main(["--batch-id", "not-a-valid-uuid"], dispose_engine=False)
    assert exit_code == cli.EXIT_INVALID_ARGS


def test_serialize_batch_derives_stage_and_filters_sensitive_fields() -> None:
    writer_batch = _make_batch()
    writer_events = [
        _make_event(
            batch_id=writer_batch.id,
            event_type=KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
            created_at=FIXED_NOW - timedelta(minutes=10),
            details={"archive_key": writer_batch.archive_key, "item_count": 2},
        ),
        _make_event(
            batch_id=writer_batch.id,
            event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
            created_at=FIXED_NOW,
            details={
                "archive_key": writer_batch.archive_key,
                "stage": "writer",
                "attempt_count": 5,
                "max_attempts": 5,
                "error_code": "WriterLeaseExpiredMaxAttempts",
                "recovery_reason": "writer_lease_expired_after_max_attempts",
                "arbitrary_unfiltered_blob": "SENTINEL_UNFILTERED_DETAIL",
                "lease_token": "SENTINEL_LEASE_TOKEN",
            },
        ),
    ]

    summary = cli._serialize_batch_summary(writer_batch, writer_events)
    rendered = json.dumps(summary)

    assert summary["stage"] == "writer"
    assert summary["recovery_reason"] == "writer_lease_expired_after_max_attempts"
    assert summary["events"][1]["details"]["stage"] == "writer"
    assert summary["events"][1]["details"]["attempt_count"] == 5

    # Raw archive_key, lease tokens, lease expiry, and arbitrary details must never appear.
    assert "archive_lease_expires_at" not in summary
    assert writer_batch.archive_key not in rendered
    assert str(writer_batch.archive_lease_token) not in rendered
    assert "archive_key" not in rendered
    assert "SENTINEL_UNFILTERED_DETAIL" not in rendered
    assert "SENTINEL_LEASE_TOKEN" not in rendered


def test_adversarial_values_rejected_and_valid_values_preserved() -> None:
    adversarial_batch = _make_batch(
        last_error_code="SENTINEL_LAST_ERROR_CODE",
        reason="SENTINEL_BATCH_REASON",
    )
    adversarial_events = [
        _make_event(
            batch_id=adversarial_batch.id,
            event_type="SENTINEL_UNEXPECTED_EVENT_TYPE",
            created_at=FIXED_NOW - timedelta(minutes=5),
            details={
                "stage": "writer",
                "recovery_reason": "writer_lease_expired_after_max_attempts",
            },
        ),
        _make_event(
            batch_id=adversarial_batch.id,
            event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
            created_at=FIXED_NOW,
            details={
                "stage": {"nested": "SENTINEL_NESTED_SECRET"},
                "error_code": "SENTINEL_ARBITRARY_ERROR_CODE",
                "recovery_reason": "SENTINEL_ARBITRARY_RECOVERY_REASON",
                "attempt_count": ["SENTINEL_LIST_SECRET"],
                "verification_attempt_count": True,
                "max_attempts": -3,
                "item_count": "5",
                "max_attempts_exhausted": "true",
                "retry_delay_seconds": 999999,
                "next_attempt_at": "SENTINEL_BAD_TIMESTAMP",
                "record_count": float("nan"),
                "archive_size_bytes": 1024,
                "recovered_existing": False,
            },
        ),
    ]

    summary = cli._serialize_batch_summary(adversarial_batch, adversarial_events)
    rendered = json.dumps(summary)

    assert "archive_lease_expires_at" not in summary
    assert summary["last_error_code"] is None
    assert summary["reason"] is None
    assert summary["stage"] is None
    assert summary["recovery_reason"] is None
    assert summary["events"][0]["event_type"] is None
    assert summary["events"][1]["details"] == {
        "archive_size_bytes": 1024,
        "recovered_existing": False,
    }

    for sentinel in (
        "SENTINEL_LAST_ERROR_CODE",
        "SENTINEL_BATCH_REASON",
        "SENTINEL_UNEXPECTED_EVENT_TYPE",
        "SENTINEL_NESTED_SECRET",
        "SENTINEL_ARBITRARY_ERROR_CODE",
        "SENTINEL_ARBITRARY_RECOVERY_REASON",
        "SENTINEL_LIST_SECRET",
        "SENTINEL_BAD_TIMESTAMP",
    ):
        assert sentinel not in rendered


def test_filter_safe_event_details_preserves_valid_writer_and_verifier_values() -> None:
    filtered = cli._filter_safe_event_details(
        {
            "stage": "verifier",
            "error_code": "ArchiveChecksumMismatch",
            "recovery_reason": "verifier_lease_expired_after_max_attempts",
            "attempt_count": 1,
            "verification_attempt_count": 5,
            "max_attempts": 5,
            "max_attempts_exhausted": False,
            "verification_attempts_exhausted": True,
            "retry_delay_seconds": 120,
            "next_attempt_at": "2026-12-06T10:05:00Z",
            "record_count": 3,
            "archive_size_bytes": 4096,
            "format_version": 1,
            "item_count": 3,
            "completed_item_count": 2,
            "cleaned_item_count": 1,
            "recovered_existing": False,
            "backfilled": True,
        }
    )

    assert filtered == {
        "archive_size_bytes": 4096,
        "attempt_count": 1,
        "backfilled": True,
        "cleaned_item_count": 1,
        "completed_item_count": 2,
        "error_code": "ArchiveChecksumMismatch",
        "format_version": 1,
        "item_count": 3,
        "max_attempts": 5,
        "max_attempts_exhausted": False,
        "next_attempt_at": "2026-12-06T10:05:00+00:00",
        "record_count": 3,
        "recovered_existing": False,
        "recovery_reason": "verifier_lease_expired_after_max_attempts",
        "retry_delay_seconds": 120,
        "stage": "verifier",
        "verification_attempt_count": 5,
        "verification_attempts_exhausted": True,
    }


@pytest.mark.parametrize(
    "error_code",
    [
        "StorageLimitExceededError",
        "InvalidStorageKeyError",
        "ObjectNotFoundError",
    ],
)
def test_storage_exception_error_codes_are_safely_displayed(error_code: str) -> None:
    batch = _make_batch(last_error_code=error_code)
    events = [
        _make_event(
            batch_id=batch.id,
            event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
            created_at=FIXED_NOW,
            details={"stage": "verifier", "error_code": error_code},
        )
    ]

    summary = cli._serialize_batch_summary(batch, events)
    assert summary["last_error_code"] == error_code
    assert summary["events"][0]["details"]["error_code"] == error_code


def test_serialize_batch_rejects_invalid_batch_counters_and_checksums() -> None:
    malformed_batch = SimpleNamespace(
        id=uuid4(),
        status=KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
        last_error_code="ArchiveSizeMismatch",
        reason="scheduled_retention",
        attempt_count=-1,
        verification_attempt_count=True,
        item_count="5",
        completed_item_count=False,
        cleaned_item_count=None,
        archive_size_bytes=-100,
        records_sha256="",
        manifest_sha256="z" * 64,
        archive_sha256="a" * 63,
        next_attempt_at=None,
        verified_at=None,
        purged_at=None,
        created_at=FIXED_NOW - timedelta(hours=1),
        updated_at=FIXED_NOW,
    )

    summary = cli._serialize_batch_summary(cast(cli._BatchRecord, malformed_batch), [])
    assert summary["attempt_count"] is None
    assert summary["verification_attempt_count"] is None
    assert summary["item_count"] is None
    assert summary["completed_item_count"] is None
    assert summary["cleaned_item_count"] is None
    assert summary["archive_size_bytes"] is None
    assert summary["records_sha256"] is None
    assert summary["manifest_sha256"] is None
    assert summary["archive_sha256"] is None


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        ("a" * 64, "a" * 64),
        ("0123456789abcdefABCDEF" + "0" * 42, "0123456789abcdefABCDEF" + "0" * 42),
        ("", None),
        ("a" * 63, None),
        ("a" * 65, None),
        ("g" * 64, None),
        ("SENTINEL_BAD_CHECKSUM", None),
        (12345, None),
        (None, None),
    ],
)
def test_validate_sha256_hex(candidate: object, expected: str | None) -> None:
    assert cli._validate_sha256_hex(candidate) == expected


def test_serialize_batch_handles_verifier_stage_and_missing_stage() -> None:
    verifier_batch = _make_batch(last_error_code="ArchiveSizeMismatch")
    verifier_events = [
        _make_event(
            batch_id=verifier_batch.id,
            event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
            created_at=FIXED_NOW,
            details={
                "stage": "verifier",
                "verification_attempt_count": 5,
                "error_code": "ArchiveSizeMismatch",
            },
        )
    ]
    assert cli._serialize_batch_summary(verifier_batch, verifier_events)["stage"] == (
        "verifier"
    )

    unknown_batch = _make_batch(last_error_code="UnknownFailure")
    unknown_events = [
        _make_event(
            batch_id=unknown_batch.id,
            event_type=KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
            created_at=FIXED_NOW,
            details={"error_code": "UnknownFailure"},
        )
    ]
    assert cli._serialize_batch_summary(unknown_batch, unknown_events)["stage"] is None


def test_main_prints_json_output_and_returns_ok(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    expected_payload = {
        "status": "manual_review",
        "limit": 10,
        "requested_batch_id": None,
        "count": 0,
        "batches": [],
    }

    async def fake_inspect(**kwargs: object) -> dict[str, object]:
        return expected_payload

    monkeypatch.setattr(cli, "inspect_manual_review_archive_batches", fake_inspect)

    exit_code = cli.main(
        ["--limit", "10"],
        session_factory=cast(async_sessionmaker[AsyncSession], SimpleNamespace()),
        dispose_engine=False,
    )
    assert exit_code == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == expected_payload
