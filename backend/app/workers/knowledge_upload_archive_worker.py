"""Worker orchestration for knowledge document upload archiving."""

import asyncio
import logging
import math
import signal
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from types import FrameType
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.logging_config import configure_logging
from app.db.session import async_session_factory, engine
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    UploadArchiveBatchCreationResult,
    create_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_pipeline import (
    UploadArchivePipelineCycleResult,
    run_upload_archive_pipeline_cycle,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriterConfig,
)
from app.services.storage import StorageBackend, create_storage_backend
from app.workers.health_state import WorkerHealthReporter

logger = logging.getLogger("supportflow.knowledge_upload_archive_worker")


@dataclass(frozen=True, slots=True)
class UploadArchiveWorkerCycleResult:
    """Combined result of one archive worker cycle."""

    created_batch: UploadArchiveBatchCreationResult | None
    pipeline_result: UploadArchivePipelineCycleResult


def _validate_poll_interval(value: float) -> None:
    """Reject invalid worker polling intervals."""

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("poll_interval_seconds must be a positive finite number.")


def _outcome_label(value: object) -> str:
    """Return a safe string representation of an outcome."""

    return str(getattr(value, "value", value))


def _log_cycle_result(result: UploadArchiveWorkerCycleResult) -> None:
    """Log operational identifiers, recovery counts, and sanitized outcomes."""
    writer_result = result.pipeline_result.writer_result
    verifier_result = result.pipeline_result.verifier_result
    recovery_result = getattr(result.pipeline_result, "recovery_result", None)

    created_batch = result.created_batch
    writer_outcome = _outcome_label(writer_result.outcome)
    verifier_outcome = _outcome_label(verifier_result.outcome)
    writer_batch_id = getattr(writer_result, "batch_id", None)
    verification_batch_id = result.pipeline_result.verification_batch_id or getattr(
        verifier_result, "batch_id", None
    )
    writer_error_code = getattr(writer_result, "error_code", None)
    verifier_error_code = getattr(verifier_result, "error_code", None)

    writer_recovered_count = (
        getattr(recovery_result, "writer_recovered_count", 0)
        if recovery_result is not None
        else 0
    )
    verifier_recovered_count = (
        getattr(recovery_result, "verifier_recovered_count", 0)
        if recovery_result is not None
        else 0
    )
    total_recovered_count = (
        getattr(recovery_result, "total_recovered_count", 0)
        if recovery_result is not None
        else 0
    )

    alert_outcomes = {"manual_review", "retryable_failure", "lease_lost"}
    has_alert = (
        total_recovered_count > 0
        or writer_outcome in alert_outcomes
        or verifier_outcome in alert_outcomes
    )
    log_method = logger.warning if has_alert else logger.info

    extra_fields: dict[str, object] = {
        "archive_batch_created": created_batch is not None,
        "archive_batch_id": (
            str(created_batch.batch_id) if created_batch is not None else None
        ),
        "archive_writer_outcome": writer_outcome,
        "archive_writer_batch_id": (
            str(writer_batch_id) if writer_batch_id is not None else None
        ),
        "archive_verifier_outcome": verifier_outcome,
        "verification_batch_id": (
            str(verification_batch_id) if verification_batch_id is not None else None
        ),
        "writer_recovered_count": writer_recovered_count,
        "verifier_recovered_count": verifier_recovered_count,
        "total_recovered_count": total_recovered_count,
    }
    if writer_error_code is not None:
        extra_fields["writer_error_code"] = writer_error_code
    if verifier_error_code is not None:
        extra_fields["verifier_error_code"] = verifier_error_code

    log_method(
        (
            "Knowledge upload archive worker cycle completed | "
            "archive_batch_created=%s | "
            "archive_batch_id=%s | "
            "archive_writer_outcome=%s | "
            "archive_verifier_outcome=%s | "
            "verification_batch_id=%s | "
            "writer_recovered_count=%s | "
            "verifier_recovered_count=%s | "
            "total_recovered_count=%s"
        ),
        created_batch is not None,
        (str(created_batch.batch_id) if created_batch is not None else "none"),
        writer_outcome,
        verifier_outcome,
        (str(verification_batch_id) if verification_batch_id is not None else "none"),
        writer_recovered_count,
        verifier_recovered_count,
        total_recovered_count,
        extra=extra_fields,
    )


async def run_upload_archive_worker_once(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    selection_config: UploadArchiveSelectionConfig,
    writer_config: UploadArchiveWriterConfig,
    verifier_config: UploadArchiveVerifierConfig,
    actor_user_id: UUID | None = None,
    writer_batch_id: UUID | None = None,
    now: Callable[[], datetime] | None = None,
    reason: str = "scheduled_retention",
) -> UploadArchiveWorkerCycleResult:
    """Create an eligible batch, then process the archive pipeline once.

    Selection may be disabled. The writer/verifier pipeline must still run
    so that batches already waiting for processing are not stranded.
    """

    created_batch = await create_upload_archive_batch(
        session_factory=session_factory,
        config=selection_config,
        created_by_user_id=actor_user_id,
        reason=reason,
        now=now,
    )

    pipeline_result = await run_upload_archive_pipeline_cycle(
        session_factory=session_factory,
        storage=storage,
        writer_config=writer_config,
        verifier_config=verifier_config,
        actor_user_id=actor_user_id,
        writer_batch_id=writer_batch_id,
        now=now,
    )

    return UploadArchiveWorkerCycleResult(
        created_batch=created_batch,
        pipeline_result=pipeline_result,
    )


