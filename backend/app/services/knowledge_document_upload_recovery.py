"""Durable recovery service for Knowledge Base document upload operations.

Recovers stale ``PREPARED`` and ``STORED`` operations and retries
``CLEANUP_PENDING`` operations using fenced recovery leases without holding
database row locks across storage I/O.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models.knowledge import KnowledgeDocumentVersion
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.services.knowledge_upload_metrics import (
    log_structured_event,
    record_counter_safe,
    record_duration_safe,
    record_gauge_safe,
    redact_storage_key,
)
from app.services.storage import StorageBackend
from app.services.storage.exceptions import ObjectNotFoundError

logger = logging.getLogger("supportflow.knowledge_upload_recovery")

REFERENCED_ERROR_CODE = "ReferencedByDocumentVersion"
MAX_REQUEUE_ATTEMPTS_CEILING = 20

RECOVERABLE_STATUSES = (
    KnowledgeDocumentUploadOperationStatus.PREPARED,
    KnowledgeDocumentUploadOperationStatus.STORED,
    KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
)


class RecoveryLeaseLostError(Exception):
    """The recovery worker lost ownership of its fenced operation lease."""


class UploadRecoveryOutcome(StrEnum):
    """Per-operation outcome produced by a recovery worker pass."""

    CLEANED_DELETED = "cleaned_deleted"
    CLEANED_MISSING = "cleaned_missing"
    SKIPPED_COMPLETED = "skipped_completed"
    SKIPPED_ALREADY_CLEANED = "skipped_already_cleaned"
    SKIPPED_REFERENCED = "skipped_referenced"
    SKIPPED_MISSING_OPERATION = "skipped_missing_operation"
    SKIPPED_LEASE_LOST = "skipped_lease_lost"
    RETRY_SCHEDULED = "retry_scheduled"
    MAX_RETRIES_EXCEEDED = "max_retries_exceeded"
    FAILED_DB_UNAVAILABLE = "failed_db_unavailable"


class RecoveryPreviewAction(StrEnum):
    """Intended action reported for an operation during dry-run preview."""

    DELETE_AND_MARK_CLEANED = "delete_and_mark_cleaned"
    MARK_CLEANED_MISSING = "mark_cleaned_missing"
    MOVE_TO_MANUAL_REVIEW = "move_to_manual_review"
    SKIP_BACKOFF_PENDING = "skip_backoff_pending"
    SKIP_MAX_RETRIES_EXCEEDED = "skip_max_retries_exceeded"
    SKIP_RECOVERY_LEASE_ACTIVE = "skip_recovery_lease_active"


class RequeueManualReviewOutcome(StrEnum):
    """Outcome of an explicit single-operation MANUAL_REVIEW requeue."""

    REQUEUED = "requeued"
    NOT_FOUND = "not_found"
    NOT_MANUAL_REVIEW = "not_manual_review"
    REJECTED_REFERENCED = "rejected_referenced"


@dataclass(frozen=True, slots=True)
class UploadRecoveryPreviewItem:
    """Read-only preview entry for a candidate or retry-blocked operation."""

    operation_id: UUID
    workspace_id: UUID
    status: str
    attempt_count: int
    last_error_code: str | None
    redacted_storage_key: str
    object_exists: bool | None
    referenced: bool
    retry_blocked: bool
    intended_action: RecoveryPreviewAction
    next_attempt_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class UploadRecoveryPreviewResult:
    """Structured summary of a side-effect-free dry-run preview."""

    eligible_count: int
    delete_planned_count: int
    missing_count: int
    referenced_count: int
    retry_blocked_count: int
    items: tuple[UploadRecoveryPreviewItem, ...]


@dataclass(frozen=True, slots=True)
class ManualReviewOperationRecord:
    """Safe operator view of an operation currently in MANUAL_REVIEW."""

    operation_id: UUID
    workspace_id: UUID
    redacted_storage_key: str
    last_error_code: str | None
    attempt_count: int
    created_at: datetime
    last_attempt_at: datetime | None
    document_id_present: bool
    version_id_present: bool
    referenced_by_version: bool


@dataclass(frozen=True, slots=True)
class RequeueManualReviewResult:
    """Structured result of requeuing a MANUAL_REVIEW upload operation."""

    operation_id: UUID
    workspace_id: UUID | None
    outcome: RequeueManualReviewOutcome
    previous_status: str | None
    final_status: str | None
    previous_error_code: str | None
    redacted_storage_key: str | None
    object_exists: bool | None
    reason: str | None
    operator: str | None
    attempt_count: int | None = None
    max_attempts_override: int | None = None


def format_redacted_storage_key(storage_key: str) -> str:
    """Return a redacted operational storage-key representation."""

    return redact_storage_key(storage_key)


@dataclass(frozen=True, slots=True)
class UploadRecoveryConfig:
    """Configurable batch, lease, heartbeat, grace and backoff parameters."""

    batch_size: int
    lease_seconds: float
    prepared_grace_seconds: int
    stored_grace_seconds: int
    max_attempts: int
    base_backoff_seconds: int
    max_backoff_seconds: int
    heartbeat_interval_seconds: float | None = None

    def __post_init__(self) -> None:
        if self.batch_size < 1:
            raise ValueError("batch_size must be at least 1.")
        if self.lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive.")
        if self.prepared_grace_seconds < 0:
            raise ValueError("prepared_grace_seconds must be non-negative.")
        if self.stored_grace_seconds < 0:
            raise ValueError("stored_grace_seconds must be non-negative.")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        if self.base_backoff_seconds < 1:
            raise ValueError("base_backoff_seconds must be at least 1.")
        if self.max_backoff_seconds < self.base_backoff_seconds:
            raise ValueError(
                "max_backoff_seconds must be greater than or equal to base_backoff_seconds."
            )
        if self.heartbeat_interval_seconds is not None:
            if self.heartbeat_interval_seconds <= 0:
                raise ValueError("heartbeat_interval_seconds must be positive.")
            if self.heartbeat_interval_seconds >= self.lease_seconds:
                raise ValueError(
                    "heartbeat_interval_seconds must be shorter than lease_seconds."
                )

    @classmethod
    def from_settings(cls, settings_obj: Settings) -> UploadRecoveryConfig:
        """Build a recovery configuration from application settings."""

        return cls(
            batch_size=settings_obj.UPLOAD_RECOVERY_BATCH_SIZE,
            lease_seconds=settings_obj.UPLOAD_RECOVERY_LEASE_SECONDS,
            prepared_grace_seconds=settings_obj.UPLOAD_RECOVERY_PREPARED_GRACE_SECONDS,
            stored_grace_seconds=settings_obj.UPLOAD_RECOVERY_STORED_GRACE_SECONDS,
            max_attempts=settings_obj.UPLOAD_RECOVERY_MAX_ATTEMPTS,
            base_backoff_seconds=settings_obj.UPLOAD_RECOVERY_BASE_BACKOFF_SECONDS,
            max_backoff_seconds=settings_obj.UPLOAD_RECOVERY_MAX_BACKOFF_SECONDS,
            heartbeat_interval_seconds=settings_obj.UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS,
        )


@dataclass(frozen=True, slots=True)
class ClaimedUploadOperation:
    """Detached snapshot of an operation claimed for one worker pass."""

    id: UUID
    workspace_id: UUID
    storage_key: str
    status: str
    attempt_count: int
    recovery_lease_token: UUID


@dataclass(frozen=True, slots=True)
class OperationRecoveryResult:
    """Result for a single claimed operation."""

    operation_id: UUID
    initial_status: str
    final_status: str | None
    outcome: UploadRecoveryOutcome
    attempt_count: int
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class UploadRecoveryBatchResult:
    """Summary of one single-batch recovery worker execution."""

    claimed_count: int
    cleaned_deleted_count: int
    cleaned_missing_count: int
    skipped_completed_count: int
    skipped_already_cleaned_count: int
    skipped_referenced_count: int
    skipped_missing_operation_count: int
    skipped_lease_lost_count: int
    retry_scheduled_count: int
    max_retries_exceeded_count: int
    db_error_count: int
    outcomes: tuple[OperationRecoveryResult, ...]


class _InspectionState(StrEnum):
    ELIGIBLE = "eligible"
    COMPLETED = "completed"
    ALREADY_CLEANED = "already_cleaned"
    MANUAL_REVIEW = "manual_review"
    REFERENCED = "referenced"
    MISSING_OPERATION = "missing_operation"
    LEASE_LOST = "lease_lost"


def compute_retry_delay_seconds(
    *,
    attempt_count: int,
    base_backoff_seconds: int,
    max_backoff_seconds: int,
) -> int:
    """Compute bounded exponential backoff in seconds for retry scheduling."""

    exponent = max(0, attempt_count - 1)
    delay = base_backoff_seconds * (2**exponent)
    return min(delay, max_backoff_seconds)


def _db_now_expr(now: Callable[[], datetime] | None) -> Any:
    """Return PostgreSQL server clock expression unless a test clock is supplied."""

    return func.now() if now is None else now()


async def _safe_rollback(session: AsyncSession) -> None:
    """Roll back an async session without masking cancellation."""

    try:
        await session.rollback()
    except Exception:
        logger.exception("Database rollback failed during upload recovery.")


async def _has_version_reference(
    session: AsyncSession,
    *,
    storage_key: str,
) -> bool:
    """Check whether any KnowledgeDocumentVersion references *storage_key*."""

    version_id = await session.scalar(
        select(KnowledgeDocumentVersion.id)
        .where(KnowledgeDocumentVersion.storage_key == storage_key)
        .limit(1)
    )
    return version_id is not None


def _build_claim_eligibility_predicates(
    *,
    config: UploadRecoveryConfig,
    claim_expr: Any,
    prepared_cutoff_expr: Any,
    stored_cutoff_expr: Any,
) -> tuple[Any, ...]:
    """Build SQL predicates defining claim-eligible upload operations."""

    return (
        KnowledgeDocumentUploadOperation.attempt_count < config.max_attempts,
        or_(
            KnowledgeDocumentUploadOperation.next_attempt_at.is_(None),
            KnowledgeDocumentUploadOperation.next_attempt_at <= claim_expr,
        ),
        or_(
            KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_(None),
            KnowledgeDocumentUploadOperation.upload_lease_expires_at <= claim_expr,
        ),
        or_(
            KnowledgeDocumentUploadOperation.recovery_lease_expires_at.is_(None),
            KnowledgeDocumentUploadOperation.recovery_lease_expires_at <= claim_expr,
        ),
        or_(
            KnowledgeDocumentUploadOperation.status
            == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            and_(
                KnowledgeDocumentUploadOperation.status
                == KnowledgeDocumentUploadOperationStatus.PREPARED,
                or_(
                    and_(
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_not(
                            None
                        ),
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at
                        <= claim_expr,
                    ),
                    and_(
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_(
                            None
                        ),
                        or_(
                            KnowledgeDocumentUploadOperation.attempt_count > 0,
                            KnowledgeDocumentUploadOperation.updated_at
                            <= prepared_cutoff_expr,
                        ),
                    ),
                ),
            ),
            and_(
                KnowledgeDocumentUploadOperation.status
                == KnowledgeDocumentUploadOperationStatus.STORED,
                or_(
                    and_(
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_not(
                            None
                        ),
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at
                        <= claim_expr,
                    ),
                    and_(
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_(
                            None
                        ),
                        or_(
                            KnowledgeDocumentUploadOperation.attempt_count > 0,
                            KnowledgeDocumentUploadOperation.updated_at
                            <= stored_cutoff_expr,
                        ),
                    ),
                ),
            ),
        ),
    )


async def _claim_eligible_operations(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None,
) -> list[ClaimedUploadOperation]:
    """Claim one batch of eligible operations with SKIP LOCKED and fenced leases."""

    claim_expr = _db_now_expr(now)
    lease_delta = timedelta(seconds=config.lease_seconds)
    prepared_grace = timedelta(seconds=config.prepared_grace_seconds)
    stored_grace = timedelta(seconds=config.stored_grace_seconds)

    if now is None:
        lease_until_expr = func.now() + lease_delta
        prepared_cutoff_expr = func.now() - prepared_grace
        stored_cutoff_expr = func.now() - stored_grace
    else:
        fixed_now = now()
        claim_expr = fixed_now
        lease_until_expr = fixed_now + lease_delta
        prepared_cutoff_expr = fixed_now - prepared_grace
        stored_cutoff_expr = fixed_now - stored_grace

    predicates = _build_claim_eligibility_predicates(
        config=config,
        claim_expr=claim_expr,
        prepared_cutoff_expr=prepared_cutoff_expr,
        stored_cutoff_expr=stored_cutoff_expr,
    )
    stmt = (
        select(KnowledgeDocumentUploadOperation)
        .where(*predicates)
        .order_by(
            KnowledgeDocumentUploadOperation.next_attempt_at.asc().nullsfirst(),
            KnowledgeDocumentUploadOperation.created_at.asc(),
        )
        .limit(config.batch_size)
        .with_for_update(skip_locked=True)
    )

    async with session_factory() as session:
        try:
            if now is None:
                effective_claim_time = await session.scalar(select(func.now()))
                effective_lease_until = effective_claim_time + lease_delta
            else:
                effective_claim_time = claim_expr
                effective_lease_until = lease_until_expr

            operations = list((await session.scalars(stmt)).all())
            claimed: list[ClaimedUploadOperation] = []

            for op in operations:
                initial_status = str(op.status)
                lease_token = uuid4()
                op.attempt_count += 1
                op.last_attempt_at = effective_claim_time
                op.next_attempt_at = effective_lease_until
                op.upload_lease_token = None
                op.upload_lease_expires_at = None
                op.recovery_lease_token = lease_token
                op.recovery_lease_expires_at = effective_lease_until

                claimed.append(
                    ClaimedUploadOperation(
                        id=op.id,
                        workspace_id=op.workspace_id,
                        storage_key=op.storage_key,
                        status=initial_status,
                        attempt_count=op.attempt_count,
                        recovery_lease_token=lease_token,
                    )
                )

            await session.commit()
            return claimed
        except Exception:
            await _safe_rollback(session)
            raise


async def _inspect_operation_before_storage(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    now: Callable[[], datetime] | None,
) -> tuple[_InspectionState, str | None]:
    """Read operation ownership, state, and version references in a short query."""

    db_now = _db_now_expr(now)
    async with session_factory() as session:
        op = await session.scalar(
            select(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.id == claimed.id,
                KnowledgeDocumentUploadOperation.workspace_id == claimed.workspace_id,
            )
        )
        if op is None:
            return _InspectionState.MISSING_OPERATION, None

        current_status = str(op.status)
        if current_status == KnowledgeDocumentUploadOperationStatus.COMPLETED:
            return _InspectionState.COMPLETED, current_status
        if current_status == KnowledgeDocumentUploadOperationStatus.CLEANED:
            return _InspectionState.ALREADY_CLEANED, current_status
        if current_status == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW:
            return _InspectionState.MANUAL_REVIEW, current_status

        if op.recovery_lease_token != claimed.recovery_lease_token:
            return _InspectionState.LEASE_LOST, current_status

        if now is None:
            still_valid = await session.scalar(
                select(KnowledgeDocumentUploadOperation.id).where(
                    KnowledgeDocumentUploadOperation.id == claimed.id,
                    KnowledgeDocumentUploadOperation.recovery_lease_token
                    == claimed.recovery_lease_token,
                    KnowledgeDocumentUploadOperation.recovery_lease_expires_at > db_now,
                )
            )
            if still_valid is None:
                return _InspectionState.LEASE_LOST, current_status
        elif (
            op.recovery_lease_expires_at is None
            or op.recovery_lease_expires_at <= db_now
        ):
            return _InspectionState.LEASE_LOST, current_status

        if op.document_id is not None or op.version_id is not None:
            return _InspectionState.REFERENCED, current_status

        if await _has_version_reference(session, storage_key=op.storage_key):
            return _InspectionState.REFERENCED, current_status

        return _InspectionState.ELIGIBLE, current_status


async def _resolve_zero_row_outcome(
    *,
    session: AsyncSession,
    claimed: ClaimedUploadOperation,
) -> OperationRecoveryResult:
    """Inspect current row state after a fenced 0-row update without modifying it."""

    op = await session.scalar(
        select(KnowledgeDocumentUploadOperation).where(
            KnowledgeDocumentUploadOperation.id == claimed.id,
            KnowledgeDocumentUploadOperation.workspace_id == claimed.workspace_id,
        )
    )
    if op is None:
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.SKIPPED_MISSING_OPERATION,
            attempt_count=claimed.attempt_count,
        )

    current_status = str(op.status)
    if current_status == KnowledgeDocumentUploadOperationStatus.COMPLETED:
        outcome = UploadRecoveryOutcome.SKIPPED_COMPLETED
    elif current_status == KnowledgeDocumentUploadOperationStatus.CLEANED:
        outcome = UploadRecoveryOutcome.SKIPPED_ALREADY_CLEANED
    elif current_status == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW:
        outcome = UploadRecoveryOutcome.SKIPPED_REFERENCED
    else:
        outcome = UploadRecoveryOutcome.SKIPPED_LEASE_LOST

    return OperationRecoveryResult(
        operation_id=claimed.id,
        initial_status=claimed.status,
        final_status=current_status,
        outcome=outcome,
        attempt_count=op.attempt_count,
    )


async def _move_to_manual_review(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    error_code: str,
    now: Callable[[], datetime] | None,
) -> OperationRecoveryResult:
    """Fenced transition of a referenced operation to MANUAL_REVIEW."""

    db_now = _db_now_expr(now)
    stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == claimed.id,
            KnowledgeDocumentUploadOperation.workspace_id == claimed.workspace_id,
            KnowledgeDocumentUploadOperation.status.in_(RECOVERABLE_STATUSES),
            KnowledgeDocumentUploadOperation.recovery_lease_token
            == claimed.recovery_lease_token,
            KnowledgeDocumentUploadOperation.recovery_lease_expires_at > db_now,
            KnowledgeDocumentUploadOperation.upload_lease_token.is_(None),
        )
        .values(
            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            next_attempt_at=None,
            upload_lease_token=None,
            upload_lease_expires_at=None,
            recovery_lease_token=None,
            recovery_lease_expires_at=None,
            last_error_code=error_code[:128],
            updated_at=db_now,
        )
        .returning(KnowledgeDocumentUploadOperation.id)
    )

    try:
        async with session_factory() as session:
            try:
                updated_id = (await session.execute(stmt)).scalar_one_or_none()
                if updated_id is None:
                    await _safe_rollback(session)
                    return await _resolve_zero_row_outcome(
                        session=session,
                        claimed=claimed,
                    )
                await session.commit()
                return OperationRecoveryResult(
                    operation_id=claimed.id,
                    initial_status=claimed.status,
                    final_status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                    outcome=UploadRecoveryOutcome.SKIPPED_REFERENCED,
                    attempt_count=claimed.attempt_count,
                    error_code=error_code[:128],
                )
            except Exception:
                await _safe_rollback(session)
                raise
    except Exception:
        logger.exception(
            "Database unavailable while moving upload operation to manual_review.",
            extra={"operation_id": str(claimed.id)},
        )
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE,
            attempt_count=claimed.attempt_count,
        )


async def _finalize_cleaned(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    cleanup_outcome: UploadRecoveryOutcome,
    now: Callable[[], datetime] | None,
) -> OperationRecoveryResult:
    """Re-verify lease ownership and references, then atomically mark CLEANED."""

    db_now = _db_now_expr(now)
    try:
        async with session_factory() as session:
            try:
                # Re-check references inside a brief row lock before finalizing CLEANED.
                op = await session.scalar(
                    select(KnowledgeDocumentUploadOperation)
                    .where(
                        KnowledgeDocumentUploadOperation.id == claimed.id,
                        KnowledgeDocumentUploadOperation.workspace_id
                        == claimed.workspace_id,
                    )
                    .with_for_update()
                )
                if op is None:
                    return OperationRecoveryResult(
                        operation_id=claimed.id,
                        initial_status=claimed.status,
                        final_status=None,
                        outcome=UploadRecoveryOutcome.SKIPPED_MISSING_OPERATION,
                        attempt_count=claimed.attempt_count,
                    )

                current_status = str(op.status)
                if current_status == KnowledgeDocumentUploadOperationStatus.COMPLETED:
                    return OperationRecoveryResult(
                        operation_id=claimed.id,
                        initial_status=claimed.status,
                        final_status=current_status,
                        outcome=UploadRecoveryOutcome.SKIPPED_COMPLETED,
                        attempt_count=op.attempt_count,
                    )
                if current_status == KnowledgeDocumentUploadOperationStatus.CLEANED:
                    return OperationRecoveryResult(
                        operation_id=claimed.id,
                        initial_status=claimed.status,
                        final_status=current_status,
                        outcome=UploadRecoveryOutcome.SKIPPED_ALREADY_CLEANED,
                        attempt_count=op.attempt_count,
                    )
                if (
                    current_status
                    == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
                ):
                    return OperationRecoveryResult(
                        operation_id=claimed.id,
                        initial_status=claimed.status,
                        final_status=current_status,
                        outcome=UploadRecoveryOutcome.SKIPPED_REFERENCED,
                        attempt_count=op.attempt_count,
                    )

                if (
                    op.document_id is not None
                    or op.version_id is not None
                    or await _has_version_reference(session, storage_key=op.storage_key)
                ):
                    ref_stmt = (
                        update(KnowledgeDocumentUploadOperation)
                        .where(
                            KnowledgeDocumentUploadOperation.id == claimed.id,
                            KnowledgeDocumentUploadOperation.workspace_id
                            == claimed.workspace_id,
                            KnowledgeDocumentUploadOperation.status.in_(
                                RECOVERABLE_STATUSES
                            ),
                            KnowledgeDocumentUploadOperation.recovery_lease_token
                            == claimed.recovery_lease_token,
                            KnowledgeDocumentUploadOperation.recovery_lease_expires_at
                            > db_now,
                            KnowledgeDocumentUploadOperation.upload_lease_token.is_(
                                None
                            ),
                        )
                        .values(
                            status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                            next_attempt_at=None,
                            upload_lease_token=None,
                            upload_lease_expires_at=None,
                            recovery_lease_token=None,
                            recovery_lease_expires_at=None,
                            last_error_code=REFERENCED_ERROR_CODE,
                            updated_at=db_now,
                        )
                        .returning(KnowledgeDocumentUploadOperation.id)
                    )
                    updated_ref = (await session.execute(ref_stmt)).scalar_one_or_none()
                    if updated_ref is None:
                        await _safe_rollback(session)
                        return await _resolve_zero_row_outcome(
                            session=session,
                            claimed=claimed,
                        )
                    await session.commit()
                    return OperationRecoveryResult(
                        operation_id=claimed.id,
                        initial_status=claimed.status,
                        final_status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                        outcome=UploadRecoveryOutcome.SKIPPED_REFERENCED,
                        attempt_count=op.attempt_count,
                        error_code=REFERENCED_ERROR_CODE,
                    )

                clean_stmt = (
                    update(KnowledgeDocumentUploadOperation)
                    .where(
                        KnowledgeDocumentUploadOperation.id == claimed.id,
                        KnowledgeDocumentUploadOperation.workspace_id
                        == claimed.workspace_id,
                        KnowledgeDocumentUploadOperation.status.in_(
                            RECOVERABLE_STATUSES
                        ),
                        KnowledgeDocumentUploadOperation.recovery_lease_token
                        == claimed.recovery_lease_token,
                        KnowledgeDocumentUploadOperation.recovery_lease_expires_at
                        > db_now,
                        KnowledgeDocumentUploadOperation.upload_lease_token.is_(None),
                    )
                    .values(
                        status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                        cleaned_at=db_now,
                        next_attempt_at=None,
                        last_error_code=None,
                        upload_lease_token=None,
                        upload_lease_expires_at=None,
                        recovery_lease_token=None,
                        recovery_lease_expires_at=None,
                        updated_at=db_now,
                    )
                    .returning(KnowledgeDocumentUploadOperation.id)
                )
                updated_clean = (await session.execute(clean_stmt)).scalar_one_or_none()
                if updated_clean is None:
                    await _safe_rollback(session)
                    return await _resolve_zero_row_outcome(
                        session=session,
                        claimed=claimed,
                    )
                await session.commit()

                return OperationRecoveryResult(
                    operation_id=claimed.id,
                    initial_status=claimed.status,
                    final_status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                    outcome=cleanup_outcome,
                    attempt_count=op.attempt_count,
                )
            except Exception:
                await _safe_rollback(session)
                raise
    except Exception:
        logger.exception(
            "Database unavailable while finalizing CLEANED upload operation; "
            "preserving unfinished operation for next recovery pass.",
            extra={"operation_id": str(claimed.id)},
        )
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE,
            attempt_count=claimed.attempt_count,
        )


async def _record_retry_failure(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    config: UploadRecoveryConfig,
    error: Exception,
    target_status: KnowledgeDocumentUploadOperationStatus | None,
    now: Callable[[], datetime] | None,
) -> OperationRecoveryResult:
    """Persist error metadata and retry timestamp while verifying lease token."""

    error_code = type(error).__name__[:128]
    db_now = _db_now_expr(now)

    if claimed.attempt_count < config.max_attempts:
        delay = timedelta(
            seconds=compute_retry_delay_seconds(
                attempt_count=claimed.attempt_count,
                base_backoff_seconds=config.base_backoff_seconds,
                max_backoff_seconds=config.max_backoff_seconds,
            )
        )
        next_attempt_expr = (func.now() + delay) if now is None else (now() + delay)
        outcome = UploadRecoveryOutcome.RETRY_SCHEDULED
    else:
        next_attempt_expr = None
        outcome = UploadRecoveryOutcome.MAX_RETRIES_EXCEEDED

    values: dict[str, Any] = {
        "last_error_code": error_code,
        "next_attempt_at": next_attempt_expr,
        "recovery_lease_token": None,
        "recovery_lease_expires_at": None,
        "upload_lease_token": None,
        "upload_lease_expires_at": None,
        "updated_at": db_now,
    }
    if target_status is not None:
        values["status"] = target_status

    stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == claimed.id,
            KnowledgeDocumentUploadOperation.workspace_id == claimed.workspace_id,
            KnowledgeDocumentUploadOperation.status.in_(RECOVERABLE_STATUSES),
            KnowledgeDocumentUploadOperation.recovery_lease_token
            == claimed.recovery_lease_token,
            KnowledgeDocumentUploadOperation.recovery_lease_expires_at > db_now,
            KnowledgeDocumentUploadOperation.upload_lease_token.is_(None),
        )
        .values(**values)
        .returning(
            KnowledgeDocumentUploadOperation.status,
            KnowledgeDocumentUploadOperation.attempt_count,
        )
    )

    try:
        async with session_factory() as session:
            try:
                row = (await session.execute(stmt)).first()
                if row is None:
                    await _safe_rollback(session)
                    return await _resolve_zero_row_outcome(
                        session=session,
                        claimed=claimed,
                    )
                await session.commit()
                final_status, attempt_count = str(row[0]), int(row[1])
                return OperationRecoveryResult(
                    operation_id=claimed.id,
                    initial_status=claimed.status,
                    final_status=final_status,
                    outcome=outcome,
                    attempt_count=attempt_count,
                    error_code=error_code,
                )
            except Exception:
                await _safe_rollback(session)
                raise
    except Exception:
        logger.exception(
            "Database unavailable while scheduling recovery retry; "
            "preserving unfinished operation.",
            extra={"operation_id": str(claimed.id), "error_code": error_code},
        )
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE,
            attempt_count=claimed.attempt_count,
            error_code=error_code,
        )


async def _renew_recovery_lease_once(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None,
) -> bool:
    """Extend recovery_lease_expires_at atomically; return False if ownership lost."""

    db_now = _db_now_expr(now)
    lease_delta = timedelta(seconds=config.lease_seconds)
    new_expiry = (func.now() + lease_delta) if now is None else (now() + lease_delta)

    stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == claimed.id,
            KnowledgeDocumentUploadOperation.workspace_id == claimed.workspace_id,
            KnowledgeDocumentUploadOperation.status.in_(RECOVERABLE_STATUSES),
            KnowledgeDocumentUploadOperation.recovery_lease_token
            == claimed.recovery_lease_token,
            KnowledgeDocumentUploadOperation.recovery_lease_expires_at > db_now,
            KnowledgeDocumentUploadOperation.upload_lease_token.is_(None),
        )
        .values(
            recovery_lease_expires_at=new_expiry,
            next_attempt_at=new_expiry,
            updated_at=db_now,
        )
        .returning(KnowledgeDocumentUploadOperation.id)
    )

    async with session_factory() as session:
        result = await session.execute(stmt)
        if result.scalar_one_or_none() is None:
            await session.rollback()
            return False
        await session.commit()
        return True


async def _run_recovery_lease_heartbeat(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None,
    stop_event: asyncio.Event,
    lease_lost_event: asyncio.Event,
) -> None:
    """Periodically renew the fenced recovery lease during storage I/O."""

    interval = config.heartbeat_interval_seconds
    if interval is None:
        return

    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except TimeoutError:
            pass

        try:
            renewed = await _renew_recovery_lease_once(
                session_factory=session_factory,
                claimed=claimed,
                config=config,
                now=now,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "Recovery lease heartbeat failed transiently.",
                extra={"operation_id": str(claimed.id)},
            )
            continue

        if not renewed:
            logger.warning(
                "Recovery lease ownership lost during storage I/O.",
                extra={"operation_id": str(claimed.id)},
            )
            lease_lost_event.set()
            return


async def _run_storage_with_recovery_heartbeat[T](
    coro: Coroutine[Any, Any, T],
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedUploadOperation,
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None,
) -> T:
    """Run a storage coroutine while renewing recovery lease if configured."""

    if config.heartbeat_interval_seconds is None:
        return await coro

    stop_event = asyncio.Event()
    lease_lost_event = asyncio.Event()
    io_task = asyncio.create_task(coro)
    lease_lost_task = asyncio.create_task(lease_lost_event.wait())
    heartbeat_task = asyncio.create_task(
        _run_recovery_lease_heartbeat(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
            stop_event=stop_event,
            lease_lost_event=lease_lost_event,
        )
    )

    try:
        done, _ = await asyncio.wait(
            {io_task, lease_lost_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if lease_lost_task in done and io_task not in done:
            io_task.cancel()
            with suppress(asyncio.CancelledError):
                await io_task
            raise RecoveryLeaseLostError(
                "Recovery lease ownership lost during storage I/O."
            )

        result = await io_task
        if lease_lost_event.is_set():
            raise RecoveryLeaseLostError(
                "Recovery lease ownership lost during storage I/O."
            )
        return result
    finally:
        stop_event.set()
        for task in (lease_lost_task, heartbeat_task):
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if not io_task.done():
            io_task.cancel()
            with suppress(asyncio.CancelledError):
                await io_task


def _handle_non_eligible_inspection(
    *,
    claimed: ClaimedUploadOperation,
    state: _InspectionState,
    current_status: str | None,
) -> OperationRecoveryResult:
    if state == _InspectionState.COMPLETED:
        outcome = UploadRecoveryOutcome.SKIPPED_COMPLETED
    elif state == _InspectionState.ALREADY_CLEANED:
        outcome = UploadRecoveryOutcome.SKIPPED_ALREADY_CLEANED
    elif state == _InspectionState.MANUAL_REVIEW:
        outcome = UploadRecoveryOutcome.SKIPPED_REFERENCED
    elif state == _InspectionState.LEASE_LOST:
        outcome = UploadRecoveryOutcome.SKIPPED_LEASE_LOST
    else:
        outcome = UploadRecoveryOutcome.SKIPPED_MISSING_OPERATION

    return OperationRecoveryResult(
        operation_id=claimed.id,
        initial_status=claimed.status,
        final_status=current_status,
        outcome=outcome,
        attempt_count=claimed.attempt_count,
    )


async def _recover_single_operation(
    *,
    claimed: ClaimedUploadOperation,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None,
) -> OperationRecoveryResult:
    """Recover one claimed operation without holding DB locks during storage I/O."""

    # Step 1: Pre-I/O verification (short read-only DB session, closed before storage).
    try:
        state, current_status = await _inspect_operation_before_storage(
            session_factory=session_factory,
            claimed=claimed,
            now=now,
        )
    except Exception:
        logger.exception(
            "Database unavailable before storage verification; preserving operation.",
            extra={"operation_id": str(claimed.id)},
        )
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE,
            attempt_count=claimed.attempt_count,
        )

    if state == _InspectionState.REFERENCED:
        return await _move_to_manual_review(
            session_factory=session_factory,
            claimed=claimed,
            error_code=REFERENCED_ERROR_CODE,
            now=now,
        )
    if state != _InspectionState.ELIGIBLE:
        return _handle_non_eligible_inspection(
            claimed=claimed,
            state=state,
            current_status=current_status,
        )

    # Step 2: Check object existence via StorageBackend outside DB transactions.
    try:
        object_exists = await _run_storage_with_recovery_heartbeat(
            storage.exists(claimed.storage_key),
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
        )
    except RecoveryLeaseLostError:
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.SKIPPED_LEASE_LOST,
            attempt_count=claimed.attempt_count,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Storage existence verification failed for upload operation %s: %s",
            claimed.id,
            type(exc).__name__,
        )
        return await _record_retry_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error=exc,
            target_status=None,
            now=now,
        )

    if not object_exists:
        return await _finalize_cleaned(
            session_factory=session_factory,
            claimed=claimed,
            cleanup_outcome=UploadRecoveryOutcome.CLEANED_MISSING,
            now=now,
        )

    # Step 3: Re-verify lease ownership, state, and document version references
    # right before calling storage.delete(), still outside any long-held lock.
    try:
        pre_delete_state, pre_delete_status = await _inspect_operation_before_storage(
            session_factory=session_factory,
            claimed=claimed,
            now=now,
        )
    except Exception:
        logger.exception(
            "Database unavailable before storage deletion; aborting delete and preserving operation.",
            extra={"operation_id": str(claimed.id)},
        )
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE,
            attempt_count=claimed.attempt_count,
        )

    if pre_delete_state == _InspectionState.REFERENCED:
        return await _move_to_manual_review(
            session_factory=session_factory,
            claimed=claimed,
            error_code=REFERENCED_ERROR_CODE,
            now=now,
        )
    if pre_delete_state != _InspectionState.ELIGIBLE:
        return _handle_non_eligible_inspection(
            claimed=claimed,
            state=pre_delete_state,
            current_status=pre_delete_status,
        )

    # Step 4: Delete stored object outside DB transactions while keeping lease alive.
    try:
        await _run_storage_with_recovery_heartbeat(
            storage.delete(claimed.storage_key),
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
        )
        cleanup_outcome = UploadRecoveryOutcome.CLEANED_DELETED
    except RecoveryLeaseLostError:
        return OperationRecoveryResult(
            operation_id=claimed.id,
            initial_status=claimed.status,
            final_status=None,
            outcome=UploadRecoveryOutcome.SKIPPED_LEASE_LOST,
            attempt_count=claimed.attempt_count,
        )
    except ObjectNotFoundError:
        cleanup_outcome = UploadRecoveryOutcome.CLEANED_MISSING
    except Exception as exc:  # noqa: BLE001
        record_counter_safe(
            "knowledge_document_errors_total",
            labels={"component": "storage", "error_class": type(exc).__name__},
        )
        log_structured_event(
            logger,
            logging.WARNING,
            "Storage deletion failed for upload operation.",
            event_name="recovery_storage_delete_failed",
            operation_id=str(claimed.id),
            status_transition=f"{claimed.status}->cleanup_pending",
            attempt_count=claimed.attempt_count,
            retry_reason=type(exc).__name__,
            error_classification=type(exc).__name__,
            redacted_storage_key=claimed.storage_key,
        )
        return await _record_retry_failure(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error=exc,
            target_status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            now=now,
        )

    # Step 5: Re-read, verify lease token, and finalize CLEANED.
    return await _finalize_cleaned(
        session_factory=session_factory,
        claimed=claimed,
        cleanup_outcome=cleanup_outcome,
        now=now,
    )


async def collect_upload_operation_queue_gauges(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Refresh backlog and oldest-pending-age gauges without failing caller work."""

    tracked_statuses = (
        KnowledgeDocumentUploadOperationStatus.PREPARED,
        KnowledgeDocumentUploadOperationStatus.STORED,
        KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
        KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
    )
    pending_statuses = (
        KnowledgeDocumentUploadOperationStatus.PREPARED,
        KnowledgeDocumentUploadOperationStatus.STORED,
        KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
    )

    try:
        async with session_factory() as session:
            try:
                counts_stmt = (
                    select(
                        KnowledgeDocumentUploadOperation.status,
                        func.count(KnowledgeDocumentUploadOperation.id),
                    )
                    .where(
                        KnowledgeDocumentUploadOperation.status.in_(tracked_statuses)
                    )
                    .group_by(KnowledgeDocumentUploadOperation.status)
                )
                rows = (await session.execute(counts_stmt)).all()
                by_status = {str(status): int(count) for status, count in rows}
                for status in tracked_statuses:
                    record_gauge_safe(
                        "knowledge_document_upload_operations_backlog",
                        float(by_status.get(str(status), 0)),
                        labels={"status": str(status)},
                    )

                oldest_stmt = select(
                    func.extract(
                        "epoch",
                        func.now()
                        - func.min(KnowledgeDocumentUploadOperation.created_at),
                    )
                ).where(KnowledgeDocumentUploadOperation.status.in_(pending_statuses))
                oldest_age = await session.scalar(oldest_stmt)
                record_gauge_safe(
                    "knowledge_document_upload_oldest_pending_age_seconds",
                    float(oldest_age) if oldest_age is not None else 0.0,
                )
            finally:
                await _safe_rollback(session)
    except Exception:  # noqa: BLE001
        logger.debug("Skipped queue gauge collection for upload operations.")


