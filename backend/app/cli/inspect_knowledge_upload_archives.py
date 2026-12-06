"""Read-only operator CLI for inspecting manual-review upload archive batches."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

# Ensure backend root is on sys.path when invoked directly as a script.
_BACKEND_ROOT = str(Path(__file__).resolve().parents[2])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from sqlalchemy import case, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings as default_settings
from app.core.logging_config import configure_logging
from app.db.session import async_session_factory, engine
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
)
from app.services.knowledge_document_upload_archive_recovery import (
    VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
    WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
)
from app.services.knowledge_document_upload_archive_writer import (
    ARCHIVE_OBJECT_CONFLICT_ERROR_CODE,
    ARCHIVE_PAYLOAD_TOO_LARGE_ERROR_CODE,
    ARCHIVE_VALIDATION_ERROR_CODE,
)

logger = logging.getLogger("supportflow.cli.inspect_knowledge_upload_archives")

DEFAULT_INSPECT_LIMIT = 50
MAX_INSPECT_LIMIT = 100

EXIT_OK = 0
EXIT_DB_CONFIG_FAILURE = 1
EXIT_INVALID_ARGS = 2
EXIT_INTERRUPTED = 130

_SAFE_EVENT_DETAIL_KEYS: frozenset[str] = frozenset(
    {
        "stage",
        "error_code",
        "recovery_reason",
        "attempt_count",
        "verification_attempt_count",
        "max_attempts",
        "max_attempts_exhausted",
        "verification_attempts_exhausted",
        "retry_delay_seconds",
        "next_attempt_at",
        "record_count",
        "archive_size_bytes",
        "format_version",
        "item_count",
        "completed_item_count",
        "cleaned_item_count",
        "recovered_existing",
        "backfilled",
    }
)

_ALLOWED_STAGES: frozenset[str] = frozenset({"writer", "verifier"})

_ALLOWED_BATCH_STATUSES: frozenset[str] = frozenset(
    status.value for status in KnowledgeDocumentUploadArchiveBatchStatus
)

_ALLOWED_EVENT_TYPES: frozenset[str] = frozenset(
    event_type.value for event_type in KnowledgeDocumentUploadArchiveEventType
)

_ALLOWED_BATCH_REASONS: frozenset[str] = frozenset({"scheduled_retention"})

_ALLOWED_RECOVERY_REASONS: frozenset[str] = frozenset(
    {
        "writer_lease_expired_after_max_attempts",
        "verifier_lease_expired_after_max_attempts",
    }
)

_ALLOWED_ERROR_CODES: frozenset[str] = frozenset(
    {
        # Writer error codes
        ARCHIVE_OBJECT_CONFLICT_ERROR_CODE,
        ARCHIVE_VALIDATION_ERROR_CODE,
        ARCHIVE_PAYLOAD_TOO_LARGE_ERROR_CODE,
        "ArchiveWriteError",
        # Verifier integrity and fallback error codes
        "ArchiveVerificationError",
        "MalformedManifestJson",
        "MalformedRecordJson",
        "InvalidManifestType",
        "InvalidRecordType",
        "NonCanonicalManifestJson",
        "NonCanonicalRecordJson",
        "MissingExpectedArchiveMetadata",
        "ArchiveSizeMismatch",
        "ArchiveChecksumMismatch",
        "MalformedArchiveJsonl",
        "ManifestChecksumMismatch",
        "RecordsChecksumMismatch",
        "InvalidManifestSchema",
        "UnsupportedArchiveFormatVersion",
        "ManifestBatchIdMismatch",
        "ManifestRecordsChecksumMismatch",
        "ArchiveRecordCountMismatch",
        "InvalidManifestOperationIds",
        "InvalidManifestOperationOrder",
        "PersistedItemCountMismatch",
        "PersistedItemIntegrityError",
        "ArchiveOperationSetMismatch",
        "UnsupportedRecordSnapshotVersion",
        "InvalidRecordOperationId",
        "DuplicateOrInvalidRecordOperationId",
        "RecordOperationOrderMismatch",
        "RecordSnapshotChecksumMismatch",
        "RecordSnapshotMismatch",
        # Storage exception error codes persisted via _sanitize_error_code
        "StorageLimitExceededError",
        "InvalidStorageKeyError",
        "ObjectNotFoundError",
        "StorageError",
        "StorageOperationError",
        "StorageIntegrityError",
        "ObjectAlreadyExistsError",
        "OSError",
        # Recovery and cancellation error codes
        WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
        VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
        "CancelledError",
    }
)

_NON_NEGATIVE_INT_DETAIL_KEYS: frozenset[str] = frozenset(
    {
        "attempt_count",
        "verification_attempt_count",
        "max_attempts",
        "record_count",
        "archive_size_bytes",
        "format_version",
        "item_count",
        "completed_item_count",
        "cleaned_item_count",
    }
)

_BOOLEAN_DETAIL_KEYS: frozenset[str] = frozenset(
    {
        "max_attempts_exhausted",
        "verification_attempts_exhausted",
        "recovered_existing",
        "backfilled",
    }
)

_MAX_TIMESTAMP_LENGTH = 64
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class _BatchRecord(Protocol):
    id: UUID
    status: str
    last_error_code: str | None
    reason: str | None
    attempt_count: int
    verification_attempt_count: int
    item_count: int
    completed_item_count: int
    cleaned_item_count: int
    archive_size_bytes: int | None
    records_sha256: str | None
    manifest_sha256: str | None
    archive_sha256: str | None
    next_attempt_at: datetime | None
    verified_at: datetime | None
    purged_at: datetime | None
    created_at: datetime
    updated_at: datetime


class _EventRecord(Protocol):
    batch_id: UUID
    event_type: str
    created_at: datetime
    details: Any


class InvalidCLIArgumentsError(ValueError):
    """Raised when CLI arguments are invalid."""


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _validate_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0:
        return None
    return value


def _validate_retry_delay_seconds(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    min_delay = min(
        default_settings.UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS,
        default_settings.UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS,
    )
    max_delay = max(
        default_settings.UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS,
        default_settings.UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS,
    )
    if value < min_delay or value > max_delay:
        return None
    return value


def _validate_iso_timestamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > _MAX_TIMESTAMP_LENGTH:
        return None
    if "T" not in candidate and " " not in candidate:
        return None
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed.isoformat()


def _validate_allowed_str(value: Any, allowed: frozenset[str]) -> str | None:
    if not isinstance(value, str):
        return None
    return value if value in allowed else None


def _validate_sha256_hex(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return value if _SHA256_HEX_RE.fullmatch(value) else None


def _filter_safe_event_details(details: Any) -> dict[str, Any]:
    if not isinstance(details, dict):
        return {}

    sanitized: dict[str, Any] = {}
    for key in sorted(details):
        if key not in _SAFE_EVENT_DETAIL_KEYS:
            continue
        raw_value = details[key]
        if key == "stage":
            validated: Any = _validate_allowed_str(raw_value, _ALLOWED_STAGES)
        elif key == "error_code":
            validated = _validate_allowed_str(raw_value, _ALLOWED_ERROR_CODES)
        elif key == "recovery_reason":
            validated = _validate_allowed_str(raw_value, _ALLOWED_RECOVERY_REASONS)
        elif key in _NON_NEGATIVE_INT_DETAIL_KEYS:
            validated = _validate_non_negative_int(raw_value)
        elif key in _BOOLEAN_DETAIL_KEYS:
            validated = raw_value if isinstance(raw_value, bool) else None
        elif key == "retry_delay_seconds":
            validated = _validate_retry_delay_seconds(raw_value)
        elif key == "next_attempt_at":
            validated = _validate_iso_timestamp(raw_value)
        else:
            validated = None

        if validated is not None:
            sanitized[key] = validated

    return sanitized


def _derive_stage_and_recovery_reason(
    events: list[_EventRecord],
) -> tuple[str | None, str | None]:
    """Derive processing stage and recovery reason strictly from audit evidence."""
    stage: str | None = None
    recovery_reason: str | None = None

    for event in reversed(events):
        event_type = _validate_allowed_str(event.event_type, _ALLOWED_EVENT_TYPES)
        if event_type is None:
            continue
        details = event.details if isinstance(event.details, dict) else {}
        if stage is None and event_type in (
            KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value,
            KnowledgeDocumentUploadArchiveEventType.BATCH_FAILED.value,
        ):
            validated_stage = _validate_allowed_str(
                details.get("stage"), _ALLOWED_STAGES
            )
            if validated_stage is not None:
                stage = validated_stage

        if (
            recovery_reason is None
            and event_type
            == KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value
        ):
            validated_reason = _validate_allowed_str(
                details.get("recovery_reason"), _ALLOWED_RECOVERY_REASONS
            )
            if validated_reason is not None:
                recovery_reason = validated_reason

        if stage is not None and recovery_reason is not None:
            break

    return stage, recovery_reason


def _serialize_event_summary(
    event: _EventRecord,
) -> dict[str, Any]:
    return {
        "event_type": _validate_allowed_str(event.event_type, _ALLOWED_EVENT_TYPES),
        "created_at": event.created_at.isoformat(),
        "details": _filter_safe_event_details(event.details),
    }


def _serialize_batch_summary(
    batch: _BatchRecord,
    events: list[_EventRecord],
) -> dict[str, Any]:
    stage, recovery_reason = _derive_stage_and_recovery_reason(events)
    return {
        "batch_id": str(batch.id),
        "status": _validate_allowed_str(batch.status, _ALLOWED_BATCH_STATUSES),
        "stage": stage,
        "last_error_code": _validate_allowed_str(
            batch.last_error_code, _ALLOWED_ERROR_CODES
        ),
        "reason": _validate_allowed_str(batch.reason, _ALLOWED_BATCH_REASONS),
        "recovery_reason": recovery_reason,
        "attempt_count": _validate_non_negative_int(batch.attempt_count),
        "verification_attempt_count": _validate_non_negative_int(
            batch.verification_attempt_count
        ),
        "item_count": _validate_non_negative_int(batch.item_count),
        "completed_item_count": _validate_non_negative_int(batch.completed_item_count),
        "cleaned_item_count": _validate_non_negative_int(batch.cleaned_item_count),
        "archive_size_bytes": _validate_non_negative_int(batch.archive_size_bytes),
        "records_sha256": _validate_sha256_hex(batch.records_sha256),
        "manifest_sha256": _validate_sha256_hex(batch.manifest_sha256),
        "archive_sha256": _validate_sha256_hex(batch.archive_sha256),
        "next_attempt_at": _iso_or_none(batch.next_attempt_at),
        "verified_at": _iso_or_none(batch.verified_at),
        "purged_at": _iso_or_none(batch.purged_at),
        "created_at": batch.created_at.isoformat(),
        "updated_at": batch.updated_at.isoformat(),
        "events": [_serialize_event_summary(event) for event in events],
    }


def build_arg_parser() -> argparse.ArgumentParser:
    """Build argument parser for read-only manual-review archive inspection."""
    parser = argparse.ArgumentParser(
        prog="inspect_knowledge_upload_archives",
        description=(
            "Read-only operator CLI to inspect Knowledge Document upload archive "
            "batches in manual_review status."
        ),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_INSPECT_LIMIT,
        help=(
            f"Maximum number of manual_review batches to return "
            f"(default: {DEFAULT_INSPECT_LIMIT}, max: {MAX_INSPECT_LIMIT})."
        ),
    )
    parser.add_argument(
        "--batch-id",
        type=str,
        default=None,
        help="Optional archive batch UUID to inspect (only returned if in manual_review).",
    )
    return parser


def validate_args(args: argparse.Namespace) -> tuple[int, UUID | None]:
    """Validate --limit and optional --batch-id arguments."""
    if isinstance(args.limit, bool) or not isinstance(args.limit, int):
        raise InvalidCLIArgumentsError("--limit must be an integer.")
    if args.limit < 1 or args.limit > MAX_INSPECT_LIMIT:
        raise InvalidCLIArgumentsError(
            f"--limit must be between 1 and {MAX_INSPECT_LIMIT}."
        )

    batch_id: UUID | None = None
    if args.batch_id is not None:
        try:
            batch_id = UUID(args.batch_id)
        except ValueError as exc:
            raise InvalidCLIArgumentsError(
                "Invalid UUID passed to --batch-id."
            ) from exc

    return args.limit, batch_id


async def inspect_manual_review_archive_batches(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    limit: int = DEFAULT_INSPECT_LIMIT,
    batch_id: UUID | None = None,
) -> dict[str, Any]:
    """Query manual_review archive batches and chronological audit events."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit must be an integer.")
    if limit < 1 or limit > MAX_INSPECT_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_INSPECT_LIMIT}.")

    batch_model = KnowledgeDocumentUploadArchiveBatch
    event_model = KnowledgeDocumentUploadArchiveEvent

    predicates: list[Any] = [
        batch_model.status
        == KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value
    ]
    if batch_id is not None:
        predicates.append(batch_model.id == batch_id)

    batch_stmt = (
        select(
            batch_model.id,
            batch_model.status,
            batch_model.last_error_code,
            batch_model.reason,
            batch_model.attempt_count,
            batch_model.verification_attempt_count,
            batch_model.item_count,
            batch_model.completed_item_count,
            batch_model.cleaned_item_count,
            batch_model.archive_size_bytes,
            batch_model.records_sha256,
            batch_model.manifest_sha256,
            batch_model.archive_sha256,
            batch_model.next_attempt_at,
            batch_model.verified_at,
            batch_model.purged_at,
            batch_model.created_at,
            batch_model.updated_at,
        )
        .where(*predicates)
        .order_by(batch_model.updated_at.desc(), batch_model.id.asc())
        .limit(limit)
    )

    async with session_factory() as session:
        batches = list((await session.execute(batch_stmt)).all())
        events_by_batch: dict[UUID, list[_EventRecord]] = defaultdict(list)

        if batches:
            batch_ids = [batch.id for batch in batches]
            safe_details_expr = case(
                (event_model.details.is_(None), literal(None, type_=JSONB)),
                else_=func.jsonb_strip_nulls(
                    func.jsonb_build_object(
                        *[
                            arg
                            for key in sorted(_SAFE_EVENT_DETAIL_KEYS)
                            for arg in (key, event_model.details.op("->")(key))
                        ]
                    ),
                    type_=JSONB,
                ),
            ).label("details")
            event_stmt = (
                select(
                    event_model.batch_id,
                    event_model.event_type,
                    event_model.created_at,
                    safe_details_expr,
                )
                .where(event_model.batch_id.in_(batch_ids))
                .order_by(event_model.created_at.asc(), event_model.id.asc())
            )
            events = list((await session.execute(event_stmt)).all())
            for event in events:
                events_by_batch[event.batch_id].append(event)

    serialized_batches = [
        _serialize_batch_summary(batch, events_by_batch[batch.id]) for batch in batches
    ]

    return {
        "status": KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
        "limit": limit,
        "requested_batch_id": str(batch_id) if batch_id is not None else None,
        "count": len(serialized_batches),
        "batches": serialized_batches,
    }


