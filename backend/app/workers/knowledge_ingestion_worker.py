"""Worker orchestration for durable Knowledge Base ingestion jobs."""

from __future__ import annotations

import asyncio
import logging
import math
import signal
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import FrameType

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.logging_config import configure_logging
from app.db.session import async_session_factory, engine
from app.services.embeddings import EmbeddingProvider, OpenAIEmbeddingProvider
from app.services.knowledge_ingestion_processor import (
    build_knowledge_ingestion_handler,
)
from app.services.knowledge_ingestion_worker import (
    IngestionJobHandler,
    KnowledgeIngestionJobOutcome,
    KnowledgeIngestionWorkerConfig,
    KnowledgeIngestionWorkerCycleResult,
    process_next_knowledge_ingestion_job,
    recover_expired_knowledge_ingestion_jobs,
)
from app.services.storage import create_storage_backend
from app.workers.health_state import WorkerHealthReporter

logger = logging.getLogger("supportflow.knowledge_ingestion_worker")

DEFAULT_INGESTION_HEALTH_FILE = Path(
    "/tmp/supportflow-knowledge-ingestion-worker-health.json"
)


def _validate_positive_finite(value: float, *, name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} must be a positive finite number.")


def _outcome_label(value: object) -> str:
    return str(getattr(value, "value", value))


def _log_cycle_result(result: KnowledgeIngestionWorkerCycleResult) -> None:
    """Log sanitized operational identifiers, recovery counts, and job outcomes."""
    recovery = result.recovery_result
    execution = result.execution_result
    outcome = _outcome_label(execution.outcome)

    has_alert = recovery.recovered_count > 0 or outcome in {
        KnowledgeIngestionJobOutcome.LEASE_LOST.value,
        KnowledgeIngestionJobOutcome.RETRY_SCHEDULED.value,
        KnowledgeIngestionJobOutcome.DEAD_LETTERED.value,
    }
    log_method = logger.warning if has_alert else logger.info

    extra_fields: dict[str, object] = {
        "recovered_count": recovery.recovered_count,
        "retried_count": recovery.retried_count,
        "dead_lettered_count": recovery.dead_lettered_count,
        "ingestion_outcome": outcome,
        "job_id": str(execution.job_id) if execution.job_id is not None else None,
        "workspace_id": (
            str(execution.workspace_id) if execution.workspace_id is not None else None
        ),
        "document_id": (
            str(execution.document_id) if execution.document_id is not None else None
        ),
        "version_id": (
            str(execution.version_id) if execution.version_id is not None else None
        ),
        "attempt_count": execution.attempt_count,
    }
    if execution.error_code is not None:
        extra_fields["error_code"] = execution.error_code

    log_method(
        (
            "Knowledge ingestion worker cycle completed | "
            "recovered_count=%s | "
            "ingestion_outcome=%s | "
            "job_id=%s | "
            "attempt_count=%s"
        ),
        recovery.recovered_count,
        outcome,
        str(execution.job_id) if execution.job_id is not None else "none",
        execution.attempt_count if execution.attempt_count is not None else "none",
        extra=extra_fields,
    )


async def run_knowledge_ingestion_worker_once(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: KnowledgeIngestionWorkerConfig,
    handler: IngestionJobHandler,
    now: Callable[[], datetime] | None = None,
) -> KnowledgeIngestionWorkerCycleResult:
    """Recover expired leases and process at most one eligible ingestion job."""
    if handler is None or not callable(handler):
        raise ValueError("An explicit ingestion job handler is required.")

    recovery_result = await recover_expired_knowledge_ingestion_jobs(
        session_factory=session_factory,
        config=config,
        now=now,
    )
    execution_result = await process_next_knowledge_ingestion_job(
        session_factory=session_factory,
        config=config,
        handler=handler,
        now=now,
    )
    return KnowledgeIngestionWorkerCycleResult(
        recovery_result=recovery_result,
        execution_result=execution_result,
    )


