"""Transactional database restoration service for verified purged archive batches."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeSourceType,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.services.knowledge_document_upload_archive_batch import (
    validate_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_format import (
    calculate_snapshot_sha256,
)
from app.services.knowledge_document_upload_archive_restore import (
    ArchiveSnapshotValidationError,
    snapshot_to_upload_operation_kwargs,
)
from app.services.knowledge_document_upload_archive_verifier import (
    ArchiveIntegrityVerificationError,
    verify_archive_payload,
)
from app.services.knowledge_document_upload_archive_writer import (
    DEFAULT_ARCHIVE_CHUNK_SIZE,
)
from app.services.storage.base import StorageBackend
from app.services.storage.exceptions import (
    InvalidStorageKeyError,
    ObjectNotFoundError,
    StorageError,
    StorageLimitExceededError,
)

logger = logging.getLogger("supportflow.knowledge_upload_archive_restoration")

_COMPARED_OPERATION_FIELDS: tuple[str, ...] = (
    "id",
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
)

_DATETIME_COMPARE_FIELDS: frozenset[str] = frozenset(
    {
        "last_attempt_at",
        "next_attempt_at",
        "upload_lease_expires_at",
        "recovery_lease_expires_at",
        "completed_at",
        "cleaned_at",
        "created_at",
        "updated_at",
    }
)


class UploadArchiveRestorationOutcome(StrEnum):
    """Stable service outcomes for archive batch database restoration."""

    DRY_RUN_READY = "dry_run_ready"
    RESTORED = "restored"
    ALREADY_RESTORED = "already_restored"
    BATCH_NOT_FOUND = "batch_not_found"
    INELIGIBLE_STATUS = "ineligible_status"
    VERIFICATION_FAILED = "verification_failed"
    STORAGE_ERROR = "storage_error"
    SNAPSHOT_VALIDATION_FAILED = "snapshot_validation_failed"
    REFERENCE_INTEGRITY_ERROR = "reference_integrity_error"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class UploadArchiveRestorationConfig:
    """Validated bounded-read settings for archive batch restoration."""

    max_archive_bytes: int = 50 * 1024 * 1024
    chunk_size: int = DEFAULT_ARCHIVE_CHUNK_SIZE

    def __post_init__(self) -> None:
        if isinstance(self.max_archive_bytes, bool) or not isinstance(
            self.max_archive_bytes, int
        ):
            raise TypeError("max_archive_bytes must be an integer.")
        if self.max_archive_bytes <= 0:
            raise ValueError("max_archive_bytes must be a positive integer.")
        if isinstance(self.chunk_size, bool) or not isinstance(self.chunk_size, int):
            raise TypeError("chunk_size must be an integer.")
        if self.chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")

    @classmethod
    def from_settings(cls, settings_obj: Settings) -> UploadArchiveRestorationConfig:
        """Build restoration configuration from application settings."""
        return cls(max_archive_bytes=settings_obj.UPLOAD_ARCHIVE_MAX_BYTES)


@dataclass(frozen=True, slots=True)
class UploadArchiveRestorationResult:
    """Typed summary of restoring one purged archive batch."""

    outcome: UploadArchiveRestorationOutcome
    batch_id: UUID
    status: str | None = None
    total_item_count: int = 0
    restored_count: int = 0
    already_restored_count: int = 0
    actor_references_cleared_count: int = 0
    error_code: str | None = None
    restored_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class _LoadedArchiveBatch:
    id: UUID
    status: str
    archive_key: str
    format_version: int
    item_count: int
    archive_size_bytes: int | None
    records_sha256: str | None
    manifest_sha256: str | None
    archive_sha256: str | None


@dataclass(frozen=True, slots=True)
class _VerifiedBatchContext:
    loaded_batch: _LoadedArchiveBatch
    verified_items_data: list[tuple[UUID, str, dict[str, Any]]]
    operation_kwargs_list: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class _RestorationPlan:
    to_insert_kwargs: list[dict[str, Any]]
    already_restored_count: int
    actor_references_cleared_count: int
    effective_event_actor_id: UUID | None


def _reject_json_constant(constant: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {constant}")


def _validate_aware_now(value: datetime | None) -> datetime:
    if value is None:
        raise RuntimeError("Unable to determine the archive restoration clock.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Archive restoration clock must be timezone-aware.")
    return value.astimezone(UTC)


async def _read_archive_bytes_bounded(
    *,
    storage: StorageBackend,
    archive_key: str,
    max_bytes: int,
    chunk_size: int,
) -> bytes:
    validate_archive_storage_key(archive_key)
    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in storage.open_read(archive_key, chunk_size=chunk_size):
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise StorageLimitExceededError(
                "Stored archive exceeds configured maximum restoration size."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _parse_and_validate_record_kwargs(
    archive_bytes: bytes,
) -> list[dict[str, Any]]:
    lines = archive_bytes[:-1].split(b"\n")
    record_lines = lines[1:]
    parsed_kwargs: list[dict[str, Any]] = []
    for line_bytes in record_lines:
        decoded = line_bytes.decode("utf-8")
        record = json.loads(decoded, parse_constant=_reject_json_constant)
        parsed_kwargs.append(snapshot_to_upload_operation_kwargs(record))
    return parsed_kwargs


_NAIVE_DATETIME = object()


def _normalize_field_value(field: str, value: Any) -> Any:
    if field in _DATETIME_COMPARE_FIELDS and isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return _NAIVE_DATETIME
        return value.astimezone(UTC)
    return value


def _operations_match(
    existing: KnowledgeDocumentUploadOperation,
    expected_kwargs: dict[str, Any],
) -> bool:
    for field in _COMPARED_OPERATION_FIELDS:
        existing_val = _normalize_field_value(field, getattr(existing, field))
        if existing_val is _NAIVE_DATETIME:
            return False
        expected_val = _normalize_field_value(field, expected_kwargs[field])
        if existing_val != expected_val:
            return False
    return True


def _version_matches_operation(
    version: KnowledgeDocumentVersion,
    op_kwargs: dict[str, Any],
) -> bool:
    return (
        str(version.source_type) == KnowledgeSourceType.UPLOAD.value
        and version.storage_key == op_kwargs["storage_key"]
        and version.original_filename == op_kwargs["original_filename"]
        and version.mime_type == op_kwargs["mime_type"]
        and version.size_bytes == op_kwargs["size_bytes"]
        and version.source_file_sha256 == op_kwargs["source_file_sha256"]
    )


async def _load_batch_and_items_readonly(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: UUID,
) -> tuple[_LoadedArchiveBatch | None, list[KnowledgeDocumentUploadArchiveItem]]:
    async with session_factory() as session:
        batch = await session.scalar(
            select(KnowledgeDocumentUploadArchiveBatch).where(
                KnowledgeDocumentUploadArchiveBatch.id == batch_id
            )
        )
        if batch is None:
            return None, []

        loaded_batch = _LoadedArchiveBatch(
            id=batch.id,
            status=str(batch.status),
            archive_key=batch.archive_key,
            format_version=batch.format_version,
            item_count=batch.item_count,
            archive_size_bytes=batch.archive_size_bytes,
            records_sha256=batch.records_sha256,
            manifest_sha256=batch.manifest_sha256,
            archive_sha256=batch.archive_sha256,
        )
        if (
            loaded_batch.status
            != KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
        ):
            return loaded_batch, []

        items = list(
            (
                await session.scalars(
                    select(KnowledgeDocumentUploadArchiveItem)
                    .where(KnowledgeDocumentUploadArchiveItem.batch_id == batch_id)
                    .order_by(KnowledgeDocumentUploadArchiveItem.operation_id.asc())
                )
            ).all()
        )
        return loaded_batch, items


async def _prepare_verified_batch_context(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    batch_id: UUID,
    config: UploadArchiveRestorationConfig,
) -> _VerifiedBatchContext | UploadArchiveRestorationResult:
    loaded_batch, initial_items = await _load_batch_and_items_readonly(
        session_factory=session_factory,
        batch_id=batch_id,
    )
    if loaded_batch is None:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.BATCH_NOT_FOUND,
            batch_id=batch_id,
            error_code="ArchiveBatchNotFound",
        )

    if loaded_batch.status != KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.INELIGIBLE_STATUS,
            batch_id=batch_id,
            status=loaded_batch.status,
            error_code="ArchiveBatchNotPurged",
        )

    try:
        archive_bytes = await _read_archive_bytes_bounded(
            storage=storage,
            archive_key=loaded_batch.archive_key,
            max_bytes=config.max_archive_bytes,
            chunk_size=config.chunk_size,
        )
    except StorageLimitExceededError:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            error_code="StorageLimitExceededError",
        )
    except InvalidStorageKeyError:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            error_code="InvalidStorageKeyError",
        )
    except (ObjectNotFoundError, StorageError, OSError) as exc:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.STORAGE_ERROR,
            batch_id=batch_id,
            status=loaded_batch.status,
            error_code=type(exc).__name__[:128] or "StorageError",
        )

    try:
        verify_archive_payload(
            archive_bytes=archive_bytes,
            expected_batch_id=loaded_batch.id,
            expected_format_version=loaded_batch.format_version,
            expected_item_count=loaded_batch.item_count,
            expected_archive_size_bytes=loaded_batch.archive_size_bytes,
            expected_records_sha256=loaded_batch.records_sha256,
            expected_manifest_sha256=loaded_batch.manifest_sha256,
            expected_archive_sha256=loaded_batch.archive_sha256,
            persisted_items=initial_items,
        )
    except ArchiveIntegrityVerificationError as exc:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            error_code=exc.error_code,
        )

    try:
        operation_kwargs_list = _parse_and_validate_record_kwargs(archive_bytes)
    except ArchiveSnapshotValidationError as exc:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.SNAPSHOT_VALIDATION_FAILED,
            batch_id=batch_id,
            status=loaded_batch.status,
            error_code=exc.error_code,
        )

    verified_items_data = [
        (item.operation_id, item.snapshot_sha256, dict(item.snapshot))
        for item in initial_items
    ]
    return _VerifiedBatchContext(
        loaded_batch=loaded_batch,
        verified_items_data=verified_items_data,
        operation_kwargs_list=operation_kwargs_list,
    )


async def _evaluate_restoration_plan(
    session: AsyncSession,
    *,
    batch_id: UUID,
    batch_status: str,
    operation_kwargs_list: list[dict[str, Any]],
    actor_user_id: UUID | None,
) -> _RestorationPlan | UploadArchiveRestorationResult:
    total_item_count = len(operation_kwargs_list)

    workspace_ids = {op["workspace_id"] for op in operation_kwargs_list}
    existing_workspaces = set(
        (
            await session.scalars(
                select(Workspace.id).where(Workspace.id.in_(workspace_ids))
            )
        ).all()
    )
    if existing_workspaces != workspace_ids:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR,
            batch_id=batch_id,
            status=batch_status,
            total_item_count=total_item_count,
            error_code="MissingWorkspaceReference",
        )

    kb_ids = {op["knowledge_base_id"] for op in operation_kwargs_list}
    kb_rows = (
        await session.execute(
            select(KnowledgeBase.id, KnowledgeBase.workspace_id).where(
                KnowledgeBase.id.in_(kb_ids)
            )
        )
    ).all()
    kb_ws_by_id = {row.id: row.workspace_id for row in kb_rows}
    for op in operation_kwargs_list:
        if kb_ws_by_id.get(op["knowledge_base_id"]) != op["workspace_id"]:
            return UploadArchiveRestorationResult(
                outcome=UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR,
                batch_id=batch_id,
                status=batch_status,
                total_item_count=total_item_count,
                error_code="MissingKnowledgeBaseReference",
            )

    completed_ops = [
        op
        for op in operation_kwargs_list
        if op["status"] == KnowledgeDocumentUploadOperationStatus.COMPLETED.value
    ]
    if completed_ops:
        doc_ids = {op["document_id"] for op in completed_ops}
        doc_rows = (
            await session.execute(
                select(
                    KnowledgeDocument.id,
                    KnowledgeDocument.workspace_id,
                    KnowledgeDocument.knowledge_base_id,
                ).where(KnowledgeDocument.id.in_(doc_ids))
            )
        ).all()
        doc_by_id = {row.id: row for row in doc_rows}

        version_ids = {op["version_id"] for op in completed_ops}
        versions = list(
            (
                await session.scalars(
                    select(KnowledgeDocumentVersion).where(
                        KnowledgeDocumentVersion.id.in_(version_ids)
                    )
                )
            ).all()
        )
        version_by_id = {ver.id: ver for ver in versions}

        for op in completed_ops:
            doc = doc_by_id.get(op["document_id"])
            if (
                doc is None
                or doc.workspace_id != op["workspace_id"]
                or doc.knowledge_base_id != op["knowledge_base_id"]
            ):
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR,
                    batch_id=batch_id,
                    status=batch_status,
                    total_item_count=total_item_count,
                    error_code="InvalidDocumentReference",
                )

            version = version_by_id.get(op["version_id"])
            if (
                version is None
                or version.workspace_id != op["workspace_id"]
                or version.document_id != op["document_id"]
            ):
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR,
                    batch_id=batch_id,
                    status=batch_status,
                    total_item_count=total_item_count,
                    error_code="InvalidVersionReference",
                )

            if not _version_matches_operation(version, op):
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.REFERENCE_INTEGRITY_ERROR,
                    batch_id=batch_id,
                    status=batch_status,
                    total_item_count=total_item_count,
                    error_code="VersionMetadataMismatch",
                )

    actor_ids = {
        op["actor_user_id"]
        for op in operation_kwargs_list
        if op["actor_user_id"] is not None
    }
    if actor_user_id is not None:
        actor_ids.add(actor_user_id)
    existing_actors: set[UUID] = set()
    if actor_ids:
        existing_actors = set(
            (await session.scalars(select(User.id).where(User.id.in_(actor_ids)))).all()
        )
    effective_event_actor_id = (
        actor_user_id
        if actor_user_id is not None and actor_user_id in existing_actors
        else None
    )

    actor_references_cleared_count = 0
    adjusted_ops: list[dict[str, Any]] = []
    for op in operation_kwargs_list:
        op_copy = dict(op)
        actor_id = op_copy["actor_user_id"]
        if actor_id is not None and actor_id not in existing_actors:
            op_copy["actor_user_id"] = None
            actor_references_cleared_count += 1
        adjusted_ops.append(op_copy)

    op_ids = [op["id"] for op in adjusted_ops]
    storage_keys = [op["storage_key"] for op in adjusted_ops]
    existing_ops = list(
        (
            await session.scalars(
                select(KnowledgeDocumentUploadOperation).where(
                    or_(
                        KnowledgeDocumentUploadOperation.id.in_(op_ids),
                        KnowledgeDocumentUploadOperation.storage_key.in_(storage_keys),
                    )
                )
            )
        ).all()
    )
    existing_by_id = {op.id: op for op in existing_ops}
    existing_by_key = {op.storage_key: op for op in existing_ops}

    to_insert_kwargs: list[dict[str, Any]] = []
    already_restored_count = 0

    for op_kwargs in adjusted_ops:
        existing_key_owner = existing_by_key.get(op_kwargs["storage_key"])
        if existing_key_owner is not None and existing_key_owner.id != op_kwargs["id"]:
            return UploadArchiveRestorationResult(
                outcome=UploadArchiveRestorationOutcome.CONFLICT,
                batch_id=batch_id,
                status=batch_status,
                total_item_count=total_item_count,
                error_code="StorageKeyConflict",
            )

        existing_op = existing_by_id.get(op_kwargs["id"])
        if existing_op is not None:
            if _operations_match(existing_op, op_kwargs):
                already_restored_count += 1
                continue
            return UploadArchiveRestorationResult(
                outcome=UploadArchiveRestorationOutcome.CONFLICT,
                batch_id=batch_id,
                status=batch_status,
                total_item_count=total_item_count,
                error_code="UploadOperationConflict",
            )

        to_insert_kwargs.append(op_kwargs)

    return _RestorationPlan(
        to_insert_kwargs=to_insert_kwargs,
        already_restored_count=already_restored_count,
        actor_references_cleared_count=actor_references_cleared_count,
        effective_event_actor_id=effective_event_actor_id,
    )


async def preview_purged_archive_batch_restoration(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    batch_id: UUID,
    config: UploadArchiveRestorationConfig | None = None,
    actor_user_id: UUID | None = None,
) -> UploadArchiveRestorationResult:
    """Strictly read-only dry-run preflight for restoring one purged archive batch."""
    effective_config = config or UploadArchiveRestorationConfig()
    prepared = await _prepare_verified_batch_context(
        session_factory=session_factory,
        storage=storage,
        batch_id=batch_id,
        config=effective_config,
    )
    if isinstance(prepared, UploadArchiveRestorationResult):
        return prepared

    total_item_count = len(prepared.operation_kwargs_list)
    async with session_factory() as session:
        plan = await _evaluate_restoration_plan(
            session,
            batch_id=batch_id,
            batch_status=prepared.loaded_batch.status,
            operation_kwargs_list=prepared.operation_kwargs_list,
            actor_user_id=actor_user_id,
        )
        if isinstance(plan, UploadArchiveRestorationResult):
            return plan

    if not plan.to_insert_kwargs:
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.ALREADY_RESTORED,
            batch_id=batch_id,
            status=prepared.loaded_batch.status,
            total_item_count=total_item_count,
            restored_count=0,
            already_restored_count=plan.already_restored_count,
            actor_references_cleared_count=plan.actor_references_cleared_count,
        )

    return UploadArchiveRestorationResult(
        outcome=UploadArchiveRestorationOutcome.DRY_RUN_READY,
        batch_id=batch_id,
        status=prepared.loaded_batch.status,
        total_item_count=total_item_count,
        restored_count=len(plan.to_insert_kwargs),
        already_restored_count=plan.already_restored_count,
        actor_references_cleared_count=plan.actor_references_cleared_count,
    )


async def restore_purged_archive_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    batch_id: UUID,
    config: UploadArchiveRestorationConfig | None = None,
    actor_user_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchiveRestorationResult:
    """Verify a purged archive batch and restore missing upload operations."""
    effective_config = config or UploadArchiveRestorationConfig()
    prepared = await _prepare_verified_batch_context(
        session_factory=session_factory,
        storage=storage,
        batch_id=batch_id,
        config=effective_config,
    )
    if isinstance(prepared, UploadArchiveRestorationResult):
        return prepared

    loaded_batch = prepared.loaded_batch
    verified_items_data = prepared.verified_items_data
    operation_kwargs_list = prepared.operation_kwargs_list
    total_item_count = len(operation_kwargs_list)

    try:
        async with session_factory() as session, session.begin():
            locked_batch = await session.scalar(
                select(KnowledgeDocumentUploadArchiveBatch)
                .where(KnowledgeDocumentUploadArchiveBatch.id == batch_id)
                .with_for_update()
            )
            if locked_batch is None:
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.BATCH_NOT_FOUND,
                    batch_id=batch_id,
                    error_code="ArchiveBatchNotFound",
                )

            if (
                str(locked_batch.status)
                != KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
            ):
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.INELIGIBLE_STATUS,
                    batch_id=batch_id,
                    status=str(locked_batch.status),
                    error_code="ArchiveBatchNotPurged",
                )

            if (
                locked_batch.archive_key != loaded_batch.archive_key
                or locked_batch.format_version != loaded_batch.format_version
                or locked_batch.item_count != loaded_batch.item_count
                or locked_batch.archive_size_bytes != loaded_batch.archive_size_bytes
                or locked_batch.records_sha256 != loaded_batch.records_sha256
                or locked_batch.manifest_sha256 != loaded_batch.manifest_sha256
                or locked_batch.archive_sha256 != loaded_batch.archive_sha256
            ):
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
                    batch_id=batch_id,
                    status=str(locked_batch.status),
                    error_code="ArchiveBatchChangedDuringRestore",
                )

            locked_items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem)
                        .where(KnowledgeDocumentUploadArchiveItem.batch_id == batch_id)
                        .order_by(KnowledgeDocumentUploadArchiveItem.operation_id.asc())
                        .with_for_update()
                    )
                ).all()
            )
            if len(locked_items) != len(verified_items_data):
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
                    batch_id=batch_id,
                    status=str(locked_batch.status),
                    error_code="ArchiveItemsChangedDuringRestore",
                )

            for locked_item, (expected_op_id, expected_sha, expected_snapshot) in zip(
                locked_items, verified_items_data, strict=True
            ):
                if (
                    locked_item.operation_id != expected_op_id
                    or locked_item.snapshot_sha256 != expected_sha
                    or locked_item.snapshot != expected_snapshot
                    or calculate_snapshot_sha256(locked_item.snapshot) != expected_sha
                ):
                    return UploadArchiveRestorationResult(
                        outcome=UploadArchiveRestorationOutcome.VERIFICATION_FAILED,
                        batch_id=batch_id,
                        status=str(locked_batch.status),
                        error_code="ArchiveItemsChangedDuringRestore",
                    )

            plan = await _evaluate_restoration_plan(
                session,
                batch_id=batch_id,
                batch_status=str(locked_batch.status),
                operation_kwargs_list=operation_kwargs_list,
                actor_user_id=actor_user_id,
            )
            if isinstance(plan, UploadArchiveRestorationResult):
                return plan

            if not plan.to_insert_kwargs:
                return UploadArchiveRestorationResult(
                    outcome=UploadArchiveRestorationOutcome.ALREADY_RESTORED,
                    batch_id=batch_id,
                    status=str(locked_batch.status),
                    total_item_count=total_item_count,
                    restored_count=0,
                    already_restored_count=plan.already_restored_count,
                    actor_references_cleared_count=plan.actor_references_cleared_count,
                )

            to_insert = [
                KnowledgeDocumentUploadOperation(**op_kwargs)
                for op_kwargs in plan.to_insert_kwargs
            ]
            restored_at = _validate_aware_now(
                await session.scalar(select(func.now())) if now is None else now()
            )
            session.add_all(to_insert)
            await session.flush()

            session.add(
                KnowledgeDocumentUploadArchiveEvent(
                    batch_id=batch_id,
                    actor_user_id=plan.effective_event_actor_id,
                    event_type=(
                        KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value
                    ),
                    details={
                        "total_item_count": total_item_count,
                        "restored_count": len(to_insert),
                        "already_restored_count": plan.already_restored_count,
                        "actor_references_cleared_count": (
                            plan.actor_references_cleared_count
                        ),
                        "archive_format_version": locked_batch.format_version,
                        "restored_at": restored_at.isoformat(),
                    },
                    created_at=restored_at,
                )
            )
            await session.flush()

            return UploadArchiveRestorationResult(
                outcome=UploadArchiveRestorationOutcome.RESTORED,
                batch_id=batch_id,
                status=str(locked_batch.status),
                total_item_count=total_item_count,
                restored_count=len(to_insert),
                already_restored_count=plan.already_restored_count,
                actor_references_cleared_count=plan.actor_references_cleared_count,
                restored_at=restored_at,
            )
    except IntegrityError:
        logger.warning(
            "Archive restoration aborted due to database integrity conflict.",
            extra={"batch_id": str(batch_id)},
        )
        return UploadArchiveRestorationResult(
            outcome=UploadArchiveRestorationOutcome.CONFLICT,
            batch_id=batch_id,
            status=loaded_batch.status,
            total_item_count=total_item_count,
            error_code="DatabaseIntegrityConflict",
        )


__all__ = [
    "UploadArchiveRestorationConfig",
    "UploadArchiveRestorationOutcome",
    "UploadArchiveRestorationResult",
    "preview_purged_archive_batch_restoration",
    "restore_purged_archive_batch",
]
