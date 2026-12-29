"""Unit tests for canonical knowledge upload archive snapshots."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    canonical_json_bytes,
    serialize_archive_batch,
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


def test_serialize_archive_batch_is_deterministic_across_input_orders() -> None:
    batch_id = UUID("11111111-1111-4111-8111-111111111111")
    op_low = UUID("22222222-2222-4222-8222-222222222222")
    op_high = UUID("99999999-9999-4999-8999-999999999999")

    snap_low = build_upload_operation_snapshot(_make_operation(id=op_low))
    snap_high = build_upload_operation_snapshot(
        _make_operation(id=op_high, status="cleaned")
    )

    first = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[snap_low, snap_high],
    )
    second = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[snap_high, snap_low],
    )

    assert first.archive_bytes == second.archive_bytes
    assert first.records_sha256 == second.records_sha256
    assert first.manifest_sha256 == second.manifest_sha256
    assert first.archive_sha256 == second.archive_sha256
    assert first.operation_ids == (op_low, op_high)
    assert first.manifest["operation_ids"] == (str(op_low), str(op_high))


def test_serialize_archive_batch_manifest_schema_and_checksum_boundaries() -> None:
    batch_id = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    op_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    snapshot = build_upload_operation_snapshot(
        _make_operation(id=op_id, original_filename="résumé-日本語.pdf")
    )

    result = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[snapshot],
    )

    assert set(result.manifest) == {
        "archive_batch_id",
        "schema_version",
        "operation_ids",
        "record_count",
        "records_sha256",
    }
    assert "archive_sha256" not in result.manifest
    assert result.manifest["archive_batch_id"] == str(batch_id)
    assert result.manifest["schema_version"] == ARCHIVE_FORMAT_VERSION
    assert result.manifest["operation_ids"] == (str(op_id),)
    assert result.manifest["record_count"] == 1
    assert result.manifest["records_sha256"] == result.records_sha256

    # Unicode is preserved directly as UTF-8.
    assert "résumé-日本語.pdf".encode() in result.records_bytes

    # Exact byte-boundary verification.
    assert not result.manifest_bytes.endswith(b"\n")
    assert result.records_bytes.endswith(b"\n")
    assert result.records_bytes.count(b"\n") == 1
    assert result.archive_bytes == result.manifest_bytes + b"\n" + result.records_bytes
    assert result.archive_size_bytes == len(result.archive_bytes)

    expected_records_sha = hashlib.sha256(result.records_bytes).hexdigest()
    expected_manifest_sha = hashlib.sha256(result.manifest_bytes).hexdigest()
    expected_archive_sha = hashlib.sha256(result.archive_bytes).hexdigest()

    assert result.records_sha256 == expected_records_sha
    assert result.manifest_sha256 == expected_manifest_sha
    assert result.archive_sha256 == expected_archive_sha

    lines = result.archive_bytes.split(b"\n")
    assert len(lines) == 3  # manifest, 1 record, trailing empty after final \n
    assert lines[0] == result.manifest_bytes
    assert lines[1] + b"\n" == result.records_bytes
    assert lines[2] == b""


def test_serialize_archive_batch_normalizes_datetimes_without_mutating_input() -> None:
    batch_id = uuid4()
    ist = timezone(timedelta(hours=5, minutes=30))
    local_dt = datetime(2026, 12, 3, 10, 0, 0, tzinfo=ist)

    base_snapshot = build_upload_operation_snapshot(_make_operation())
    unnormalized_snapshot = copy.deepcopy(base_snapshot)
    unnormalized_snapshot["completed_at"] = local_dt
    unnormalized_snapshot["updated_at"] = "2026-12-03T10:00:00+05:30"
    original_copy = copy.deepcopy(unnormalized_snapshot)

    result = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[unnormalized_snapshot],
    )

    # Input dict must not be mutated.
    assert unnormalized_snapshot == original_copy
    assert isinstance(unnormalized_snapshot["completed_at"], datetime)

    record = json.loads(result.records_bytes.decode("utf-8").strip())
    assert record["completed_at"] == "2026-12-03T04:30:00.000000Z"
    assert record["updated_at"] == "2026-12-03T04:30:00.000000Z"


def test_serialize_archive_batch_record_change_updates_all_checksums() -> None:
    batch_id = UUID("12345678-1234-4234-8234-123456789012")
    op = _make_operation(id=UUID("87654321-4321-4321-8321-210987654321"))
    snap_a = build_upload_operation_snapshot(op)
    snap_b = copy.deepcopy(snap_a)
    snap_b["original_filename"] = "updated-guide.pdf"

    res_a = serialize_archive_batch(archive_batch_id=batch_id, snapshots=[snap_a])
    res_b = serialize_archive_batch(archive_batch_id=batch_id, snapshots=[snap_b])

    assert res_a.records_sha256 != res_b.records_sha256
    assert res_a.manifest_sha256 != res_b.manifest_sha256
    assert res_a.archive_sha256 != res_b.archive_sha256


def test_serialize_archive_batch_rejects_empty_and_invalid_inputs() -> None:
    batch_id = uuid4()
    valid_snapshot = build_upload_operation_snapshot(_make_operation())

    with pytest.raises(ValueError, match="at least one snapshot"):
        serialize_archive_batch(archive_batch_id=batch_id, snapshots=[])

    with pytest.raises(ValueError, match="Duplicate operation_id"):
        serialize_archive_batch(
            archive_batch_id=batch_id,
            snapshots=[valid_snapshot, copy.deepcopy(valid_snapshot)],
        )

    bad_version = copy.deepcopy(valid_snapshot)
    bad_version["snapshot_version"] = 999
    with pytest.raises(ValueError, match="snapshot_version"):
        serialize_archive_batch(archive_batch_id=batch_id, snapshots=[bad_version])

    naive_ts = copy.deepcopy(valid_snapshot)
    naive_ts["created_at"] = "2026-12-03T10:00:00"
    with pytest.raises(ValueError, match="timezone-aware"):
        serialize_archive_batch(archive_batch_id=batch_id, snapshots=[naive_ts])

    inconsistent = copy.deepcopy(valid_snapshot)
    inconsistent["version_id"] = None
    with pytest.raises(ValueError, match="inconsistent lifecycle"):
        serialize_archive_batch(archive_batch_id=batch_id, snapshots=[inconsistent])


def test_serialize_archive_batch_golden_checksums() -> None:
    """Lock the v1 JSONL + manifest byte layout against unintended changes."""
    batch_id = UUID("00000000-0000-4000-8000-000000000010")
    operation = _make_operation(
        id=UUID("00000000-0000-4000-8000-000000000001"),
        workspace_id=UUID("00000000-0000-4000-8000-000000000002"),
        knowledge_base_id=UUID("00000000-0000-4000-8000-000000000003"),
        actor_user_id=UUID("00000000-0000-4000-8000-000000000004"),
        status="cleaned",
        storage_key="knowledge-documents/00000000000040008000000000000001",
        original_filename="golden.pdf",
        size_bytes=1024,
        source_file_sha256=None,
        attempt_count=1,
        last_attempt_at=datetime(2026, 12, 3, 11, 55, 0, tzinfo=UTC),
        cleaned_at=datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC),
        created_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC),
    )
    snapshot = build_upload_operation_snapshot(operation)

    result = serialize_archive_batch(archive_batch_id=batch_id, snapshots=[snapshot])

    assert (
        result.records_sha256
        == "78061458f5191b450aaa6114ed07a51d9c6f7429a66481d468de4d862b6370ee"
    )
    assert (
        result.manifest_sha256
        == "fd573b6e3f1a3329cb167af8f95ddf765a98a8c5f01418f43c7fc522939a797d"
    )
    assert (
        result.archive_sha256
        == "989780cdcad234659380a0dab551f70c6dd7b2a41ffd041f7bd6d0af40b1a362"
    )


def test_serialize_archive_batch_manifest_is_immutable() -> None:
    """Returned manifest metadata must not be mutable out-of-band."""
    batch_id = uuid4()
    snapshot = build_upload_operation_snapshot(_make_operation())
    result = serialize_archive_batch(archive_batch_id=batch_id, snapshots=[snapshot])

    with pytest.raises(TypeError):
        result.manifest["record_count"] = 999  # type: ignore[index]

    assert isinstance(result.manifest["operation_ids"], tuple)
    assert json.loads(json.dumps(dict(result.manifest))) == dict(result.manifest) | {
        "operation_ids": list(result.manifest["operation_ids"])
    }


@pytest.mark.parametrize("bad_version", [True, False, "1", 1.0, 2, 0])
def test_serialize_archive_batch_rejects_invalid_schema_version_types(
    bad_version: object,
) -> None:
    batch_id = uuid4()
    snapshot = build_upload_operation_snapshot(_make_operation())

    with pytest.raises(ValueError, match="schema_version"):
        serialize_archive_batch(
            archive_batch_id=batch_id,
            snapshots=[snapshot],
            schema_version=bad_version,  # type: ignore[arg-type]
        )
