"""Canonical snapshot serialization for knowledge upload archives."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any
from uuid import UUID

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)

# Single version contract shared by snapshot_version, manifest schema_version,
# and KnowledgeDocumentUploadArchiveBatch.format_version. Any breaking change to
# snapshot fields or JSONL/manifest layout increments this constant.
ARCHIVE_FORMAT_VERSION = 1


def _uuid_value(value: UUID | None) -> str | None:
    """Convert UUID values to JSON-safe strings."""
    return str(value) if value is not None else None


def _datetime_value(value: datetime | None) -> str | None:
    """Serialize an aware datetime as a canonical UTC timestamp."""
    if value is None:
        return None

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Archive snapshot timestamps must be timezone-aware.")

    return (
        value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    )


def build_upload_operation_snapshot(
    operation: KnowledgeDocumentUploadOperation,
) -> dict[str, Any]:
    """Build a JSON-safe snapshot of one resolved upload operation."""

    status = str(operation.status)

    allowed_statuses = {
        KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        KnowledgeDocumentUploadOperationStatus.CLEANED.value,
    }

    if status not in allowed_statuses:
        raise ValueError("Only COMPLETED and CLEANED operations can be archived.")

    if (
        operation.upload_lease_token is not None
        or operation.upload_lease_expires_at is not None
        or operation.recovery_lease_token is not None
        or operation.recovery_lease_expires_at is not None
        or operation.next_attempt_at is not None
    ):
        raise ValueError(
            "Operations with leases or scheduled retries cannot be archived."
        )

    if status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value and (
        operation.completed_at is None
        or operation.cleaned_at is not None
        or operation.document_id is None
        or operation.version_id is None
    ):
        raise ValueError("COMPLETED operation has inconsistent lifecycle metadata.")

    if status == KnowledgeDocumentUploadOperationStatus.CLEANED.value and (
        operation.cleaned_at is None
        or operation.completed_at is not None
        or operation.document_id is not None
        or operation.version_id is not None
    ):
        raise ValueError("CLEANED operation has inconsistent lifecycle metadata.")

    return {
        "snapshot_version": ARCHIVE_FORMAT_VERSION,
        "operation_id": str(operation.id),
        "workspace_id": str(operation.workspace_id),
        "knowledge_base_id": str(operation.knowledge_base_id),
        "actor_user_id": _uuid_value(operation.actor_user_id),
        "document_id": _uuid_value(operation.document_id),
        "version_id": _uuid_value(operation.version_id),
        "storage_key": operation.storage_key,
        "original_filename": operation.original_filename,
        "mime_type": operation.mime_type,
        "size_bytes": int(operation.size_bytes),
        "source_file_sha256": operation.source_file_sha256,
        "status": status,
        "attempt_count": int(operation.attempt_count),
        "last_attempt_at": _datetime_value(operation.last_attempt_at),
        "next_attempt_at": _datetime_value(operation.next_attempt_at),
        "last_error_code": operation.last_error_code,
        "upload_lease_token": _uuid_value(operation.upload_lease_token),
        "upload_lease_expires_at": _datetime_value(operation.upload_lease_expires_at),
        "recovery_lease_token": _uuid_value(operation.recovery_lease_token),
        "recovery_lease_expires_at": _datetime_value(
            operation.recovery_lease_expires_at
        ),
        "completed_at": _datetime_value(operation.completed_at),
        "cleaned_at": _datetime_value(operation.cleaned_at),
        "created_at": _datetime_value(operation.created_at),
        "updated_at": _datetime_value(operation.updated_at),
    }


def canonical_json_bytes(value: dict[str, Any]) -> bytes:
    """Serialize a dictionary deterministically."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def calculate_snapshot_sha256(snapshot: dict[str, Any]) -> str:
    """Calculate SHA-256 over canonical snapshot JSON."""
    return hashlib.sha256(canonical_json_bytes(snapshot)).hexdigest()


_UUID_FIELDS = (
    "operation_id",
    "workspace_id",
    "knowledge_base_id",
    "actor_user_id",
    "document_id",
    "version_id",
    "upload_lease_token",
    "recovery_lease_token",
)

_DATETIME_FIELDS = (
    "last_attempt_at",
    "next_attempt_at",
    "upload_lease_expires_at",
    "recovery_lease_expires_at",
    "completed_at",
    "cleaned_at",
    "created_at",
    "updated_at",
)


@dataclass(frozen=True, slots=True)
class SerializedArchiveBatch:
    """Deterministic serialized archive payload and integrity metadata.

    Byte-boundary definitions:
    - ``records_bytes``: concatenated canonical UTF-8 JSONL record lines, each
      terminated by a single ``\\n`` (0x0A) byte, ordered by ``operation_id``
      ascending.
    - ``records_sha256``: SHA-256 hex digest of ``records_bytes``.
    - ``manifest_bytes``: canonical UTF-8 JSON bytes of ``manifest`` *excluding*
      its trailing ``\\n`` delimiter.
    - ``manifest_sha256``: SHA-256 hex digest of ``manifest_bytes``.
    - ``archive_bytes``: ``manifest_bytes + b"\\n" + records_bytes``.
    - ``archive_sha256``: SHA-256 hex digest of ``archive_bytes``.
    """

    archive_batch_id: UUID
    schema_version: int
    operation_ids: tuple[UUID, ...]
    record_count: int
    manifest: MappingProxyType[str, Any]
    manifest_bytes: bytes
    records_bytes: bytes
    archive_bytes: bytes
    records_sha256: str
    manifest_sha256: str
    archive_sha256: str
    archive_size_bytes: int