async def _run_health_heartbeat(
    *,
    reporter: WorkerHealthReporter,
    stop_event: asyncio.Event,
    interval_seconds: float,
) -> None:
    """Refresh process liveness independently of archive processing."""

    while not stop_event.is_set():
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=interval_seconds,
            )
            return
        except TimeoutError:
            reporter.heartbeat()


async def run_upload_archive_worker_loop(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    selection_config: UploadArchiveSelectionConfig,
    writer_config: UploadArchiveWriterConfig,
    verifier_config: UploadArchiveVerifierConfig,
    poll_interval_seconds: float = 30,
    stop_event: asyncio.Event | None = None,
    actor_user_id: UUID | None = None,
    health_reporter: WorkerHealthReporter | None = None,
    heartbeat_interval_seconds: float = 10,
) -> None:
    """Run archive cycles with independent process health reporting."""

    _validate_poll_interval(poll_interval_seconds)

    if (
        isinstance(heartbeat_interval_seconds, bool)
        or not isinstance(heartbeat_interval_seconds, (int, float))
        or not math.isfinite(heartbeat_interval_seconds)
        or heartbeat_interval_seconds <= 0
    ):
        raise ValueError("heartbeat_interval_seconds must be a positive finite number.")

    shutdown_event = stop_event or asyncio.Event()

    heartbeat_task: asyncio.Task[None] | None = None

    if health_reporter is not None:
        health_reporter.start()

        heartbeat_task = asyncio.create_task(
            _run_health_heartbeat(
                reporter=health_reporter,
                stop_event=shutdown_event,
                interval_seconds=heartbeat_interval_seconds,
            ),
            name="knowledge-archive-worker-heartbeat",
        )

    logger.info(
        "Knowledge upload archive worker started.",
        extra={"poll_interval_seconds": poll_interval_seconds},
    )

    try:
        while not shutdown_event.is_set():
            if health_reporter is not None:
                health_reporter.cycle_started()

            try:
                result = await run_upload_archive_worker_once(
                    session_factory=session_factory,
                    storage=storage,
                    selection_config=selection_config,
                    writer_config=writer_config,
                    verifier_config=verifier_config,
                    actor_user_id=actor_user_id,
                )

            except asyncio.CancelledError:
                raise

            except Exception:
                if health_reporter is not None:
                    health_reporter.cycle_failed()

                logger.exception("Knowledge upload archive worker cycle failed.")

            else:
                if health_reporter is not None:
                    health_reporter.cycle_completed()

                _log_cycle_result(result)

            try:
                await asyncio.wait_for(
                    shutdown_event.wait(),
                    timeout=poll_interval_seconds,
                )
            except TimeoutError:
                pass

    finally:
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            await asyncio.gather(
                heartbeat_task,
                return_exceptions=True,
            )

        if health_reporter is not None:
            health_reporter.stop()

    logger.info("Knowledge upload archive worker stopped.")


async def run_upload_archive_worker_process() -> None:
    """Initialize and run the standalone archive worker process."""

    # Configure logging before emitting any worker messages.
    configure_logging(debug=settings.DEBUG)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_handlers = {}

    def handle_shutdown(
        _signum: int,
        _frame: FrameType | None,
    ) -> None:
        logger.info("Archive worker shutdown requested.")
        loop.call_soon_threadsafe(stop_event.set)

    try:
        # Capture and register process shutdown handlers.
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(
                signum,
                handle_shutdown,
            )

        storage = create_storage_backend(settings)

        selection_config = UploadArchiveSelectionConfig(
            enabled=settings.UPLOAD_ARCHIVE_SELECTION_ENABLED,
            retention_days=settings.UPLOAD_ARCHIVE_RETENTION_DAYS,
            batch_size=settings.UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE,
        )

        writer_config = UploadArchiveWriterConfig.from_settings(settings)

        verifier_config = UploadArchiveVerifierConfig.from_settings(settings)

        logger.info("Starting standalone knowledge archive worker.")

        await run_upload_archive_worker_loop(
            session_factory=async_session_factory,
            storage=storage,
            selection_config=selection_config,
            writer_config=writer_config,
            verifier_config=verifier_config,
            poll_interval_seconds=(
                settings.UPLOAD_ARCHIVE_WORKER_POLL_INTERVAL_SECONDS
            ),
            stop_event=stop_event,
            health_reporter=WorkerHealthReporter(),
            heartbeat_interval_seconds=10,
        )

    finally:
        # Restore original process signal handlers.
        for signum, previous_handler in previous_handlers.items():
            signal.signal(signum, previous_handler)

        # Release database connections and the connection pool.
        await engine.dispose()

        logger.info("Archive worker resources released.")


def main() -> None:
    """Run the standalone archive worker."""
    asyncio.run(run_upload_archive_worker_process())


if __name__ == "__main__":
    main()
