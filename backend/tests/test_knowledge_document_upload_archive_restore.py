"""Unit tests for archive restoration snapshot validation and conversion."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.services.knowledge_document_upload_archive_format import (
    build_upload_operation_snapshot,
)
from app.services.knowledge_document_upload_archive_restore import (
    ArchiveSnapshotValidationError,
    snapshot_to_upload_operation_kwargs,
    validate_upload_operation_snapshot,
)

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)


def _completed_snapshot() -> dict[str, Any]:
    op_id = uuid4()
    ws_id = uuid4()
    kb_id = uuid4()
    actor_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    operation = KnowledgeDocumentUploadOperation(
        id=op_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        actor_user_id=actor_id,
        document_id=doc_id,
        version_id=ver_id,
        storage_key=f"workspaces/{ws_id}/kb/{kb_id}/{op_id}/doc.pdf",
        original_filename="doc.pdf",
        mime_type="application/pdf",
        size_bytes=4096,
        source_file_sha256="a" * 64,
        status=KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        attempt_count=2,
        last_attempt_at=FIXED_NOW - timedelta(minutes=2),
        next_attempt_at=None,
        last_error_code=None,
        upload_lease_token=None,
        upload_lease_expires_at=None,
        recovery_lease_token=None,
        recovery_lease_expires_at=None,
        completed_at=FIXED_NOW - timedelta(minutes=1),
        cleaned_at=None,
        created_at=FIXED_NOW - timedelta(minutes=5),
        updated_at=FIXED_NOW,
    )
    return build_upload_operation_snapshot(operation)


def _cleaned_snapshot() -> dict[str, Any]:
    op_id = uuid4()
    ws_id = uuid4()
    kb_id = uuid4()
    operation = KnowledgeDocumentUploadOperation(
        id=op_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        actor_user_id=None,
        document_id=None,
        version_id=None,
        storage_key=f"workspaces/{ws_id}/kb/{kb_id}/{op_id}/failed.pdf",
        original_filename="failed.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        source_file_sha256=None,
        status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
        attempt_count=5,
        last_attempt_at=FIXED_NOW - timedelta(minutes=2),
        next_attempt_at=None,
        last_error_code="StorageOperationError",
        upload_lease_token=None,
        upload_lease_expires_at=None,
        recovery_lease_token=None,
        recovery_lease_expires_at=None,
        completed_at=None,
        cleaned_at=FIXED_NOW - timedelta(minutes=1),
        created_at=FIXED_NOW - timedelta(minutes=10),
        updated_at=FIXED_NOW,
    )
    return build_upload_operation_snapshot(operation)


def test_valid_completed_snapshot_converts_and_preserves_input() -> None:
    snapshot = _completed_snapshot()
    original_copy = copy.deepcopy(snapshot)

    kwargs = snapshot_to_upload_operation_kwargs(snapshot)

    assert snapshot == original_copy
    restored = KnowledgeDocumentUploadOperation(**kwargs)
    assert restored.id == UUID(snapshot["operation_id"])
    assert restored.workspace_id == UUID(snapshot["workspace_id"])
    assert restored.knowledge_base_id == UUID(snapshot["knowledge_base_id"])
    assert restored.actor_user_id == UUID(snapshot["actor_user_id"])
    assert restored.document_id == UUID(snapshot["document_id"])
    assert restored.version_id == UUID(snapshot["version_id"])
    assert restored.storage_key == snapshot["storage_key"]
    assert restored.original_filename == "doc.pdf"
    assert restored.mime_type == "application/pdf"
    assert restored.size_bytes == 4096
    assert restored.source_file_sha256 == "a" * 64
    assert restored.status == "completed"
    assert restored.attempt_count == 2
    assert restored.completed_at == FIXED_NOW - timedelta(minutes=1)
    assert restored.cleaned_at is None
    assert restored.next_attempt_at is None
    assert restored.upload_lease_token is None
    assert restored.recovery_lease_token is None
    assert restored.created_at == FIXED_NOW - timedelta(minutes=5)
    assert restored.updated_at == FIXED_NOW


def test_valid_cleaned_snapshot_converts() -> None:
    snapshot = _cleaned_snapshot()

    kwargs = snapshot_to_upload_operation_kwargs(snapshot)
    restored = KnowledgeDocumentUploadOperation(**kwargs)

    assert restored.id == UUID(snapshot["operation_id"])
    assert restored.status == "cleaned"
    assert restored.actor_user_id is None
    assert restored.document_id is None
    assert restored.version_id is None
    assert restored.completed_at is None
    assert restored.cleaned_at == FIXED_NOW - timedelta(minutes=1)
    assert restored.source_file_sha256 is None
    assert restored.last_error_code == "StorageOperationError"


@pytest.mark.parametrize("bad_version", [0, 2, "1", None, True])
def test_rejects_unsupported_snapshot_version(bad_version: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["snapshot_version"] = bad_version

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "UnsupportedSnapshotVersion"


@pytest.mark.parametrize(
    "missing_field",
    ["operation_id", "workspace_id", "storage_key", "size_bytes", "created_at"],
)
def test_rejects_missing_required_field(missing_field: str) -> None:
    snapshot = _completed_snapshot()
    del snapshot[missing_field]

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "MissingRequiredSnapshotField"


@pytest.mark.parametrize(
    "missing_nullable_field",
    [
        "actor_user_id",
        "document_id",
        "version_id",
        "source_file_sha256",
        "last_attempt_at",
        "next_attempt_at",
        "last_error_code",
        "upload_lease_token",
        "upload_lease_expires_at",
        "recovery_lease_token",
        "recovery_lease_expires_at",
        "completed_at",
        "cleaned_at",
    ],
)
def test_rejects_missing_nullable_field(missing_nullable_field: str) -> None:
    snapshot = _completed_snapshot()
    del snapshot[missing_nullable_field]

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "MissingRequiredSnapshotField"


def test_rejects_unexpected_field() -> None:
    snapshot = _completed_snapshot()
    secret_key = "secret_lease_credential_token"
    snapshot[secret_key] = "sensitive-value"

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "UnexpectedSnapshotField"
    assert secret_key not in str(exc_info.value)
    assert "sensitive-value" not in str(exc_info.value)


def test_rejects_non_string_mapping_keys() -> None:
    snapshot: dict[Any, Any] = _completed_snapshot()
    snapshot[1] = "int-key"
    snapshot[None] = "none-key"

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotKeyType"


@pytest.mark.parametrize("field", ["operation_id", "workspace_id", "actor_user_id"])
def test_rejects_invalid_uuid(field: str) -> None:
    snapshot = _completed_snapshot()
    snapshot[field] = "not-a-uuid"

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotUuid"


@pytest.mark.parametrize(
    "bad_uuid",
    [
        str(uuid4()).upper(),
        uuid4().hex,
        uuid4(),
    ],
)
def test_rejects_noncanonical_or_python_uuid(bad_uuid: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["operation_id"] = bad_uuid

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotUuid"


@pytest.mark.parametrize(
    "naive_ts",
    ["2026-12-07T10:00:00", datetime(2026, 12, 7, 10, 0, 0)],
)
def test_rejects_naive_timestamp(naive_ts: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["created_at"] = naive_ts

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotTimestamp"


@pytest.mark.parametrize(
    "noncanonical_ts",
    [
        "2026-12-07T15:30:00.000000+05:30",
        "2026-12-07T10:00:00.000000+00:00",
        "2026-12-07T10:00:00Z",
        "2026-12-07T10:00:00.123Z",
        FIXED_NOW,
    ],
)
def test_rejects_noncanonical_or_python_datetime_timestamp(
    noncanonical_ts: Any,
) -> None:
    snapshot = _completed_snapshot()
    snapshot["created_at"] = noncanonical_ts

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotTimestamp"


@pytest.mark.parametrize("bad_ts", ["not-a-timestamp", "2026-12-07", "", 12345])
def test_rejects_invalid_timestamp(bad_ts: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["updated_at"] = bad_ts

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotTimestamp"


@pytest.mark.parametrize(
    "bad_status", ["prepared", "stored", "cleanup_pending", "manual_review", "unknown"]
)
def test_rejects_invalid_status(bad_status: str) -> None:
    snapshot = _completed_snapshot()
    snapshot["status"] = bad_status

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotStatus"


def test_rejects_invalid_document_version_pairing() -> None:
    snapshot_missing_ver = _completed_snapshot()
    snapshot_missing_ver["version_id"] = None
    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot_missing_ver)
    assert exc_info.value.error_code == "InvalidDocumentVersionPairing"

    snapshot_missing_doc = _completed_snapshot()
    snapshot_missing_doc["document_id"] = None
    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot_missing_doc)
    assert exc_info.value.error_code == "InvalidDocumentVersionPairing"

    cleaned_with_refs = _cleaned_snapshot()
    cleaned_with_refs["document_id"] = str(uuid4())
    cleaned_with_refs["version_id"] = str(uuid4())
    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(cleaned_with_refs)
    assert exc_info.value.error_code == "InconsistentCleanedLifecycle"


def test_rejects_missing_completion_or_cleanup_timestamp() -> None:
    completed = _completed_snapshot()
    completed["completed_at"] = None
    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(completed)
    assert exc_info.value.error_code == "InconsistentCompletedLifecycle"

    cleaned = _cleaned_snapshot()
    cleaned["cleaned_at"] = None
    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(cleaned)
    assert exc_info.value.error_code == "InconsistentCleanedLifecycle"


@pytest.mark.parametrize(
    "bad_sha",
    [
        "A" * 64,
        "a" * 63,
        "g" * 64,
        "",
        123,
    ],
)
def test_rejects_invalid_source_sha256(bad_sha: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["source_file_sha256"] = bad_sha

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InvalidSnapshotSha256"


def test_completed_requires_source_sha256() -> None:
    snapshot = _completed_snapshot()
    snapshot["source_file_sha256"] = None

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "InconsistentCompletedLifecycle"


@pytest.mark.parametrize(
    "bad_size", [0, -1, "4096", True, False, 9_223_372_036_854_775_808]
)
def test_rejects_invalid_size_bytes(bad_size: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["size_bytes"] = bad_size

    with pytest.raises(ArchiveSnapshotValidationError):
        validate_upload_operation_snapshot(snapshot)


def test_accepts_max_integer_boundaries() -> None:
    snapshot = _completed_snapshot()
    snapshot["attempt_count"] = 2_147_483_647
    snapshot["size_bytes"] = 9_223_372_036_854_775_807

    validated = validate_upload_operation_snapshot(snapshot)
    assert validated.attempt_count == 2_147_483_647
    assert validated.size_bytes == 9_223_372_036_854_775_807


@pytest.mark.parametrize("bad_attempts", [-1, "2", True, False, 2_147_483_648])
def test_rejects_negative_or_boolean_attempt_count(bad_attempts: Any) -> None:
    snapshot = _completed_snapshot()
    snapshot["attempt_count"] = bad_attempts

    with pytest.raises(ArchiveSnapshotValidationError):
        validate_upload_operation_snapshot(snapshot)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("upload_lease_token", str(uuid4())),
        ("upload_lease_expires_at", "2026-12-07T10:05:00Z"),
        ("recovery_lease_token", str(uuid4())),
        ("recovery_lease_expires_at", "2026-12-07T10:05:00Z"),
        ("next_attempt_at", "2026-12-07T10:05:00Z"),
    ],
)
def test_rejects_active_leases_and_scheduled_retry(field: str, value: str) -> None:
    snapshot = _completed_snapshot()
    snapshot[field] = value

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "ActiveLeaseOrRetryPresent"
    assert value not in str(exc_info.value)


@pytest.mark.parametrize(
    ("field", "max_len"),
    [
        ("storage_key", 512),
        ("original_filename", 255),
        ("mime_type", 128),
        ("last_error_code", 128),
    ],
)
def test_rejects_excessively_long_string_fields(field: str, max_len: int) -> None:
    snapshot = _completed_snapshot()
    sentinel = "S" * (max_len + 1)
    snapshot[field] = sentinel

    with pytest.raises(ArchiveSnapshotValidationError) as exc_info:
        validate_upload_operation_snapshot(snapshot)
    assert exc_info.value.error_code == "SnapshotStringTooLong"
    assert sentinel not in str(exc_info.value)
