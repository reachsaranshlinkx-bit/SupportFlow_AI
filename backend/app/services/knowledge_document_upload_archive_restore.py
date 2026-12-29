"""Pure validation and conversion for archived upload-operation snapshots."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.models.knowledge_upload import KnowledgeDocumentUploadOperationStatus
from app.services.knowledge_document_upload_archive_format import ARCHIVE_FORMAT_VERSION

_LOWERCASE_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_CANONICAL_UTC_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$"
)

_MAX_STORAGE_KEY_LENGTH = 512
_MAX_ORIGINAL_FILENAME_LENGTH = 255
_MAX_MIME_TYPE_LENGTH = 128
_MAX_ERROR_CODE_LENGTH = 128
_PG_INTEGER_MAX = 2_147_483_647
_PG_BIGINT_MAX = 9_223_372_036_854_775_807

_ALLOWED_RESTORE_STATUSES: frozenset[str] = frozenset(
    {
        KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        KnowledgeDocumentUploadOperationStatus.CLEANED.value,
    }
)

_REQUIRED_SNAPSHOT_KEYS: frozenset[str] = frozenset(
    {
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
)

_ALLOWED_SNAPSHOT_KEYS: frozenset[str] = _REQUIRED_SNAPSHOT_KEYS

_FORBIDDEN_NON_NULL_FIELDS: tuple[str, ...] = (
    "next_attempt_at",
    "upload_lease_token",
    "upload_lease_expires_at",
    "recovery_lease_token",
    "recovery_lease_expires_at",
)


class ArchiveSnapshotValidationError(ValueError):
    """Raised when an archived upload-operation snapshot fails validation."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class ValidatedUploadOperationSnapshot:
    """Validated, typed representation of one archived upload operation."""

    snapshot_version: int
    operation_id: UUID
    workspace_id: UUID
    knowledge_base_id: UUID
    actor_user_id: UUID | None
    document_id: UUID | None
    version_id: UUID | None
    storage_key: str
    original_filename: str
    mime_type: str
    size_bytes: int
    source_file_sha256: str | None
    status: str
    attempt_count: int
    last_attempt_at: datetime | None
    last_error_code: str | None
    completed_at: datetime | None
    cleaned_at: datetime | None
    created_at: datetime
    updated_at: datetime


def _parse_uuid(value: Any, *, field_name: str, required: bool) -> UUID | None:
    if value is None:
        if required:
            raise ArchiveSnapshotValidationError(
                "MissingRequiredSnapshotField",
                f"Archive snapshot is missing required UUID field '{field_name}'.",
            )
        return None
    if not isinstance(value, str):
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotUuid",
            f"Archive snapshot has invalid UUID type for '{field_name}'.",
        )
    if len(value) != 36:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotUuid",
            f"Archive snapshot has invalid UUID for '{field_name}'.",
        )
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotUuid",
            f"Archive snapshot has invalid UUID for '{field_name}'.",
        ) from exc
    if str(parsed) != value:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotUuid",
            f"Archive snapshot UUID for '{field_name}' must be canonical lowercase.",
        )
    return parsed


def _parse_aware_timestamp(
    value: Any, *, field_name: str, required: bool
) -> datetime | None:
    if value is None:
        if required:
            raise ArchiveSnapshotValidationError(
                "MissingRequiredSnapshotField",
                f"Archive snapshot is missing required timestamp '{field_name}'.",
            )
        return None

    if not isinstance(value, str):
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotTimestamp",
            f"Archive snapshot has invalid timestamp type for '{field_name}'.",
        )

    if _CANONICAL_UTC_TIMESTAMP_RE.fullmatch(value) is None:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotTimestamp",
            f"Archive snapshot timestamp '{field_name}' must be canonical UTC with microsecond precision.",
        )

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotTimestamp",
            f"Archive snapshot has invalid timestamp for '{field_name}'.",
        ) from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotTimestamp",
            f"Archive snapshot timestamp '{field_name}' must be timezone-aware.",
        )

    return parsed.astimezone(UTC)


def _parse_string(
    value: Any,
    *,
    field_name: str,
    max_length: int,
    required: bool,
    allow_blank: bool = False,
) -> str | None:
    if value is None:
        if required:
            raise ArchiveSnapshotValidationError(
                "MissingRequiredSnapshotField",
                f"Archive snapshot is missing required string field '{field_name}'.",
            )
        return None

    if not isinstance(value, str):
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotString",
            f"Archive snapshot field '{field_name}' must be a string.",
        )

    if not allow_blank and not value.strip():
        raise ArchiveSnapshotValidationError(
            "BlankSnapshotString",
            f"Archive snapshot field '{field_name}' must not be blank.",
        )

    if len(value) > max_length:
        raise ArchiveSnapshotValidationError(
            "SnapshotStringTooLong",
            f"Archive snapshot field '{field_name}' exceeds maximum length {max_length}.",
        )

    return value


