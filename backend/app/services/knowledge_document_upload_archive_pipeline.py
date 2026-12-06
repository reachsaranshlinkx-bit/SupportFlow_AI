"""Orchestration for one knowledge document upload archive processing cycle."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.knowledge_document_upload_archive_recovery import (
    UploadArchiveRecoveryResult,
    reconcile_expired_archive_leases,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerificationResult,
    UploadArchiveVerifierConfig,
    verify_next_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriteOutcome,
    UploadArchiveWriterConfig,
    UploadArchiveWriteResult,
    write_next_upload_archive_batch,
)
from app.services.storage import StorageBackend

logger = logging.getLogger("supportflow.knowledge_upload_archive_pipeline")


@dataclass(frozen=True, slots=True)
class UploadArchivePipelineCycleResult:
    """Results produced by one archive pipeline processing cycle."""

    writer_result: UploadArchiveWriteResult
    verifier_result: UploadArchiveVerificationResult
    verification_batch_id: UUID | None
    recovery_result: UploadArchiveRecoveryResult | None = None


async def run_upload_archive_pipeline_cycle(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    writer_config: UploadArchiveWriterConfig,
    verifier_config: UploadArchiveVerifierConfig,
    actor_user_id: UUID | None = None,
    writer_batch_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
) -> UploadArchivePipelineCycleResult:
    """Run one bounded archive reconciliation, writing, and verification cycle.

    First reconciles any expired archive leases whose maximum attempts have
    been exhausted. Then the writer processes at most one PREPARED batch.

    When writing succeeds or an existing identical archive is recovered,
    the verifier is directed to that same batch.

    Otherwise, the verifier independently searches for another eligible
    ARCHIVE_WRITTEN batch.

    Business logic, database claims, leases, retries and finalization
    remain owned by the existing recovery, writer, and verifier services.
    """
    recovery_result = await reconcile_expired_archive_leases(
        session_factory=session_factory,
        writer_config=writer_config,
        verifier_config=verifier_config,
        actor_user_id=actor_user_id,
        now=now,
    )
    logger.debug(
        "Archive pipeline lease reconciliation completed.",
        extra={
            "writer_recovered_count": recovery_result.writer_recovered_count,
            "verifier_recovered_count": recovery_result.verifier_recovered_count,
            "total_recovered_count": recovery_result.total_recovered_count,
        },
    )

    writer_result = await write_next_upload_archive_batch(
        session_factory=session_factory,
        storage=storage,
        config=writer_config,
        actor_user_id=actor_user_id,
        now=now,
        batch_id=writer_batch_id,
    )

    verification_batch_id: UUID | None = None

    if writer_result.outcome in (
        UploadArchiveWriteOutcome.WRITTEN,
        UploadArchiveWriteOutcome.RECOVERED_EXISTING,
    ):
        verification_batch_id = writer_result.batch_id

    verifier_result = await verify_next_upload_archive_batch(
        session_factory=session_factory,
        storage=storage,
        config=verifier_config,
        batch_id=verification_batch_id,
        actor_user_id=actor_user_id,
        now=now,
    )

    return UploadArchivePipelineCycleResult(
        writer_result=writer_result,
        verifier_result=verifier_result,
        verification_batch_id=verification_batch_id,
        recovery_result=recovery_result,
    )