def _record_operation_observability(
    *,
    claimed: ClaimedUploadOperation,
    result: OperationRecoveryResult,
) -> None:
    record_counter_safe(
        "knowledge_document_recovery_outcomes_total",
        labels={"outcome": result.outcome.value},
    )
    if result.outcome == UploadRecoveryOutcome.SKIPPED_REFERENCED:
        record_counter_safe(
            "knowledge_document_recovery_manual_review_total",
            labels={"action": "transitioned"},
        )
    elif result.outcome == UploadRecoveryOutcome.SKIPPED_LEASE_LOST:
        record_counter_safe(
            "knowledge_document_lease_loss_total",
            labels={"role": "recovery"},
        )
    elif result.outcome == UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE:
        record_counter_safe(
            "knowledge_document_errors_total",
            labels={
                "component": "database",
                "error_class": result.error_code or "DatabaseUnavailable",
            },
        )

    transition = (
        f"{result.initial_status}->{result.final_status}"
        if result.final_status is not None
        else f"{result.initial_status}->unchanged"
    )
    log_level = (
        logging.WARNING
        if result.outcome
        in {
            UploadRecoveryOutcome.RETRY_SCHEDULED,
            UploadRecoveryOutcome.MAX_RETRIES_EXCEEDED,
            UploadRecoveryOutcome.SKIPPED_LEASE_LOST,
            UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE,
        }
        else logging.INFO
    )
    log_structured_event(
        logger,
        log_level,
        f"Recovery operation finished with outcome {result.outcome.value}.",
        event_name="recovery_operation_completed",
        operation_id=str(result.operation_id),
        status_transition=transition,
        attempt_count=result.attempt_count,
        retry_reason=result.error_code,
        worker_outcome=result.outcome.value,
        error_classification=result.error_code,
        redacted_storage_key=claimed.storage_key,
    )