def _parse_int(value: Any, *, field_name: str, min_value: int, max_value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotInteger",
            f"Archive snapshot field '{field_name}' must be an integer.",
        )
    if value < min_value or value > max_value:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotIntegerRange",
            f"Archive snapshot field '{field_name}' must be between {min_value} and {max_value}.",
        )
    return value


def _parse_sha256(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _LOWERCASE_SHA256_RE.fullmatch(value) is None:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotSha256",
            f"Archive snapshot field '{field_name}' must be a 64-char lowercase hex SHA-256.",
        )
    return value


def validate_upload_operation_snapshot(
    snapshot: Mapping[str, Any],
) -> ValidatedUploadOperationSnapshot:
    """Validate one archived upload-operation snapshot without mutating input."""
    if not isinstance(snapshot, Mapping):
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotType",
            "Archive snapshot must be a mapping.",
        )

    if any(not isinstance(key, str) for key in snapshot):
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotKeyType",
            "Archive snapshot keys must be strings.",
        )

    keys = set(snapshot.keys())
    missing_keys = sorted(_REQUIRED_SNAPSHOT_KEYS - keys)
    if missing_keys:
        raise ArchiveSnapshotValidationError(
            "MissingRequiredSnapshotField",
            f"Archive snapshot is missing required field '{missing_keys[0]}'.",
        )

    if keys - _ALLOWED_SNAPSHOT_KEYS:
        raise ArchiveSnapshotValidationError(
            "UnexpectedSnapshotField",
            "Archive snapshot contains unexpected fields.",
        )

    raw_version = snapshot.get("snapshot_version")
    if (
        isinstance(raw_version, bool)
        or not isinstance(raw_version, int)
        or raw_version != ARCHIVE_FORMAT_VERSION
    ):
        raise ArchiveSnapshotValidationError(
            "UnsupportedSnapshotVersion",
            "Archive snapshot_version is unsupported.",
        )

    for forbidden_field in _FORBIDDEN_NON_NULL_FIELDS:
        if snapshot.get(forbidden_field) is not None:
            raise ArchiveSnapshotValidationError(
                "ActiveLeaseOrRetryPresent",
                f"Archived snapshot field '{forbidden_field}' must be null.",
            )

    raw_status = snapshot.get("status")
    if not isinstance(raw_status, str) or raw_status not in _ALLOWED_RESTORE_STATUSES:
        raise ArchiveSnapshotValidationError(
            "InvalidSnapshotStatus",
            "Archive snapshot status must be 'completed' or 'cleaned'.",
        )

    operation_id = _parse_uuid(
        snapshot.get("operation_id"), field_name="operation_id", required=True
    )
    workspace_id = _parse_uuid(
        snapshot.get("workspace_id"), field_name="workspace_id", required=True
    )
    knowledge_base_id = _parse_uuid(
        snapshot.get("knowledge_base_id"),
        field_name="knowledge_base_id",
        required=True,
    )
    actor_user_id = _parse_uuid(
        snapshot.get("actor_user_id"), field_name="actor_user_id", required=False
    )
    document_id = _parse_uuid(
        snapshot.get("document_id"), field_name="document_id", required=False
    )
    version_id = _parse_uuid(
        snapshot.get("version_id"), field_name="version_id", required=False
    )

    if (document_id is None) != (version_id is None):
        raise ArchiveSnapshotValidationError(
            "InvalidDocumentVersionPairing",
            "Archive snapshot document_id and version_id must both be set or both be null.",
        )

    storage_key = _parse_string(
        snapshot.get("storage_key"),
        field_name="storage_key",
        max_length=_MAX_STORAGE_KEY_LENGTH,
        required=True,
    )
    original_filename = _parse_string(
        snapshot.get("original_filename"),
        field_name="original_filename",
        max_length=_MAX_ORIGINAL_FILENAME_LENGTH,
        required=True,
    )
    mime_type = _parse_string(
        snapshot.get("mime_type"),
        field_name="mime_type",
        max_length=_MAX_MIME_TYPE_LENGTH,
        required=True,
    )
    last_error_code = _parse_string(
        snapshot.get("last_error_code"),
        field_name="last_error_code",
        max_length=_MAX_ERROR_CODE_LENGTH,
        required=False,
        allow_blank=True,
    )

    size_bytes = _parse_int(
        snapshot.get("size_bytes"),
        field_name="size_bytes",
        min_value=1,
        max_value=_PG_BIGINT_MAX,
    )
    attempt_count = _parse_int(
        snapshot.get("attempt_count"),
        field_name="attempt_count",
        min_value=0,
        max_value=_PG_INTEGER_MAX,
    )
    source_file_sha256 = _parse_sha256(
        snapshot.get("source_file_sha256"), field_name="source_file_sha256"
    )

    last_attempt_at = _parse_aware_timestamp(
        snapshot.get("last_attempt_at"), field_name="last_attempt_at", required=False
    )
    completed_at = _parse_aware_timestamp(
        snapshot.get("completed_at"), field_name="completed_at", required=False
    )
    cleaned_at = _parse_aware_timestamp(
        snapshot.get("cleaned_at"), field_name="cleaned_at", required=False
    )
    created_at = _parse_aware_timestamp(
        snapshot.get("created_at"), field_name="created_at", required=True
    )
    updated_at = _parse_aware_timestamp(
        snapshot.get("updated_at"), field_name="updated_at", required=True
    )

    if raw_status == KnowledgeDocumentUploadOperationStatus.COMPLETED.value:
        if (
            completed_at is None
            or cleaned_at is not None
            or document_id is None
            or version_id is None
            or source_file_sha256 is None
        ):
            raise ArchiveSnapshotValidationError(
                "InconsistentCompletedLifecycle",
                "COMPLETED snapshot requires completed_at, document_id, version_id, and source_file_sha256, and must have null cleaned_at.",
            )
    elif raw_status == KnowledgeDocumentUploadOperationStatus.CLEANED.value and (
        cleaned_at is None
        or completed_at is not None
        or document_id is not None
        or version_id is not None
    ):
        raise ArchiveSnapshotValidationError(
            "InconsistentCleanedLifecycle",
            "CLEANED snapshot requires cleaned_at and must have null completed_at, document_id, and version_id.",
        )

    assert operation_id is not None
    assert workspace_id is not None
    assert knowledge_base_id is not None
    assert storage_key is not None
    assert original_filename is not None
    assert mime_type is not None
    assert created_at is not None
    assert updated_at is not None

    return ValidatedUploadOperationSnapshot(
        snapshot_version=raw_version,
        operation_id=operation_id,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        actor_user_id=actor_user_id,
        document_id=document_id,
        version_id=version_id,
        storage_key=storage_key,
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        source_file_sha256=source_file_sha256,
        status=raw_status,
        attempt_count=attempt_count,
        last_attempt_at=last_attempt_at,
        last_error_code=last_error_code,
        completed_at=completed_at,
        cleaned_at=cleaned_at,
        created_at=created_at,
        updated_at=updated_at,
    )


