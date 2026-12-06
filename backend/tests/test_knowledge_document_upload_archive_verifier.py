"""Unit tests for the independent knowledge upload archive verifier."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import AsyncIterable, AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.models.knowledge_upload_archive import KnowledgeDocumentUploadArchiveItem
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    calculate_snapshot_sha256,
    canonical_json_bytes,
)
from app.services.knowledge_document_upload_archive_verifier import (
    ArchiveIntegrityVerificationError,
    UploadArchiveVerifierConfig,
    _read_archive_bytes_bounded,
    _sanitize_error_code,
    verify_archive_payload,
)
from app.services.storage.base import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import (
    ObjectNotFoundError,
    StorageLimitExceededError,
    StorageOperationError,
)

pytestmark = pytest.mark.unit

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


def _sample_snapshot(operation_id: UUID) -> dict[str, object]:
    return {
        "snapshot_version": ARCHIVE_FORMAT_VERSION,
        "operation_id": str(operation_id),
        "workspace_id": str(uuid4()),
        "knowledge_base_id": str(uuid4()),
        "actor_user_id": str(uuid4()),
        "document_id": None,
        "version_id": None,
        "storage_key": f"knowledge-documents/{operation_id.hex}",
        "original_filename": "verify-test.pdf",
        "mime_type": "application/pdf",
        "size_bytes": 512,
        "source_file_sha256": None,
        "status": "cleaned",
        "attempt_count": 1,
        "last_attempt_at": (FIXED_NOW - timedelta(minutes=1))
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
        "next_attempt_at": None,
        "last_error_code": None,
        "upload_lease_token": None,
        "upload_lease_expires_at": None,
        "recovery_lease_token": None,
        "recovery_lease_expires_at": None,
        "completed_at": None,
        "cleaned_at": FIXED_NOW.isoformat(timespec="microseconds").replace(
            "+00:00", "Z"
        ),
        "created_at": (FIXED_NOW - timedelta(days=40))
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z"),
        "updated_at": FIXED_NOW.isoformat(timespec="microseconds").replace(
            "+00:00", "Z"
        ),
    }


def _build_raw_archive(
    *,
    batch_id: UUID,
    snapshots: list[dict[str, object]],
    schema_version: int = ARCHIVE_FORMAT_VERSION,
) -> tuple[
    bytes,
    int,
    str,
    str,
    str,
    list[KnowledgeDocumentUploadArchiveItem],
]:
    ordered = sorted(snapshots, key=lambda s: UUID(str(s["operation_id"])))
    record_lines = [canonical_json_bytes(snap) + b"\n" for snap in ordered]
    records_bytes = b"".join(record_lines)
    records_sha256 = hashlib.sha256(records_bytes).hexdigest()

    manifest = {
        "archive_batch_id": str(batch_id),
        "schema_version": schema_version,
        "operation_ids": [str(snap["operation_id"]) for snap in ordered],
        "record_count": len(ordered),
        "records_sha256": records_sha256,
    }
    manifest_bytes = canonical_json_bytes(manifest)
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()

    archive_bytes = manifest_bytes + b"\n" + records_bytes
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()

    items = [
        KnowledgeDocumentUploadArchiveItem(
            batch_id=batch_id,
            operation_id=UUID(str(snap["operation_id"])),
            snapshot=snap,
            snapshot_sha256=calculate_snapshot_sha256(snap),
        )
        for snap in ordered
    ]

    return (
        archive_bytes,
        len(archive_bytes),
        records_sha256,
        manifest_sha256,
        archive_sha256,
        items,
    )


class _ReadOnlyInMemoryStorage(StorageBackend):
    def __init__(
        self,
        objects: dict[str, bytes] | None = None,
        *,
        fail_read: Exception | None = None,
    ) -> None:
        self.objects = objects or {}
        self.fail_read = fail_read

    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        raise NotImplementedError

    async def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        if self.fail_read is not None:
            raise self.fail_read
        if storage_key not in self.objects:
            raise ObjectNotFoundError("Missing")
        data = self.objects[storage_key]
        for offset in range(0, len(data), chunk_size):
            yield data[offset : offset + chunk_size]

    async def delete(self, storage_key: str) -> None:
        raise NotImplementedError

    async def exists(self, storage_key: str) -> bool:
        return storage_key in self.objects


def test_verifier_config_from_settings_and_validation() -> None:
    settings = Settings(_env_file=None)
    cfg = UploadArchiveVerifierConfig.from_settings(settings)

    assert cfg.lease_seconds == settings.UPLOAD_ARCHIVE_LEASE_SECONDS
    assert (
        cfg.heartbeat_interval_seconds
        == settings.UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS
    )
    assert cfg.max_archive_bytes == settings.UPLOAD_ARCHIVE_MAX_BYTES
    assert cfg.max_attempts == settings.UPLOAD_ARCHIVE_VERIFICATION_MAX_ATTEMPTS
    assert (
        cfg.base_backoff_seconds
        == settings.UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS
    )
    assert (
        cfg.max_backoff_seconds
        == settings.UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS
    )

    with pytest.raises(ValueError, match="lease_seconds"):
        UploadArchiveVerifierConfig(lease_seconds=0)
    with pytest.raises(ValueError, match="heartbeat_interval_seconds"):
        UploadArchiveVerifierConfig(lease_seconds=30, heartbeat_interval_seconds=30)
    with pytest.raises(ValueError, match="max_attempts"):
        UploadArchiveVerifierConfig(max_attempts=0)
    with pytest.raises(ValueError, match="max_backoff_seconds"):
        UploadArchiveVerifierConfig(base_backoff_seconds=60, max_backoff_seconds=30)


def test_verify_archive_payload_succeeds_for_valid_archive() -> None:
    batch_id = uuid4()
    op_a = UUID("11111111-1111-4111-8111-111111111111")
    op_b = UUID("22222222-2222-4222-8222-222222222222")
    (
        archive_bytes,
        size_bytes,
        records_sha,
        manifest_sha,
        archive_sha,
        items,
    ) = _build_raw_archive(
        batch_id=batch_id,
        snapshots=[_sample_snapshot(op_b), _sample_snapshot(op_a)],
    )

    summary = verify_archive_payload(
        archive_bytes=archive_bytes,
        expected_batch_id=batch_id,
        expected_format_version=ARCHIVE_FORMAT_VERSION,
        expected_item_count=2,
        expected_archive_size_bytes=size_bytes,
        expected_records_sha256=records_sha,
        expected_manifest_sha256=manifest_sha,
        expected_archive_sha256=archive_sha,
        persisted_items=items,
    )

    assert summary.batch_id == batch_id
    assert summary.record_count == 2
    assert summary.archive_size_bytes == size_bytes
    assert summary.records_sha256 == records_sha
    assert summary.manifest_sha256 == manifest_sha
    assert summary.archive_sha256 == archive_sha


def test_verify_archive_payload_rejects_size_and_checksum_mismatches() -> None:
    batch_id = uuid4()
    op_id = uuid4()
    (
        archive_bytes,
        size_bytes,
        records_sha,
        manifest_sha,
        archive_sha,
        items,
    ) = _build_raw_archive(batch_id=batch_id, snapshots=[_sample_snapshot(op_id)])

    with pytest.raises(ArchiveIntegrityVerificationError) as exc_size:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=1,
            expected_archive_size_bytes=size_bytes + 1,
            expected_records_sha256=records_sha,
            expected_manifest_sha256=manifest_sha,
            expected_archive_sha256=archive_sha,
            persisted_items=items,
        )
    assert exc_size.value.error_code == "ArchiveSizeMismatch"

    with pytest.raises(ArchiveIntegrityVerificationError) as exc_archive:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=1,
            expected_archive_size_bytes=size_bytes,
            expected_records_sha256=records_sha,
            expected_manifest_sha256=manifest_sha,
            expected_archive_sha256="0" * 64,
            persisted_items=items,
        )
    assert exc_archive.value.error_code == "ArchiveChecksumMismatch"

    with pytest.raises(ArchiveIntegrityVerificationError) as exc_manifest:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=1,
            expected_archive_size_bytes=size_bytes,
            expected_records_sha256=records_sha,
            expected_manifest_sha256="0" * 64,
            expected_archive_sha256=archive_sha,
            persisted_items=items,
        )
    assert exc_manifest.value.error_code == "ManifestChecksumMismatch"

    with pytest.raises(ArchiveIntegrityVerificationError) as exc_records:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=1,
            expected_archive_size_bytes=size_bytes,
            expected_records_sha256="0" * 64,
            expected_manifest_sha256=manifest_sha,
            expected_archive_sha256=archive_sha,
            persisted_items=items,
        )
    assert exc_records.value.error_code == "RecordsChecksumMismatch"


def test_verify_archive_payload_rejects_malformed_jsonl_manifest_and_version() -> None:
    batch_id = uuid4()
    op_id = uuid4()
    snap = _sample_snapshot(op_id)

    # Missing trailing newline
    bad_bytes = b'{"a":1}\n{"b":2}'
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_nl:
        verify_archive_payload(
            archive_bytes=bad_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=1,
            expected_archive_size_bytes=len(bad_bytes),
            expected_records_sha256="a" * 64,
            expected_manifest_sha256="b" * 64,
            expected_archive_sha256=hashlib.sha256(bad_bytes).hexdigest(),
            persisted_items=[],
        )
    assert exc_nl.value.error_code == "MalformedArchiveJsonl"

    # Unsupported format version (with matching hashes so version check itself triggers)
    (
        bad_ver_bytes,
        bad_ver_size,
        bad_ver_rec_sha,
        bad_ver_man_sha,
        bad_ver_arc_sha,
        items,
    ) = _build_raw_archive(
        batch_id=batch_id,
        snapshots=[snap],
        schema_version=99,
    )
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_ver:
        verify_archive_payload(
            archive_bytes=bad_ver_bytes,
            expected_batch_id=batch_id,
            expected_format_version=99,
            expected_item_count=1,
            expected_archive_size_bytes=bad_ver_size,
            expected_records_sha256=bad_ver_rec_sha,
            expected_manifest_sha256=bad_ver_man_sha,
            expected_archive_sha256=bad_ver_arc_sha,
            persisted_items=items,
        )
    assert exc_ver.value.error_code == "UnsupportedArchiveFormatVersion"

    # Non-canonical manifest JSON (extra whitespace)
    record_line = canonical_json_bytes(snap) + b"\n"
    rec_sha = hashlib.sha256(record_line).hexdigest()
    non_canonical_manifest = json.dumps(
        {
            "archive_batch_id": str(batch_id),
            "schema_version": ARCHIVE_FORMAT_VERSION,
            "operation_ids": [str(op_id)],
            "record_count": 1,
            "records_sha256": rec_sha,
        }
    ).encode("utf-8")
    nc_bytes = non_canonical_manifest + b"\n" + record_line
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_nc:
        verify_archive_payload(
            archive_bytes=nc_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=1,
            expected_archive_size_bytes=len(nc_bytes),
            expected_records_sha256=rec_sha,
            expected_manifest_sha256=hashlib.sha256(non_canonical_manifest).hexdigest(),
            expected_archive_sha256=hashlib.sha256(nc_bytes).hexdigest(),
            persisted_items=items,
        )
    assert exc_nc.value.error_code == "NonCanonicalManifestJson"


def test_verify_archive_payload_rejects_count_duplicate_order_and_snapshot_mismatch() -> (
    None
):
    batch_id = uuid4()
    op_a = UUID("11111111-1111-4111-8111-111111111111")
    op_b = UUID("22222222-2222-4222-8222-222222222222")
    snap_a = _sample_snapshot(op_a)
    snap_b = _sample_snapshot(op_b)

    # Record count mismatch
    (
        archive_bytes,
        size_bytes,
        records_sha,
        manifest_sha,
        archive_sha,
        items,
    ) = _build_raw_archive(batch_id=batch_id, snapshots=[snap_a, snap_b])
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_cnt:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=3,
            expected_archive_size_bytes=size_bytes,
            expected_records_sha256=records_sha,
            expected_manifest_sha256=manifest_sha,
            expected_archive_sha256=archive_sha,
            persisted_items=items,
        )
    assert exc_cnt.value.error_code == "ArchiveRecordCountMismatch"

    # Reordered records (descending instead of ascending)
    reordered_records = (
        canonical_json_bytes(snap_b) + b"\n" + canonical_json_bytes(snap_a) + b"\n"
    )
    reordered_rec_sha = hashlib.sha256(reordered_records).hexdigest()
    reordered_manifest = canonical_json_bytes(
        {
            "archive_batch_id": str(batch_id),
            "schema_version": ARCHIVE_FORMAT_VERSION,
            "operation_ids": [str(op_b), str(op_a)],
            "record_count": 2,
            "records_sha256": reordered_rec_sha,
        }
    )
    reordered_bytes = reordered_manifest + b"\n" + reordered_records
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_ord:
        verify_archive_payload(
            archive_bytes=reordered_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=2,
            expected_archive_size_bytes=len(reordered_bytes),
            expected_records_sha256=reordered_rec_sha,
            expected_manifest_sha256=hashlib.sha256(reordered_manifest).hexdigest(),
            expected_archive_sha256=hashlib.sha256(reordered_bytes).hexdigest(),
            persisted_items=items,
        )
    assert exc_ord.value.error_code == "InvalidManifestOperationOrder"

    # Duplicate records
    dup_records = (
        canonical_json_bytes(snap_a) + b"\n" + canonical_json_bytes(snap_a) + b"\n"
    )
    dup_rec_sha = hashlib.sha256(dup_records).hexdigest()
    dup_manifest = canonical_json_bytes(
        {
            "archive_batch_id": str(batch_id),
            "schema_version": ARCHIVE_FORMAT_VERSION,
            "operation_ids": [str(op_a), str(op_a)],
            "record_count": 2,
            "records_sha256": dup_rec_sha,
        }
    )
    dup_bytes = dup_manifest + b"\n" + dup_records
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_dup:
        verify_archive_payload(
            archive_bytes=dup_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=2,
            expected_archive_size_bytes=len(dup_bytes),
            expected_records_sha256=dup_rec_sha,
            expected_manifest_sha256=hashlib.sha256(dup_manifest).hexdigest(),
            expected_archive_sha256=hashlib.sha256(dup_bytes).hexdigest(),
            persisted_items=items,
        )
    assert exc_dup.value.error_code == "InvalidManifestOperationIds"

    # Persisted snapshot mismatch
    tampered_items = copy.deepcopy(items)
    tampered_items[0].snapshot["original_filename"] = "tampered.pdf"
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_snap:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=2,
            expected_archive_size_bytes=size_bytes,
            expected_records_sha256=records_sha,
            expected_manifest_sha256=manifest_sha,
            expected_archive_sha256=archive_sha,
            persisted_items=tampered_items,
        )
    assert exc_snap.value.error_code == "RecordSnapshotMismatch"

    # Snapshot checksum mismatch
    tampered_sha_items = copy.deepcopy(items)
    tampered_sha_items[0].snapshot_sha256 = "f" * 64
    with pytest.raises(ArchiveIntegrityVerificationError) as exc_sha:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=batch_id,
            expected_format_version=ARCHIVE_FORMAT_VERSION,
            expected_item_count=2,
            expected_archive_size_bytes=size_bytes,
            expected_records_sha256=records_sha,
            expected_manifest_sha256=manifest_sha,
            expected_archive_sha256=archive_sha,
            persisted_items=tampered_sha_items,
        )
    assert exc_sha.value.error_code == "RecordSnapshotChecksumMismatch"


@pytest.mark.asyncio
async def test_bounded_read_enforces_max_bytes_and_sanitizes_errors() -> None:
    batch_id = uuid4()
    key = f"knowledge-upload-archives/{batch_id.hex}"
    storage = _ReadOnlyInMemoryStorage({key: b"x" * 100})

    with pytest.raises(StorageLimitExceededError):
        await _read_archive_bytes_bounded(
            storage=storage,
            archive_key=key,
            max_bytes=50,
            chunk_size=16,
        )

    exc = StorageOperationError("SECRET_CREDENTIAL=top-secret-value")
    code = _sanitize_error_code(exc)
    assert code == "StorageOperationError"
    assert "SECRET_CREDENTIAL" not in code
    assert "top-secret-value" not in code