async def run_upload_recovery_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None = None,
) -> UploadRecoveryBatchResult:
    """Claim and recover a single batch of eligible upload operations."""

    batch_started = time.monotonic()
    claimed_operations = await _claim_eligible_operations(
        session_factory=session_factory,
        config=config,
        now=now,
    )
    if claimed_operations:
        record_counter_safe(
            "knowledge_document_recovery_claims_total",
            value=len(claimed_operations),
        )

    outcomes: list[OperationRecoveryResult] = []
    for claimed in claimed_operations:
        result = await _recover_single_operation(
            claimed=claimed,
            session_factory=session_factory,
            storage=storage,
            config=config,
            now=now,
        )
        _record_operation_observability(claimed=claimed, result=result)
        outcomes.append(result)

    counts = {outcome: 0 for outcome in UploadRecoveryOutcome}
    for result in outcomes:
        counts[result.outcome] += 1

    elapsed = time.monotonic() - batch_started
    record_duration_safe("knowledge_document_recovery_duration_seconds", elapsed)
    await collect_upload_operation_queue_gauges(session_factory)

    log_structured_event(
        logger,
        logging.INFO,
        "Upload recovery batch finished.",
        event_name="recovery_batch_completed",
        execution_duration_ms=elapsed * 1000,
        worker_outcome=(
            "db_error"
            if counts[UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE] > 0
            else "completed"
        ),
    )

    return UploadRecoveryBatchResult(
        claimed_count=len(claimed_operations),
        cleaned_deleted_count=counts[UploadRecoveryOutcome.CLEANED_DELETED],
        cleaned_missing_count=counts[UploadRecoveryOutcome.CLEANED_MISSING],
        skipped_completed_count=counts[UploadRecoveryOutcome.SKIPPED_COMPLETED],
        skipped_already_cleaned_count=counts[
            UploadRecoveryOutcome.SKIPPED_ALREADY_CLEANED
        ],
        skipped_referenced_count=counts[UploadRecoveryOutcome.SKIPPED_REFERENCED],
        skipped_missing_operation_count=counts[
            UploadRecoveryOutcome.SKIPPED_MISSING_OPERATION
        ],
        skipped_lease_lost_count=counts[UploadRecoveryOutcome.SKIPPED_LEASE_LOST],
        retry_scheduled_count=counts[UploadRecoveryOutcome.RETRY_SCHEDULED],
        max_retries_exceeded_count=counts[UploadRecoveryOutcome.MAX_RETRIES_EXCEEDED],
        db_error_count=counts[UploadRecoveryOutcome.FAILED_DB_UNAVAILABLE],
        outcomes=tuple(outcomes),
    )


