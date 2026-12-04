"""Unit tests for canonical knowledge upload archive snapshots."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    canonical_json_bytes,
)

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def _make_operation(
    *,
    status: str = "completed",
    **overrides: object,
) -> KnowledgeDocumentUploadOperation:
    """Create an in-memory upload operation without database access."""

    is_completed = status == "completed"
    is_cleaned = status == "cleaned"

    values: dict[str, object] = {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "knowledge_base_id": uuid4(),
        "actor_user_id": uuid4(),
        "document_id": uuid4() if is_completed else None,
        "version_id": uuid4() if is_completed else None,
        "storage_key": "knowledge-documents/test/document-001",
        "original_filename": "support-guide.pdf",
        "mime_type": "application/pdf",
        "size_bytes": 4096,
        "source_file_sha256": "a" * 64,
        "status": status,
        "attempt_count": 2,
        "last_attempt_at": FIXED_NOW - timedelta(minutes=5),
        "next_attempt_at": None,
        "last_error_code": None,
        "upload_lease_token": None,
        "upload_lease_expires_at": None,
        "recovery_lease_token": None,
        "recovery_lease_expires_at": None,
        "completed_at": FIXED_NOW if is_completed else None,
        "cleaned_at": FIXED_NOW if is_cleaned else None,
        "created_at": FIXED_NOW - timedelta(days=10),
        "updated_at": FIXED_NOW,
    }

    values.update(overrides)

    return KnowledgeDocumentUploadOperation(**values)


def test_snapshot_contains_all_operation_metadata() -> None:
    operation = _make_operation()

    snapshot = build_upload_operation_snapshot(operation)

    expected_keys = {
        "snapshot_version",
        "operation_id",
        "workspace_id",
        "knowledge_base_id",
        "actor_user_id",
        "document_id",
        "version_id",
        "storage_key",
        "original_filename",
        "mime_type",
        "size_bytes",
        "source_file_sha256",
        "status",
        "attempt_count",
        "last_attempt_at",
        "next_attempt_at",
        "last_error_code",
        "upload_lease_token",
        "upload_lease_expires_at",
        "recovery_lease_token",
        "recovery_lease_expires_at",
        "completed_at",
        "cleaned_at",
        "created_at",
        "updated_at",
    }

    assert set(snapshot) == expected_keys
    assert snapshot["snapshot_version"] == ARCHIVE_FORMAT_VERSION
    assert snapshot["status"] == "completed"
    assert snapshot["storage_key"] == operation.storage_key
    assert snapshot["original_filename"] == operation.original_filename
    assert snapshot["mime_type"] == operation.mime_type
    assert snapshot["size_bytes"] == operation.size_bytes
    assert snapshot["source_file_sha256"] == operation.source_file_sha256
    assert snapshot["attempt_count"] == operation.attempt_count


def test_snapshot_converts_uuids_to_strings() -> None:
    operation = _make_operation()

    snapshot = build_upload_operation_snapshot(operation)

    assert snapshot["operation_id"] == str(operation.id)
    assert snapshot["workspace_id"] == str(operation.workspace_id)
    assert snapshot["knowledge_base_id"] == str(operation.knowledge_base_id)
    assert snapshot["actor_user_id"] == str(operation.actor_user_id)
    assert snapshot["document_id"] == str(operation.document_id)
    assert snapshot["version_id"] == str(operation.version_id)


def test_snapshot_converts_datetimes_to_utc() -> None:
    local_timezone = timezone(timedelta(hours=5, minutes=30))
    local_time = datetime(
        2026,
        12,
        3,
        10,
        0,
        0,
        tzinfo=local_timezone,
    )

    operation = _make_operation(
        completed_at=local_time,
        created_at=local_time,
        updated_at=local_time,
    )

    snapshot = build_upload_operation_snapshot(operation)

    expected = "2026-12-03T04:30:00.000000Z"

    assert snapshot["completed_at"] == expected
    assert snapshot["created_at"] == expected
    assert snapshot["updated_at"] == expected


def test_snapshot_rejects_naive_datetime() -> None:
    operation = _make_operation(last_attempt_at=datetime(2026, 12, 3, 10, 0, 0))

    with pytest.raises(
        ValueError,
        match="timezone-aware",
    ):
        build_upload_operation_snapshot(operation)


def test_snapshot_rejects_unresolved_operation() -> None:
    operation = _make_operation(status="prepared")

    with pytest.raises(
        ValueError,
        match="Only COMPLETED and CLEANED",
    ):
        build_upload_operation_snapshot(operation)


def test_snapshot_accepts_cleaned_operation() -> None:
    operation = _make_operation(status="cleaned")

    snapshot = build_upload_operation_snapshot(operation)

    assert snapshot["status"] == "cleaned"
    assert snapshot["cleaned_at"] is not None
    assert snapshot["completed_at"] is None
    assert snapshot["document_id"] is None
    assert snapshot["version_id"] is None


def test_snapshot_rejects_operations_with_upload_lease() -> None:
    operation = _make_operation(
        upload_lease_token=uuid4(),
        upload_lease_expires_at=FIXED_NOW + timedelta(minutes=5),
    )

    with pytest.raises(
        ValueError,
        match="leases or scheduled retries",
    ):
        build_upload_operation_snapshot(operation)


def test_snapshot_rejects_operations_with_scheduled_retry() -> None:
    operation = _make_operation(next_attempt_at=FIXED_NOW + timedelta(minutes=5))

    with pytest.raises(
        ValueError,
        match="leases or scheduled retries",
    ):
        build_upload_operation_snapshot(operation)


def test_snapshot_rejects_inconsistent_completed_operation() -> None:
    operation = _make_operation(version_id=None)

    with pytest.raises(
        ValueError,
        match="COMPLETED operation has inconsistent",
    ):
        build_upload_operation_snapshot(operation)


def test_snapshot_rejects_inconsistent_cleaned_operation() -> None:
    operation = _make_operation(
        status="cleaned",
        document_id=uuid4(),
    )

    with pytest.raises(
        ValueError,
        match="CLEANED operation has inconsistent",
    ):
        build_upload_operation_snapshot(operation)


def test_canonical_json_is_deterministic() -> None:
    first = {
        "status": "completed",
        "operation_id": "operation-001",
        "size_bytes": 4096,
    }

    second = {
        "size_bytes": 4096,
        "operation_id": "operation-001",
        "status": "completed",
    }

    first_bytes = canonical_json_bytes(first)
    second_bytes = canonical_json_bytes(second)

    assert first_bytes == second_bytes
    assert first_bytes == (
        b'{"operation_id":"operation-001","size_bytes":4096,"status":"completed"}'
    )


def test_canonical_json_rejects_nan() -> None:
    with pytest.raises(ValueError):
        canonical_json_bytes({"invalid_number": float("nan")})


def test_snapshot_sha256_is_64_character_hex() -> None:
    snapshot = build_upload_operation_snapshot(_make_operation())

    checksum = calculate_snapshot_sha256(snapshot)

    assert len(checksum) == 64
    assert all(character in "0123456789abcdef" for character in checksum)


def test_snapshot_sha256_matches_canonical_json() -> None:
    snapshot = build_upload_operation_snapshot(_make_operation())

    expected = hashlib.sha256(canonical_json_bytes(snapshot)).hexdigest()

    assert calculate_snapshot_sha256(snapshot) == expected


def test_snapshot_is_json_serializable() -> None:
    snapshot = build_upload_operation_snapshot(_make_operation())

    encoded = canonical_json_bytes(snapshot)
    decoded = json.loads(encoded)

    assert decoded == snapshot