async def _run_health_heartbeat(
    *,
    reporter: WorkerHealthReporter,
    stop_event: asyncio.Event,
    interval_seconds: float,
) -> None:
    """Refresh process liveness independently of ingestion job processing."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            return
        except TimeoutError:
            reporter.heartbeat()


async def run_knowledge_ingestion_worker_loop(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: KnowledgeIngestionWorkerConfig,
    handler: IngestionJobHandler,
    poll_interval_seconds: float = 30,
    stop_event: asyncio.Event | None = None,
    health_reporter: WorkerHealthReporter | None = None,
    heartbeat_interval_seconds: float = 10,
) -> None:
    """Run ingestion worker cycles with independent process health reporting."""
    _validate_positive_finite(poll_interval_seconds, name="poll_interval_seconds")
    _validate_positive_finite(
        heartbeat_interval_seconds, name="heartbeat_interval_seconds"
    )
    if handler is None or not callable(handler):
        raise ValueError("An explicit ingestion job handler is required.")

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
            name="knowledge-ingestion-worker-heartbeat",
        )

    logger.info(
        "Knowledge ingestion worker started.",
        extra={"poll_interval_seconds": poll_interval_seconds},
    )

    try:
        while not shutdown_event.is_set():
            if health_reporter is not None:
                health_reporter.cycle_started()

            try:
                result = await run_knowledge_ingestion_worker_once(
                    session_factory=session_factory,
                    config=config,
                    handler=handler,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                if health_reporter is not None:
                    health_reporter.cycle_failed()
                logger.exception("Knowledge ingestion worker cycle failed.")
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
            await asyncio.gather(heartbeat_task, return_exceptions=True)

        if health_reporter is not None:
            health_reporter.stop()

    logger.info("Knowledge ingestion worker stopped.")


async def run_knowledge_ingestion_worker_process(
    *,
    handler: IngestionJobHandler | None = None,
) -> None:
    """Initialize and run the standalone ingestion worker process."""
    configure_logging(debug=settings.DEBUG)

    owned_provider: EmbeddingProvider | None = None
    if handler is None:
        if settings.OPENAI_API_KEY is None:
            logger.error(
                "Knowledge ingestion worker cannot start without OPENAI_API_KEY."
            )
            await engine.dispose()
            raise RuntimeError(
                "OPENAI_API_KEY is required to run the standalone knowledge "
                "ingestion worker."
            )
        storage = create_storage_backend(settings)
        owned_provider = OpenAIEmbeddingProvider.from_settings(settings)
        handler = build_knowledge_ingestion_handler(
            session_factory=async_session_factory,
            storage=storage,
            embedding_provider=owned_provider,
        )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_handlers = {}

    def handle_shutdown(
        _signum: int,
        _frame: FrameType | None,
    ) -> None:
        logger.info("Knowledge ingestion worker shutdown requested.")
        loop.call_soon_threadsafe(stop_event.set)

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, handle_shutdown)

        config = KnowledgeIngestionWorkerConfig.from_settings(settings)
        logger.info("Starting standalone knowledge ingestion worker.")

        await run_knowledge_ingestion_worker_loop(
            session_factory=async_session_factory,
            config=config,
            handler=handler,
            poll_interval_seconds=(
                settings.KNOWLEDGE_INGESTION_WORKER_POLL_INTERVAL_SECONDS
            ),
            stop_event=stop_event,
            health_reporter=WorkerHealthReporter(path=DEFAULT_INGESTION_HEALTH_FILE),
            heartbeat_interval_seconds=10,
        )
    finally:
        for signum, previous_handler in previous_handlers.items():
            signal.signal(signum, previous_handler)

        if owned_provider is not None:
            await owned_provider.aclose()

        await engine.dispose()
        logger.info("Knowledge ingestion worker resources released.")


def main() -> None:
    """Run the standalone knowledge ingestion worker."""
    asyncio.run(run_knowledge_ingestion_worker_process())


if __name__ == "__main__":
    main()