async def preview_upload_recovery_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    config: UploadRecoveryConfig,
    now: Callable[[], datetime] | None = None,
) -> UploadRecoveryPreviewResult:
    """Execute a read-only dry-run query without modifying DB state or deleting files."""

    prepared_grace = timedelta(seconds=config.prepared_grace_seconds)
    stored_grace = timedelta(seconds=config.stored_grace_seconds)

    async with session_factory() as session:
        try:
            if now is None:
                effective_now = await session.scalar(select(func.now()))
                claim_expr: Any = func.now()
                prepared_cutoff_expr: Any = func.now() - prepared_grace
                stored_cutoff_expr: Any = func.now() - stored_grace
            else:
                effective_now = now()
                claim_expr = effective_now
                prepared_cutoff_expr = effective_now - prepared_grace
                stored_cutoff_expr = effective_now - stored_grace

            predicates = _build_claim_eligibility_predicates(
                config=config,
                claim_expr=claim_expr,
                prepared_cutoff_expr=prepared_cutoff_expr,
                stored_cutoff_expr=stored_cutoff_expr,
            )
            eligible_stmt = (
                select(KnowledgeDocumentUploadOperation)
                .where(*predicates)
                .order_by(
                    KnowledgeDocumentUploadOperation.next_attempt_at.asc().nullsfirst(),
                    KnowledgeDocumentUploadOperation.created_at.asc(),
                )
                .limit(config.batch_size)
            )
            eligible_ops = list((await session.scalars(eligible_stmt)).all())

            retry_blocked_stmt = (
                select(KnowledgeDocumentUploadOperation)
                .where(
                    KnowledgeDocumentUploadOperation.status.in_(RECOVERABLE_STATUSES),
                    or_(
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at.is_(
                            None
                        ),
                        KnowledgeDocumentUploadOperation.upload_lease_expires_at
                        <= claim_expr,
                    ),
                    or_(
                        KnowledgeDocumentUploadOperation.attempt_count
                        >= config.max_attempts,
                        KnowledgeDocumentUploadOperation.next_attempt_at > claim_expr,
                        KnowledgeDocumentUploadOperation.recovery_lease_expires_at
                        > claim_expr,
                    ),
                )
                .order_by(KnowledgeDocumentUploadOperation.created_at.asc())
                .limit(config.batch_size)
            )
            retry_blocked_ops = list((await session.scalars(retry_blocked_stmt)).all())

            items: list[UploadRecoveryPreviewItem] = []
            eligible_count = 0
            delete_planned_count = 0
            missing_count = 0
            referenced_count = 0
            retry_blocked_count = 0

            for op in eligible_ops:
                has_ref = (
                    op.document_id is not None
                    or op.version_id is not None
                    or await _has_version_reference(
                        session,
                        storage_key=op.storage_key,
                    )
                )
                object_exists = await storage.exists(op.storage_key)

                if has_ref:
                    action = RecoveryPreviewAction.MOVE_TO_MANUAL_REVIEW
                    referenced_count += 1
                elif object_exists:
                    action = RecoveryPreviewAction.DELETE_AND_MARK_CLEANED
                    eligible_count += 1
                    delete_planned_count += 1
                else:
                    action = RecoveryPreviewAction.MARK_CLEANED_MISSING
                    eligible_count += 1
                    missing_count += 1

                items.append(
                    UploadRecoveryPreviewItem(
                        operation_id=op.id,
                        workspace_id=op.workspace_id,
                        status=str(op.status),
                        attempt_count=op.attempt_count,
                        last_error_code=op.last_error_code,
                        redacted_storage_key=format_redacted_storage_key(
                            op.storage_key
                        ),
                        object_exists=object_exists,
                        referenced=has_ref,
                        retry_blocked=False,
                        intended_action=action,
                        next_attempt_at=op.next_attempt_at,
                        created_at=op.created_at,
                    )
                )

            for op in retry_blocked_ops:
                has_ref = (
                    op.document_id is not None
                    or op.version_id is not None
                    or await _has_version_reference(
                        session,
                        storage_key=op.storage_key,
                    )
                )
                if (
                    op.recovery_lease_expires_at is not None
                    and effective_now is not None
                    and op.recovery_lease_expires_at > effective_now
                ):
                    action = RecoveryPreviewAction.SKIP_RECOVERY_LEASE_ACTIVE
                elif op.attempt_count >= config.max_attempts:
                    action = RecoveryPreviewAction.SKIP_MAX_RETRIES_EXCEEDED
                else:
                    action = RecoveryPreviewAction.SKIP_BACKOFF_PENDING
                retry_blocked_count += 1

                items.append(
                    UploadRecoveryPreviewItem(
                        operation_id=op.id,
                        workspace_id=op.workspace_id,
                        status=str(op.status),
                        attempt_count=op.attempt_count,
                        last_error_code=op.last_error_code,
                        redacted_storage_key=format_redacted_storage_key(
                            op.storage_key
                        ),
                        object_exists=None,
                        referenced=has_ref,
                        retry_blocked=True,
                        intended_action=action,
                        next_attempt_at=op.next_attempt_at,
                        created_at=op.created_at,
                    )
                )

            return UploadRecoveryPreviewResult(
                eligible_count=eligible_count,
                delete_planned_count=delete_planned_count,
                missing_count=missing_count,
                referenced_count=referenced_count,
                retry_blocked_count=retry_blocked_count,
                items=tuple(items),
            )
        finally:
            await _safe_rollback(session)


