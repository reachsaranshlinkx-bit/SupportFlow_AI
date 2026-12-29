"""Unit tests for the knowledge upload archive file writer."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterable, AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    serialize_archive_batch,
)
from app.services.knowledge_document_upload_archive_writer import (
    ARCHIVE_OBJECT_CONFLICT_ERROR_CODE,
    UploadArchiveWriterConfig,
    _sanitize_error_code,
    _write_or_verify_archive_object,
    compute_archive_retry_delay_seconds,
)
from app.services.storage.base import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import (
    ObjectAlreadyExistsError,
    ObjectNotFoundError,
    StorageOperationError,
)

pytestmark = pytest.mark.unit


class _InMemoryStorage(StorageBackend):
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.put_calls: int = 0
        self.fail_put: Exception | None = None

    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        self.put_calls += 1
        if self.fail_put is not None:
            raise self.fail_put
        assert storage_key is not None
        if storage_key in self.objects:
            raise ObjectAlreadyExistsError("Object already exists.")
        data = b"".join([chunk async for chunk in chunks])
        if max_bytes is not None and len(data) > max_bytes:
            raise StorageOperationError("Limit exceeded")
        self.objects[storage_key] = data
        return StoredObjectMetadata(
            storage_key=storage_key,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        )

    async def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        if storage_key not in self.objects:
            raise ObjectNotFoundError("Missing")
        data = self.objects[storage_key]
        for offset in range(0, len(data), chunk_size):
            yield data[offset : offset + chunk_size]

    async def delete(self, storage_key: str) -> None:
        self.objects.pop(storage_key, None)

    async def exists(self, storage_key: str) -> bool:
        return storage_key in self.objects


def _sample_snapshot(operation_id: UUID) -> dict[str, object]:
    now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)
    return {
        "snapshot_version": ARCHIVE_FORMAT_VERSION,
        "operation_id": str(operation_id),
        "workspace_id": str(uuid4()),
        "knowledge_base_id": str(uuid4()),
        "actor_user_id": str(uuid4()),
        "document_id": None,
        "version_id": None,
        "storage_key": f"knowledge-documents/{operation_id.hex}",
        "original_filename": "secret-document-name.pdf",
        "mime_type": "application/pdf",
        "size_bytes": 512,
        "source_file_sha256": None,
        "status": "cleaned",
        "attempt_count": 1,
        "last_attempt_at": now - timedelta(minutes=1),
        "next_attempt_at": None,
        "last_error_code": None,
        "upload_lease_token": None,
        "upload_lease_expires_at": None,
        "recovery_lease_token": None,
        "recovery_lease_expires_at": None,
        "completed_at": None,
        "cleaned_at": now,
        "created_at": now - timedelta(days=40),
        "updated_at": now,
    }


def test_writer_config_from_settings_and_validation() -> None:
    settings = Settings(_env_file=None)
    cfg = UploadArchiveWriterConfig.from_settings(settings)

    assert cfg.lease_seconds == settings.UPLOAD_ARCHIVE_LEASE_SECONDS
    assert (
        cfg.heartbeat_interval_seconds
        == settings.UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS
    )
    assert cfg.max_archive_bytes == settings.UPLOAD_ARCHIVE_MAX_BYTES
    assert cfg.max_attempts == settings.UPLOAD_ARCHIVE_MAX_ATTEMPTS
    assert cfg.base_backoff_seconds == settings.UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS
    assert cfg.max_backoff_seconds == settings.UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS

    with pytest.raises(ValueError, match="lease_seconds"):
        UploadArchiveWriterConfig(lease_seconds=0)
    with pytest.raises(ValueError, match="heartbeat_interval_seconds"):
        UploadArchiveWriterConfig(lease_seconds=30, heartbeat_interval_seconds=30)
    with pytest.raises(ValueError, match="max_archive_bytes"):
        UploadArchiveWriterConfig(max_archive_bytes=0)
    with pytest.raises(ValueError, match="chunk_size"):
        UploadArchiveWriterConfig(chunk_size=-1)
    with pytest.raises(ValueError, match="max_attempts"):
        UploadArchiveWriterConfig(max_attempts=0)
    with pytest.raises(ValueError, match="base_backoff_seconds"):
        UploadArchiveWriterConfig(base_backoff_seconds=0)
    with pytest.raises(ValueError, match="max_backoff_seconds"):
        UploadArchiveWriterConfig(base_backoff_seconds=60, max_backoff_seconds=30)


def test_compute_archive_retry_delay_seconds_exponential_and_bounded() -> None:
    assert (
        compute_archive_retry_delay_seconds(
            attempt_count=1, base_backoff_seconds=30, max_backoff_seconds=180
        )
        == 30
    )
    assert (
        compute_archive_retry_delay_seconds(
            attempt_count=2, base_backoff_seconds=30, max_backoff_seconds=180
        )
        == 60
    )
    assert (
        compute_archive_retry_delay_seconds(
            attempt_count=3, base_backoff_seconds=30, max_backoff_seconds=180
        )
        == 120
    )
    assert (
        compute_archive_retry_delay_seconds(
            attempt_count=4, base_backoff_seconds=30, max_backoff_seconds=180
        )
        == 180
    )
    assert (
        compute_archive_retry_delay_seconds(
            attempt_count=10, base_backoff_seconds=30, max_backoff_seconds=180
        )
        == 180
    )


def test_sanitize_error_code_never_exposes_exception_message_or_secrets() -> None:
    exc = StorageOperationError("SECRET_PATH=/var/private/secret-document-name.pdf")
    code = _sanitize_error_code(exc)

    assert code == "StorageOperationError"
    assert "SECRET_PATH" not in code
    assert "secret-document-name" not in code


@pytest.mark.asyncio
async def test_write_or_verify_archive_object_writes_chunked_and_recovers_identical() -> (
    None
):
    batch_id = uuid4()
    op_id = uuid4()
    serialized = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[_sample_snapshot(op_id)],
    )
    storage = _InMemoryStorage()
    archive_key = f"knowledge-upload-archives/{batch_id.hex}"
    config = UploadArchiveWriterConfig(chunk_size=64)

    recovered_first = await _write_or_verify_archive_object(
        storage=storage,
        archive_key=archive_key,
        serialized=serialized,
        config=config,
    )
    assert recovered_first is False
    assert storage.put_calls == 1
    assert storage.objects[archive_key] == serialized.archive_bytes

    # Second pass sees identical existing object and recovers without put().
    recovered_second = await _write_or_verify_archive_object(
        storage=storage,
        archive_key=archive_key,
        serialized=serialized,
        config=config,
    )
    assert recovered_second is True
    assert storage.put_calls == 1


@pytest.mark.asyncio
async def test_write_or_verify_archive_object_rejects_conflicting_existing_object() -> (
    None
):
    batch_id = uuid4()
    op_id = uuid4()
    serialized = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[_sample_snapshot(op_id)],
    )
    storage = _InMemoryStorage()
    archive_key = f"knowledge-upload-archives/{batch_id.hex}"
    storage.objects[archive_key] = b"corrupted-or-different-bytes"

    with pytest.raises(Exception) as exc_info:
        await _write_or_verify_archive_object(
            storage=storage,
            archive_key=archive_key,
            serialized=serialized,
            config=UploadArchiveWriterConfig(),
        )

    assert _sanitize_error_code(exc_info.value) == ARCHIVE_OBJECT_CONFLICT_ERROR_CODE
    assert storage.objects[archive_key] == b"corrupted-or-different-bytes"
