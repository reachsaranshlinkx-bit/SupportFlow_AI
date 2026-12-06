"""Recovery reconciliation for exhausted archive batches with expired leases."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriterConfig,
)

logger = logging.getLogger("supportflow.knowledge_upload_archive_recovery")

DEFAULT_ARCHIVE_RECOVERY_BATCH_SIZE = 50
WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE = "WriterLeaseExpiredMaxAttempts"
VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE = "VerifierLeaseExpiredMaxAttempts"


@dataclass(frozen=True, slots=True)
class UploadArchiveRecoveryResult:
    """Summary of expired exhausted archive leases reconciled to manual review."""

    writer_recovered_count: int
    verifier_recovered_count: int
    total_recovered_count: int
    writer_batch_ids: tuple[UUID, ...]
    verifier_batch_ids: tuple[UUID, ...]


def _validate_aware_now(value: datetime | None) -> datetime:
    if value is None:
        raise RuntimeError("Unable to determine the archive recovery clock.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Archive recovery clock must be timezone-aware.")
    return value


async def _reconcile_one_batch(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    stage: str,
    expected_status: str,
    attempt_column: Any,
    max_attempts: int,
    error_code: str,
    recovery_reason: str,
    actor_user_id: UUID | None,
    now: Callable[[], datetime] | None,
) -> UUID | None:
    """Reconcile at most one expired, exhausted batch in its own transaction."""
    batch_model = KnowledgeDocumentUploadArchiveBatch

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )

        stmt = (
            select(batch_model)
            .where(
                batch_model.status == expected_status,
                attempt_column >= max_attempts,
                batch_model.archive_lease_token.is_not(None),
                batch_model.archive_lease_expires_at <= effective_now,
            )
            .order_by(
                batch_model.archive_lease_expires_at.asc(),
                batch_model.created_at.asc(),
                batch_model.id.asc(),
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )

        batch = await session.scalar(stmt)
        if batch is None:
            return None

        lease_token = batch.archive_lease_token
        attempt_value = (
            batch.attempt_count
            if stage == "writer"
            else batch.verification_attempt_count
        )

        update_stmt = (
            update(batch_model)
            .where(
                batch_model.id == batch.id,
                batch_model.status == expected_status,
                attempt_column >= max_attempts,
                batch_model.archive_lease_token == lease_token,
                batch_model.archive_lease_expires_at <= effective_now,
            )
            .values(
                status=KnowledgeDocumentUploadArchiveBatchStatus.MANUAL_REVIEW.value,
                last_error_code=error_code,
                next_attempt_at=None,
                archive_lease_token=None,
                archive_lease_expires_at=None,
                updated_at=effective_now,
            )
            .returning(batch_model.id)
        )

        updated_id = await session.scalar(update_stmt)
        if updated_id is None:
            return None

        details: dict[str, Any] = {
            "batch_id": str(batch.id),
            "archive_key": batch.archive_key,
            "stage": stage,
            "max_attempts": max_attempts,
            "error_code": error_code,
            "recovery_reason": recovery_reason,
        }
        if stage == "writer":
            details["attempt_count"] = attempt_value
        else:
            details["verification_attempt_count"] = attempt_value

        event = KnowledgeDocumentUploadArchiveEvent(
            batch_id=batch.id,
            operation_id=None,
            actor_user_id=actor_user_id,
            event_type=(
                KnowledgeDocumentUploadArchiveEventType.MANUAL_REVIEW_REQUIRED.value
            ),
            details=details,
        )
        session.add(event)
        await session.flush()
        return batch.id


async def reconcile_expired_archive_leases(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    writer_config: UploadArchiveWriterConfig,
    verifier_config: UploadArchiveVerifierConfig,
    batch_size: int = DEFAULT_ARCHIVE_RECOVERY_BATCH_SIZE,
    actor_user_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchiveRecoveryResult:
    """Move expired, attempt-exhausted writer/verifier batches to manual review."""
    if (
        isinstance(batch_size, bool)
        or not isinstance(batch_size, int)
        or batch_size < 1
    ):
        raise ValueError("batch_size must be a positive integer.")

    writer_batch_ids: list[UUID] = []
    verifier_batch_ids: list[UUID] = []

    writer_exhausted = False
    verifier_exhausted = False
    remaining = batch_size

    while remaining > 0 and not (writer_exhausted and verifier_exhausted):
        if not writer_exhausted:
            reconciled_id = await _reconcile_one_batch(
                session_factory=session_factory,
                stage="writer",
                expected_status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                attempt_column=KnowledgeDocumentUploadArchiveBatch.attempt_count,
                max_attempts=writer_config.max_attempts,
                error_code=WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
                recovery_reason="writer_lease_expired_after_max_attempts",
                actor_user_id=actor_user_id,
                now=now,
            )
            if reconciled_id is None:
                writer_exhausted = True
            else:
                writer_batch_ids.append(reconciled_id)
                remaining -= 1

        if remaining > 0 and not verifier_exhausted:
            reconciled_id = await _reconcile_one_batch(
                session_factory=session_factory,
                stage="verifier",
                expected_status=(
                    KnowledgeDocumentUploadArchiveBatchStatus.ARCHIVE_WRITTEN.value
                ),
                attempt_column=(
                    KnowledgeDocumentUploadArchiveBatch.verification_attempt_count
                ),
                max_attempts=verifier_config.max_attempts,
                error_code=VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE,
                recovery_reason="verifier_lease_expired_after_max_attempts",
                actor_user_id=actor_user_id,
                now=now,
            )
            if reconciled_id is None:
                verifier_exhausted = True
            else:
                verifier_batch_ids.append(reconciled_id)
                remaining -= 1

    total_recovered = len(writer_batch_ids) + len(verifier_batch_ids)
    if total_recovered > 0:
        logger.warning(
            "Reconciled exhausted archive batches with expired leases to manual review.",
            extra={
                "writer_recovered_count": len(writer_batch_ids),
                "verifier_recovered_count": len(verifier_batch_ids),
                "total_recovered_count": total_recovered,
            },
        )

    return UploadArchiveRecoveryResult(
        writer_recovered_count=len(writer_batch_ids),
        verifier_recovered_count=len(verifier_batch_ids),
        total_recovered_count=total_recovered,
        writer_batch_ids=tuple(writer_batch_ids),
        verifier_batch_ids=tuple(verifier_batch_ids),
    )


__all__ = [
    "DEFAULT_ARCHIVE_RECOVERY_BATCH_SIZE",
    "VERIFIER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE",
    "WRITER_LEASE_EXPIRED_MAX_ATTEMPTS_ERROR_CODE",
    "UploadArchiveRecoveryResult",
    "reconcile_expired_archive_leases",
]
