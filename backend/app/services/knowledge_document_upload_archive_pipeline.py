"""Orchestration for one knowledge document upload archive processing cycle."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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


@dataclass(frozen=True, slots=True)
class UploadArchivePipelineCycleResult:
    """Results produced by one archive pipeline processing cycle."""

    writer_result: UploadArchiveWriteResult
    verifier_result: UploadArchiveVerificationResult
    verification_batch_id: UUID | None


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
    """Run one bounded archive writing and verification cycle.

    The writer processes at most one PREPARED batch.

    When writing succeeds or an existing identical archive is recovered,
    the verifier is directed to that same batch.

    Otherwise, the verifier independently searches for another eligible
    ARCHIVE_WRITTEN batch.

    Business logic, database claims, leases, retries and finalization
    remain owned by the existing writer and verifier services.
    """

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
    )