def validated_snapshot_to_operation_kwargs(
    validated: ValidatedUploadOperationSnapshot,
) -> dict[str, Any]:
    """Convert a validated snapshot into KnowledgeDocumentUploadOperation kwargs."""
    return {
        "id": validated.operation_id,
        "workspace_id": validated.workspace_id,
        "knowledge_base_id": validated.knowledge_base_id,
        "actor_user_id": validated.actor_user_id,
        "document_id": validated.document_id,
        "version_id": validated.version_id,
        "storage_key": validated.storage_key,
        "original_filename": validated.original_filename,
        "mime_type": validated.mime_type,
        "size_bytes": validated.size_bytes,
        "source_file_sha256": validated.source_file_sha256,
        "status": validated.status,
        "attempt_count": validated.attempt_count,
        "last_attempt_at": validated.last_attempt_at,
        "next_attempt_at": None,
        "last_error_code": validated.last_error_code,
        "upload_lease_token": None,
        "upload_lease_expires_at": None,
        "recovery_lease_token": None,
        "recovery_lease_expires_at": None,
        "completed_at": validated.completed_at,
        "cleaned_at": validated.cleaned_at,
        "created_at": validated.created_at,
        "updated_at": validated.updated_at,
    }


def snapshot_to_upload_operation_kwargs(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and convert an archived snapshot into model constructor kwargs."""
    validated = validate_upload_operation_snapshot(snapshot)
    return validated_snapshot_to_operation_kwargs(validated)


__all__ = [
    "ArchiveSnapshotValidationError",
    "ValidatedUploadOperationSnapshot",
    "snapshot_to_upload_operation_kwargs",
    "validate_upload_operation_snapshot",
    "validated_snapshot_to_operation_kwargs",
]