async def inspect_manual_review_operations(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    limit: int = 50,
) -> tuple[ManualReviewOperationRecord, ...]:
    """Return read-only operational details for operations in MANUAL_REVIEW."""

    if limit < 1:
        raise ValueError("limit must be at least 1.")

    stmt = (
        select(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.status
            == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
        )
        .order_by(
            KnowledgeDocumentUploadOperation.last_attempt_at.desc().nullslast(),
            KnowledgeDocumentUploadOperation.created_at.asc(),
        )
        .limit(limit)
    )

    async with session_factory() as session:
        try:
            ops = list((await session.scalars(stmt)).all())
            records: list[ManualReviewOperationRecord] = []
            for op in ops:
                has_version_ref = await _has_version_reference(
                    session,
                    storage_key=op.storage_key,
                )
                records.append(
                    ManualReviewOperationRecord(
                        operation_id=op.id,
                        workspace_id=op.workspace_id,
                        redacted_storage_key=format_redacted_storage_key(
                            op.storage_key
                        ),
                        last_error_code=op.last_error_code,
                        attempt_count=op.attempt_count,
                        created_at=op.created_at,
                        last_attempt_at=op.last_attempt_at,
                        document_id_present=op.document_id is not None,
                        version_id_present=op.version_id is not None,
                        referenced_by_version=has_version_ref,
                    )
                )
            return tuple(records)
        finally:
            await _safe_rollback(session)