async def _run_cli(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    limit: int,
    batch_id: UUID | None,
    dispose_engine: bool,
) -> dict[str, Any]:
    try:
        return await inspect_manual_review_archive_batches(
            session_factory=session_factory,
            limit=limit,
            batch_id=batch_id,
        )
    finally:
        if dispose_engine:
            await engine.dispose()


def main(
    argv: list[str] | None = None,
    *,
    session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
    dispose_engine: bool = True,
) -> int:
    """CLI entrypoint outputting read-only structured JSON for manual-review batches."""
    configure_logging(debug=default_settings.DEBUG)
    parser = build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_INVALID_ARGS

    try:
        limit, batch_id = validate_args(args)
    except InvalidCLIArgumentsError as exc:
        logger.error("Invalid archive inspection CLI arguments: %s", exc)
        return EXIT_INVALID_ARGS

    try:
        payload = asyncio.run(
            _run_cli(
                session_factory=session_factory,
                limit=limit,
                batch_id=batch_id,
                dispose_engine=dispose_engine,
            )
        )
    except KeyboardInterrupt:
        logger.error("Archive inspection interrupted.")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        logger.error("Archive inspection CLI failed: %s", type(exc).__name__)
        return EXIT_DB_CONFIG_FAILURE

    print(json.dumps(payload))
    return EXIT_OK


__all__ = [
    "DEFAULT_INSPECT_LIMIT",
    "EXIT_DB_CONFIG_FAILURE",
    "EXIT_INTERRUPTED",
    "EXIT_INVALID_ARGS",
    "EXIT_OK",
    "MAX_INSPECT_LIMIT",
    "InvalidCLIArgumentsError",
    "build_arg_parser",
    "inspect_manual_review_archive_batches",
    "main",
    "validate_args",
]

if __name__ == "__main__":
    sys.exit(main())