def _normalize_uuid(value: Any, *, field_name: str, required: bool) -> str | None:
    if value is None:
        if required:
            raise ValueError(
                f"Archive snapshot is missing required UUID '{field_name}'."
            )
        return None
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise ValueError(
                f"Archive snapshot has invalid UUID for '{field_name}'."
            ) from exc
    raise ValueError(f"Archive snapshot has invalid UUID type for '{field_name}'.")


def _normalize_timestamp(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _datetime_value(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(
                f"Archive snapshot has invalid timestamp for '{field_name}'."
            ) from exc
        return _datetime_value(parsed)
    raise ValueError(f"Archive snapshot has invalid timestamp type for '{field_name}'.")


def _normalize_and_validate_snapshot(
    snapshot: Mapping[str, Any],
) -> tuple[UUID, dict[str, Any]]:
    """Validate and return a normalized deep copy without mutating the input."""
    if not isinstance(snapshot, Mapping):
        raise TypeError("Archive snapshot must be a mapping.")

    normalized: dict[str, Any] = copy.deepcopy(dict(snapshot))

    if normalized.get("snapshot_version") != ARCHIVE_FORMAT_VERSION:
        raise ValueError("Unsupported or missing archive snapshot_version.")

    status = normalized.get("status")
    allowed_statuses = {
        KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        KnowledgeDocumentUploadOperationStatus.CLEANED.value,
    }
    if not isinstance(status, str) or status not in allowed_statuses:
        raise ValueError("Archive snapshot status must be 'completed' or 'cleaned'.")

    for field in _UUID_FIELDS:
        required = field in {"operation_id", "workspace_id", "knowledge_base_id"}
        if field in normalized or required:
            normalized[field] = _normalize_uuid(
                normalized.get(field),
                field_name=field,
                required=required,
            )

    for field in _DATETIME_FIELDS:
        if field in normalized:
            normalized[field] = _normalize_timestamp(
                normalized[field],
                field_name=field,
            )

    if status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value and (
        normalized.get("completed_at") is None
        or normalized.get("cleaned_at") is not None
        or normalized.get("document_id") is None
        or normalized.get("version_id") is None
    ):
        raise ValueError("COMPLETED snapshot has inconsistent lifecycle metadata.")

    if status == KnowledgeDocumentUploadOperationStatus.CLEANED.value and (
        normalized.get("cleaned_at") is None
        or normalized.get("completed_at") is not None
        or normalized.get("document_id") is not None
        or normalized.get("version_id") is not None
    ):
        raise ValueError("CLEANED snapshot has inconsistent lifecycle metadata.")

    operation_id = UUID(normalized["operation_id"])
    return operation_id, normalized


def serialize_archive_batch(
    *,
    archive_batch_id: UUID,
    snapshots: Iterable[Mapping[str, Any]],
    schema_version: int = ARCHIVE_FORMAT_VERSION,
) -> SerializedArchiveBatch:
    """Deterministically serialize an archive batch into canonical JSONL + manifest.

    Records are ordered ascending by ``operation_id`` (UUID) so identical
    snapshot sets always produce byte-for-byte identical output.
    """
    if not isinstance(archive_batch_id, UUID):
        raise TypeError("archive_batch_id must be a UUID.")

    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != ARCHIVE_FORMAT_VERSION
    ):
        raise ValueError(f"Unsupported archive schema_version: {schema_version!r}.")

    normalized_records: list[tuple[UUID, dict[str, Any]]] = []
    seen_operation_ids: set[UUID] = set()

    for snapshot in snapshots:
        operation_id, normalized_snapshot = _normalize_and_validate_snapshot(snapshot)
        if operation_id in seen_operation_ids:
            raise ValueError(
                f"Duplicate operation_id in archive batch: {operation_id}."
            )
        seen_operation_ids.add(operation_id)
        normalized_records.append((operation_id, normalized_snapshot))

    if not normalized_records:
        raise ValueError("Archive batch must contain at least one snapshot.")

    normalized_records.sort(key=lambda item: item[0])

    operation_ids = tuple(op_id for op_id, _ in normalized_records)
    records_bytes = b"".join(
        canonical_json_bytes(record) + b"\n" for _, record in normalized_records
    )
    records_sha256 = hashlib.sha256(records_bytes).hexdigest()

    manifest_data: dict[str, Any] = {
        "archive_batch_id": str(archive_batch_id),
        "schema_version": schema_version,
        "operation_ids": tuple(str(op_id) for op_id in operation_ids),
        "record_count": len(normalized_records),
        "records_sha256": records_sha256,
    }
    manifest_bytes = canonical_json_bytes(manifest_data)
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()

    archive_bytes = manifest_bytes + b"\n" + records_bytes
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()

    return SerializedArchiveBatch(
        archive_batch_id=archive_batch_id,
        schema_version=schema_version,
        operation_ids=operation_ids,
        record_count=len(normalized_records),
        manifest=MappingProxyType(manifest_data),
        manifest_bytes=manifest_bytes,
        records_bytes=records_bytes,
        archive_bytes=archive_bytes,
        records_sha256=records_sha256,
        manifest_sha256=manifest_sha256,
        archive_sha256=archive_sha256,
        archive_size_bytes=len(archive_bytes),
    )


__all__ = [
    "ARCHIVE_FORMAT_VERSION",
    "SerializedArchiveBatch",
    "build_upload_operation_snapshot",
    "calculate_snapshot_sha256",
    "canonical_json_bytes",
    "serialize_archive_batch",
]