async def requeue_manual_review_operation(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    operation_id: UUID,
    reason: str | None = None,
    operator: str | None = None,
    max_attempts_override: int | None = None,
    now: Callable[[], datetime] | None = None,
) -> RequeueManualReviewResult:
    """Safely requeue one MANUAL_REVIEW operation via conditional SQL update."""

    db_now_expr = _db_now_expr(now)
    normalized_reason = (
        reason.strip() if isinstance(reason, str) and reason.strip() else None
    )
    if normalized_reason is None:
        raise ValueError("reason is required when requeuing a MANUAL_REVIEW operation.")

    normalized_operator = (
        operator.strip() if isinstance(operator, str) and operator.strip() else None
    )
    if max_attempts_override is not None and (
        isinstance(max_attempts_override, bool)
        or max_attempts_override < 1
        or max_attempts_override > MAX_REQUEUE_ATTEMPTS_CEILING
    ):
        raise ValueError(
            f"max_attempts_override must be between 1 and {MAX_REQUEUE_ATTEMPTS_CEILING}."
        )

    async with session_factory() as inspect_session:
        try:
            op = await inspect_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == operation_id
                )
            )
            if op is None:
                return RequeueManualReviewResult(
                    operation_id=operation_id,
                    workspace_id=None,
                    outcome=RequeueManualReviewOutcome.NOT_FOUND,
                    previous_status=None,
                    final_status=None,
                    previous_error_code=None,
                    redacted_storage_key=None,
                    object_exists=None,
                    reason=normalized_reason,
                    operator=normalized_operator,
                    max_attempts_override=max_attempts_override,
                )

            redacted_key = format_redacted_storage_key(op.storage_key)
            previous_status = str(op.status)
            previous_error_code = op.last_error_code
            workspace_id = op.workspace_id
            storage_key = op.storage_key
            existing_attempt_count = op.attempt_count
            has_association = op.document_id is not None or op.version_id is not None
            has_version_ref = await _has_version_reference(
                inspect_session,
                storage_key=storage_key,
            )
        finally:
            await _safe_rollback(inspect_session)

    if (
        max_attempts_override is not None
        and max_attempts_override <= existing_attempt_count
    ):
        raise ValueError(
            f"max_attempts_override ({max_attempts_override}) must be greater than "
            f"existing attempt_count ({existing_attempt_count})."
        )

    if previous_status != KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW:
        return RequeueManualReviewResult(
            operation_id=operation_id,
            workspace_id=workspace_id,
            outcome=RequeueManualReviewOutcome.NOT_MANUAL_REVIEW,
            previous_status=previous_status,
            final_status=previous_status,
            previous_error_code=previous_error_code,
            redacted_storage_key=redacted_key,
            object_exists=None,
            reason=normalized_reason,
            operator=normalized_operator,
            attempt_count=existing_attempt_count,
            max_attempts_override=max_attempts_override,
        )

    if has_association or has_version_ref:
        record_counter_safe(
            "knowledge_document_recovery_manual_review_total",
            labels={"action": "rejected_referenced"},
        )
        return RequeueManualReviewResult(
            operation_id=operation_id,
            workspace_id=workspace_id,
            outcome=RequeueManualReviewOutcome.REJECTED_REFERENCED,
            previous_status=previous_status,
            final_status=previous_status,
            previous_error_code=previous_error_code,
            redacted_storage_key=redacted_key,
            object_exists=None,
            reason=normalized_reason,
            operator=normalized_operator,
            attempt_count=existing_attempt_count,
            max_attempts_override=max_attempts_override,
        )

    object_exists = await storage.exists(storage_key)

    stmt = (
        update(KnowledgeDocumentUploadOperation)
        .where(
            KnowledgeDocumentUploadOperation.id == operation_id,
            KnowledgeDocumentUploadOperation.status
            == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
            KnowledgeDocumentUploadOperation.document_id.is_(None),
            KnowledgeDocumentUploadOperation.version_id.is_(None),
            ~exists(
                select(KnowledgeDocumentVersion.id).where(
                    KnowledgeDocumentVersion.storage_key
                    == KnowledgeDocumentUploadOperation.storage_key
                )
            ),
        )
        .values(
            status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
            next_attempt_at=db_now_expr,
            upload_lease_token=None,
            upload_lease_expires_at=None,
            recovery_lease_token=None,
            recovery_lease_expires_at=None,
            updated_at=db_now_expr,
        )
        .returning(KnowledgeDocumentUploadOperation.id)
    )

    async with session_factory() as update_session:
        try:
            updated_id = await update_session.scalar(stmt)
            if updated_id is None:
                latest = await update_session.scalar(
                    select(KnowledgeDocumentUploadOperation).where(
                        KnowledgeDocumentUploadOperation.id == operation_id
                    )
                )
                if latest is None:
                    outcome = RequeueManualReviewOutcome.NOT_FOUND
                    final_status = None
                elif (
                    str(latest.status)
                    != KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
                ):
                    outcome = RequeueManualReviewOutcome.NOT_MANUAL_REVIEW
                    final_status = str(latest.status)
                else:
                    outcome = RequeueManualReviewOutcome.REJECTED_REFERENCED
                    final_status = str(latest.status)
                await _safe_rollback(update_session)
                return RequeueManualReviewResult(
                    operation_id=operation_id,
                    workspace_id=workspace_id,
                    outcome=outcome,
                    previous_status=previous_status,
                    final_status=final_status,
                    previous_error_code=previous_error_code,
                    redacted_storage_key=redacted_key,
                    object_exists=object_exists,
                    reason=normalized_reason,
                    operator=normalized_operator,
                )

            await update_session.commit()
        except Exception:
            await _safe_rollback(update_session)
            raise

    record_counter_safe(
        "knowledge_document_recovery_manual_review_total",
        labels={"action": "requeued"},
    )
    log_structured_event(
        logger,
        logging.INFO,
        "Requeued MANUAL_REVIEW upload operation to CLEANUP_PENDING.",
        event_name="manual_review_requeued",
        operation_id=str(operation_id),
        status_transition="manual_review->cleanup_pending",
        attempt_count=existing_attempt_count,
        retry_reason=normalized_reason,
        worker_outcome="requeued",
        error_classification=previous_error_code,
        redacted_storage_key=storage_key,
    )

    return RequeueManualReviewResult(
        operation_id=operation_id,
        workspace_id=workspace_id,
        outcome=RequeueManualReviewOutcome.REQUEUED,
        previous_status=previous_status,
        final_status=str(KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING),
        previous_error_code=previous_error_code,
        redacted_storage_key=redacted_key,
        object_exists=object_exists,
        reason=normalized_reason,
        operator=normalized_operator,
        attempt_count=existing_attempt_count,
        max_attempts_override=max_attempts_override,
    )


__all__ = [
    "MAX_REQUEUE_ATTEMPTS_CEILING",
    "RECOVERABLE_STATUSES",
    "REFERENCED_ERROR_CODE",
    "ClaimedUploadOperation",
    "ManualReviewOperationRecord",
    "OperationRecoveryResult",
    "RecoveryLeaseLostError",
    "RecoveryPreviewAction",
    "RequeueManualReviewOutcome",
    "RequeueManualReviewResult",
    "UploadRecoveryBatchResult",
    "UploadRecoveryConfig",
    "UploadRecoveryOutcome",
    "UploadRecoveryPreviewItem",
    "UploadRecoveryPreviewResult",
    "collect_upload_operation_queue_gauges",
    "compute_retry_delay_seconds",
    "format_redacted_storage_key",
    "inspect_manual_review_operations",
    "preview_upload_recovery_batch",
    "requeue_manual_review_operation",
    "run_upload_recovery_batch",
]
