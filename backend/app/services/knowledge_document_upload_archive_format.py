"""Canonical snapshot serialization for knowledge upload archives."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)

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


__all__ = [
    "ARCHIVE_FORMAT_VERSION",
    "build_upload_operation_snapshot",
    "calculate_snapshot_sha256",
    "canonical_json_bytes",
]
