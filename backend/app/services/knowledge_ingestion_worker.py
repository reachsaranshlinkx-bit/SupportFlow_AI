"""Durable claiming, lease fencing, retry, and recovery for knowledge ingestion jobs."""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models.knowledge import (
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)

logger = logging.getLogger("supportflow.knowledge_ingestion_worker_service")

LEASE_EXPIRED_ERROR_CODE = "lease_expired"
_SAFE_ERROR_CODE_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class IngestionLeaseLostError(Exception):
    """The ingestion worker lost ownership of its fenced job lease."""


class PermanentIngestionError(Exception):
    """Explicitly non-retryable ingestion failure that should dead-letter immediately."""

    def __init__(
        self,
        message: str = "Permanent ingestion failure.",
        *,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code


class RetryableIngestionError(Exception):
    """Explicitly retryable ingestion failure."""

    def __init__(
        self,
        message: str = "Retryable ingestion failure.",
        *,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code


class KnowledgeIngestionJobOutcome(StrEnum):
    """Outcome of attempting to process one knowledge ingestion job."""

    COMPLETED = "completed"
    NO_CANDIDATE = "no_candidate"
    LEASE_LOST = "lease_lost"
    RETRY_SCHEDULED = "retry_scheduled"
    DEAD_LETTERED = "dead_lettered"


@dataclass(frozen=True, slots=True)
class KnowledgeIngestionWorkerConfig:
    """Validated lease, heartbeat, retry, and recovery settings for ingestion."""

    lease_seconds: float = 120.0
    heartbeat_interval_seconds: float | None = 30.0
    max_attempts: int = 5
    base_backoff_seconds: int = 30
    max_backoff_seconds: int = 1800
    recovery_batch_size: int = 50

    def __post_init__(self) -> None:
        if isinstance(self.lease_seconds, bool) or self.lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive.")
        if self.heartbeat_interval_seconds is not None:
            if (
                isinstance(self.heartbeat_interval_seconds, bool)
                or self.heartbeat_interval_seconds <= 0
            ):
                raise ValueError("heartbeat_interval_seconds must be positive.")
            if self.heartbeat_interval_seconds >= self.lease_seconds:
                raise ValueError(
                    "heartbeat_interval_seconds must be strictly less than lease_seconds."
                )
        if isinstance(self.max_attempts, bool) or self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1.")
        if isinstance(self.base_backoff_seconds, bool) or self.base_backoff_seconds < 1:
            raise ValueError("base_backoff_seconds must be at least 1.")
        if (
            isinstance(self.max_backoff_seconds, bool)
            or self.max_backoff_seconds < self.base_backoff_seconds
        ):
            raise ValueError(
                "max_backoff_seconds must be greater than or equal to base_backoff_seconds."
            )
        if isinstance(self.recovery_batch_size, bool) or self.recovery_batch_size < 1:
            raise ValueError("recovery_batch_size must be at least 1.")

    @classmethod
    def from_settings(
        cls,
        settings_obj: Settings,
    ) -> KnowledgeIngestionWorkerConfig:
        """Build an ingestion worker configuration from application settings."""
        return cls(
            lease_seconds=settings_obj.KNOWLEDGE_INGESTION_LEASE_SECONDS,
            heartbeat_interval_seconds=(
                settings_obj.KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS
            ),
            max_attempts=settings_obj.KNOWLEDGE_INGESTION_MAX_ATTEMPTS,
            base_backoff_seconds=settings_obj.KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS,
            max_backoff_seconds=settings_obj.KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS,
            recovery_batch_size=settings_obj.KNOWLEDGE_INGESTION_RECOVERY_BATCH_SIZE,
        )


@dataclass(frozen=True, slots=True)
class ClaimedKnowledgeIngestionJob:
    """Immutable snapshot of one claimed knowledge ingestion job."""

    job_id: UUID
    workspace_id: UUID
    document_id: UUID
    version_id: UUID
    attempt_count: int
    lease_token: UUID


@dataclass(frozen=True, slots=True)
class KnowledgeIngestionJobExecutionResult:
    """Structured result of executing one ingestion job."""

    outcome: KnowledgeIngestionJobOutcome
    job_id: UUID | None = None
    workspace_id: UUID | None = None
    document_id: UUID | None = None
    version_id: UUID | None = None
    attempt_count: int | None = None
    error_code: str | None = None
    next_attempt_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class KnowledgeIngestionRecoveryResult:
    """Structured result of recovering expired ingestion job leases."""

    recovered_count: int
    retried_count: int
    dead_lettered_count: int
    recovered_job_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class KnowledgeIngestionWorkerCycleResult:
    """Combined result of one ingestion worker cycle."""

    recovery_result: KnowledgeIngestionRecoveryResult
    execution_result: KnowledgeIngestionJobExecutionResult


IngestionJobHandler = Callable[[ClaimedKnowledgeIngestionJob], Awaitable[None]]


def _validate_aware_now(value: datetime | None) -> datetime:
    if value is None:
        raise RuntimeError("Unable to determine the ingestion worker clock.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Ingestion worker clock must be timezone-aware.")
    return value


def _sanitize_error_code(
    raw_code: str | None, *, fallback: str = "IngestionError"
) -> str:
    if not raw_code or not isinstance(raw_code, str):
        return fallback
    cleaned = _SAFE_ERROR_CODE_RE.sub("_", raw_code.strip()).strip("_.")
    if not cleaned:
        return fallback
    return cleaned[:128]


def classify_ingestion_exception(exc: BaseException) -> tuple[bool, str]:
    """Classify an exception as (is_permanent, sanitized_error_code)."""
    if isinstance(exc, PermanentIngestionError):
        code = _sanitize_error_code(exc.error_code or type(exc).__name__)
        return True, code
    if isinstance(exc, RetryableIngestionError):
        code = _sanitize_error_code(exc.error_code or type(exc).__name__)
        return False, code
    return False, _sanitize_error_code(type(exc).__name__)


def compute_ingestion_retry_delay_seconds(
    *,
    attempt_count: int,
    base_backoff_seconds: int,
    max_backoff_seconds: int,
    jitter_fn: Callable[[], float] | None = None,
) -> int:
    """Compute bounded exponential backoff with jitter in seconds for retries."""
    if isinstance(attempt_count, bool) or attempt_count < 1:
        raise ValueError("attempt_count must be a positive integer.")
    if isinstance(base_backoff_seconds, bool) or base_backoff_seconds < 1:
        raise ValueError("base_backoff_seconds must be a positive integer.")
    if (
        isinstance(max_backoff_seconds, bool)
        or max_backoff_seconds < base_backoff_seconds
    ):
        raise ValueError(
            "max_backoff_seconds must be greater than or equal to base_backoff_seconds."
        )
    exponent = max(0, attempt_count - 1)
    capped_delay = min(base_backoff_seconds * (2**exponent), max_backoff_seconds)
    min_delay = max(1, capped_delay // 2)
    jitter_span = capped_delay - min_delay
    raw_factor = jitter_fn() if jitter_fn is not None else random.random()
    factor = min(1.0, max(0.0, float(raw_factor)))
    return min_delay + round(factor * jitter_span)


async def claim_next_knowledge_ingestion_job(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: KnowledgeIngestionWorkerConfig,
    now: Callable[[], datetime] | None = None,
) -> ClaimedKnowledgeIngestionJob | None:
    """Claim one eligible ingestion job with SKIP LOCKED and a fresh lease token."""
    lease_delta = timedelta(seconds=config.lease_seconds)

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        lease_expires_at = effective_now + lease_delta

        stmt = (
            select(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.status.in_(
                    (
                        KnowledgeIngestionJobStatus.PENDING.value,
                        KnowledgeIngestionJobStatus.RETRY_WAIT.value,
                    )
                ),
                or_(
                    KnowledgeIngestionJob.next_attempt_at.is_(None),
                    KnowledgeIngestionJob.next_attempt_at <= effective_now,
                ),
                KnowledgeIngestionJob.attempt_count < config.max_attempts,
            )
            .order_by(
                KnowledgeIngestionJob.next_attempt_at.asc().nullsfirst(),
                KnowledgeIngestionJob.created_at.asc(),
                KnowledgeIngestionJob.id.asc(),
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )

        job = await session.scalar(stmt)
        if job is None:
            return None

        lease_token = uuid4()
        job.status = KnowledgeIngestionJobStatus.PROCESSING.value
        job.attempt_count += 1
        job.last_attempt_at = effective_now
        job.started_at = effective_now
        job.lease_token = lease_token
        job.lease_expires_at = lease_expires_at
        job.next_attempt_at = None
        job.updated_at = effective_now
        await session.flush()

        return ClaimedKnowledgeIngestionJob(
            job_id=job.id,
            workspace_id=job.workspace_id,
            document_id=job.document_id,
            version_id=job.version_id,
            attempt_count=job.attempt_count,
            lease_token=lease_token,
        )


async def renew_knowledge_ingestion_lease(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    job_id: UUID,
    lease_token: UUID,
    config: KnowledgeIngestionWorkerConfig,
    now: Callable[[], datetime] | None = None,
) -> bool:
    """Extend lease_expires_at atomically; return False when ownership is lost."""
    lease_delta = timedelta(seconds=config.lease_seconds)

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )
        new_expiry = effective_now + lease_delta

        stmt = (
            update(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.id == job_id,
                KnowledgeIngestionJob.status
                == KnowledgeIngestionJobStatus.PROCESSING.value,
                KnowledgeIngestionJob.lease_token == lease_token,
                KnowledgeIngestionJob.lease_expires_at > effective_now,
            )
            .values(
                lease_expires_at=new_expiry,
                updated_at=effective_now,
            )
            .returning(KnowledgeIngestionJob.id)
        )
        renewed_id = await session.scalar(stmt)
        return renewed_id is not None


async def complete_knowledge_ingestion_job(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    job_id: UUID,
    lease_token: UUID,
    now: Callable[[], datetime] | None = None,
) -> bool:
    """Conditionally transition a leased processing job to completed."""
    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )

        stmt = (
            update(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.id == job_id,
                KnowledgeIngestionJob.status
                == KnowledgeIngestionJobStatus.PROCESSING.value,
                KnowledgeIngestionJob.lease_token == lease_token,
                KnowledgeIngestionJob.lease_expires_at > effective_now,
            )
            .values(
                status=KnowledgeIngestionJobStatus.COMPLETED.value,
                completed_at=effective_now,
                lease_token=None,
                lease_expires_at=None,
                next_attempt_at=None,
                last_error_code=None,
                updated_at=effective_now,
            )
            .returning(KnowledgeIngestionJob.id)
        )
        completed_id = await session.scalar(stmt)
        return completed_id is not None


async def fail_knowledge_ingestion_job(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedKnowledgeIngestionJob,
    config: KnowledgeIngestionWorkerConfig,
    error: BaseException,
    now: Callable[[], datetime] | None = None,
) -> KnowledgeIngestionJobExecutionResult:
    """Conditionally transition a failed processing job to retry_wait or dead_letter."""
    is_permanent, error_code = classify_ingestion_exception(error)
    is_dead_letter = is_permanent or claimed.attempt_count >= config.max_attempts

    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )

        if is_dead_letter:
            next_attempt_at = None
            values = {
                "status": KnowledgeIngestionJobStatus.DEAD_LETTER.value,
                "dead_lettered_at": effective_now,
                "next_attempt_at": None,
                "lease_token": None,
                "lease_expires_at": None,
                "last_error_code": error_code,
                "updated_at": effective_now,
            }
            outcome = KnowledgeIngestionJobOutcome.DEAD_LETTERED
        else:
            delay_seconds = compute_ingestion_retry_delay_seconds(
                attempt_count=claimed.attempt_count,
                base_backoff_seconds=config.base_backoff_seconds,
                max_backoff_seconds=config.max_backoff_seconds,
            )
            next_attempt_at = effective_now + timedelta(seconds=delay_seconds)
            values = {
                "status": KnowledgeIngestionJobStatus.RETRY_WAIT.value,
                "next_attempt_at": next_attempt_at,
                "lease_token": None,
                "lease_expires_at": None,
                "last_error_code": error_code,
                "updated_at": effective_now,
            }
            outcome = KnowledgeIngestionJobOutcome.RETRY_SCHEDULED

        stmt = (
            update(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.id == claimed.job_id,
                KnowledgeIngestionJob.status
                == KnowledgeIngestionJobStatus.PROCESSING.value,
                KnowledgeIngestionJob.lease_token == claimed.lease_token,
                KnowledgeIngestionJob.lease_expires_at > effective_now,
            )
            .values(**values)
            .returning(KnowledgeIngestionJob.id)
        )
        updated_id = await session.scalar(stmt)
        if updated_id is None:
            return KnowledgeIngestionJobExecutionResult(
                outcome=KnowledgeIngestionJobOutcome.LEASE_LOST,
                job_id=claimed.job_id,
                workspace_id=claimed.workspace_id,
                document_id=claimed.document_id,
                version_id=claimed.version_id,
                attempt_count=claimed.attempt_count,
                error_code=error_code,
            )

        target_version_status = (
            KnowledgeProcessingStatus.FAILED.value
            if is_dead_letter
            else KnowledgeProcessingStatus.PENDING.value
        )
        await session.execute(
            update(KnowledgeDocumentVersion)
            .where(
                KnowledgeDocumentVersion.id == claimed.version_id,
                KnowledgeDocumentVersion.workspace_id == claimed.workspace_id,
                KnowledgeDocumentVersion.document_id == claimed.document_id,
                KnowledgeDocumentVersion.processing_status
                != KnowledgeProcessingStatus.INDEXED.value,
            )
            .values(
                processing_status=target_version_status,
                updated_at=effective_now,
            )
        )

        return KnowledgeIngestionJobExecutionResult(
            outcome=outcome,
            job_id=claimed.job_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            attempt_count=claimed.attempt_count,
            error_code=error_code,
            next_attempt_at=next_attempt_at,
        )


async def recover_expired_knowledge_ingestion_jobs(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: KnowledgeIngestionWorkerConfig,
    now: Callable[[], datetime] | None = None,
) -> KnowledgeIngestionRecoveryResult:
    """Reclaim expired processing leases without incrementing attempt_count."""
    async with session_factory() as session, session.begin():
        effective_now = _validate_aware_now(
            await session.scalar(select(func.now())) if now is None else now()
        )

        stmt = (
            select(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.status
                == KnowledgeIngestionJobStatus.PROCESSING.value,
                KnowledgeIngestionJob.lease_expires_at <= effective_now,
            )
            .order_by(
                KnowledgeIngestionJob.lease_expires_at.asc(),
                KnowledgeIngestionJob.created_at.asc(),
                KnowledgeIngestionJob.id.asc(),
            )
            .limit(config.recovery_batch_size)
            .with_for_update(skip_locked=True)
        )

        expired_jobs = list((await session.scalars(stmt)).all())
        if not expired_jobs:
            return KnowledgeIngestionRecoveryResult(
                recovered_count=0,
                retried_count=0,
                dead_lettered_count=0,
                recovered_job_ids=(),
            )

        retried_count = 0
        dead_lettered_count = 0
        recovered_ids: list[UUID] = []

        for job in expired_jobs:
            job.lease_token = None
            job.lease_expires_at = None
            job.last_error_code = LEASE_EXPIRED_ERROR_CODE
            job.updated_at = effective_now

            if job.attempt_count >= config.max_attempts:
                job.status = KnowledgeIngestionJobStatus.DEAD_LETTER.value
                job.dead_lettered_at = effective_now
                job.next_attempt_at = None
                dead_lettered_count += 1
                target_version_status = KnowledgeProcessingStatus.FAILED.value
            else:
                delay_seconds = compute_ingestion_retry_delay_seconds(
                    attempt_count=max(1, job.attempt_count),
                    base_backoff_seconds=config.base_backoff_seconds,
                    max_backoff_seconds=config.max_backoff_seconds,
                )
                job.status = KnowledgeIngestionJobStatus.RETRY_WAIT.value
                job.next_attempt_at = effective_now + timedelta(seconds=delay_seconds)
                retried_count += 1
                target_version_status = KnowledgeProcessingStatus.PENDING.value

            await session.execute(
                update(KnowledgeDocumentVersion)
                .where(
                    KnowledgeDocumentVersion.id == job.version_id,
                    KnowledgeDocumentVersion.workspace_id == job.workspace_id,
                    KnowledgeDocumentVersion.document_id == job.document_id,
                    KnowledgeDocumentVersion.processing_status
                    != KnowledgeProcessingStatus.INDEXED.value,
                )
                .values(
                    processing_status=target_version_status,
                    updated_at=effective_now,
                )
            )

            recovered_ids.append(job.id)

        await session.flush()

        return KnowledgeIngestionRecoveryResult(
            recovered_count=len(recovered_ids),
            retried_count=retried_count,
            dead_lettered_count=dead_lettered_count,
            recovered_job_ids=tuple(recovered_ids),
        )


def _compute_heartbeat_safety_margin(
    *,
    lease_seconds: float,
    heartbeat_interval_seconds: float,
) -> float:
    """Compute a conservative safety margin before the DB lease expires."""
    return min(
        5.0,
        heartbeat_interval_seconds * 0.5,
        (lease_seconds - heartbeat_interval_seconds) * 0.5,
    )


async def _run_job_lease_heartbeat(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedKnowledgeIngestionJob,
    config: KnowledgeIngestionWorkerConfig,
    now: Callable[[], datetime] | None,
    stop_event: asyncio.Event,
    lease_lost_event: asyncio.Event,
    initial_conservative_deadline: float,
    startup_ready_event: asyncio.Event | None = None,
) -> None:
    interval = config.heartbeat_interval_seconds
    if interval is None:
        if startup_ready_event is not None:
            startup_ready_event.set()
        return

    loop = asyncio.get_running_loop()
    safety_margin = _compute_heartbeat_safety_margin(
        lease_seconds=config.lease_seconds,
        heartbeat_interval_seconds=interval,
    )
    effective_lease_window = config.lease_seconds - safety_margin
    conservative_deadline = initial_conservative_deadline

    while not stop_event.is_set():
        remaining = conservative_deadline - loop.time()
        if remaining <= 0:
            logger.warning(
                "Ingestion job conservative lease deadline reached without renewal.",
                extra={"job_id": str(claimed.job_id)},
            )
            lease_lost_event.set()
            if startup_ready_event is not None:
                startup_ready_event.set()
            return

        if startup_ready_event is not None and not startup_ready_event.is_set():
            startup_ready_event.set()

        sleep_seconds = min(interval, remaining)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=sleep_seconds)
            return
        except TimeoutError:
            pass

        attempt_started = loop.time()
        remaining = conservative_deadline - attempt_started
        if remaining <= 0:
            logger.warning(
                "Ingestion job conservative lease deadline reached before renewal.",
                extra={"job_id": str(claimed.job_id)},
            )
            lease_lost_event.set()
            return

        try:
            renewed = await asyncio.wait_for(
                renew_knowledge_ingestion_lease(
                    session_factory=session_factory,
                    job_id=claimed.job_id,
                    lease_token=claimed.lease_token,
                    config=config,
                    now=now,
                ),
                timeout=remaining,
            )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            logger.warning(
                "Ingestion job lease heartbeat timed out before deadline.",
                extra={"job_id": str(claimed.job_id)},
            )
            if loop.time() >= conservative_deadline:
                lease_lost_event.set()
                return
            continue
        except Exception:  # noqa: BLE001
            logger.warning(
                "Ingestion job lease heartbeat failed transiently.",
                extra={"job_id": str(claimed.job_id)},
            )
            if loop.time() >= conservative_deadline:
                lease_lost_event.set()
                return
            continue

        if not renewed:
            async with session_factory() as session:
                current_status = await session.scalar(
                    select(KnowledgeIngestionJob.status).where(
                        KnowledgeIngestionJob.id == claimed.job_id,
                        KnowledgeIngestionJob.workspace_id == claimed.workspace_id,
                    )
                )
            if current_status == KnowledgeIngestionJobStatus.COMPLETED.value:
                return
            logger.warning(
                "Ingestion job lease ownership lost during processing.",
                extra={"job_id": str(claimed.job_id)},
            )
            lease_lost_event.set()
            return

        conservative_deadline = attempt_started + effective_lease_window


async def _run_handler_with_lease_heartbeat(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedKnowledgeIngestionJob,
    config: KnowledgeIngestionWorkerConfig,
    handler: IngestionJobHandler,
    now: Callable[[], datetime] | None,
    initial_conservative_deadline: float | None = None,
) -> None:
    if config.heartbeat_interval_seconds is None:
        await handler(claimed)
        return

    if initial_conservative_deadline is None:
        raise ValueError(
            "initial_conservative_deadline is required when heartbeat is enabled."
        )

    loop = asyncio.get_running_loop()
    if loop.time() >= initial_conservative_deadline:
        raise IngestionLeaseLostError(
            "Ingestion job lease ownership lost before handler invocation."
        )

    stop_event = asyncio.Event()
    lease_lost_event = asyncio.Event()
    startup_ready_event = asyncio.Event()
    handler_task: asyncio.Task[None] | None = None
    lease_lost_task: asyncio.Task[bool] | None = None
    heartbeat_task = asyncio.create_task(
        _run_job_lease_heartbeat(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            now=now,
            stop_event=stop_event,
            lease_lost_event=lease_lost_event,
            initial_conservative_deadline=initial_conservative_deadline,
            startup_ready_event=startup_ready_event,
        )
    )

    async def _guarded_handler() -> None:
        if lease_lost_event.is_set() or loop.time() >= initial_conservative_deadline:
            lease_lost_event.set()
            return
        await handler(claimed)

    try:
        await startup_ready_event.wait()
        if lease_lost_event.is_set() or loop.time() >= initial_conservative_deadline:
            raise IngestionLeaseLostError(
                "Ingestion job lease ownership lost before handler invocation."
            )

        handler_task = asyncio.create_task(_guarded_handler())
        lease_lost_task = asyncio.create_task(lease_lost_event.wait())

        done, _ = await asyncio.wait(
            {handler_task, lease_lost_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if lease_lost_task in done and handler_task not in done:
            handler_task.cancel()
            with suppress(asyncio.CancelledError):
                await handler_task
            raise IngestionLeaseLostError(
                "Ingestion job lease ownership lost during processing."
            )

        await handler_task
        if lease_lost_event.is_set():
            raise IngestionLeaseLostError(
                "Ingestion job lease ownership lost during processing."
            )
    finally:
        stop_event.set()
        for task in (lease_lost_task, heartbeat_task):
            if task is not None:
                if not task.done():
                    task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        if handler_task is not None and not handler_task.done():
            handler_task.cancel()
            with suppress(asyncio.CancelledError):
                await handler_task


async def process_next_knowledge_ingestion_job(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    config: KnowledgeIngestionWorkerConfig,
    handler: IngestionJobHandler,
    now: Callable[[], datetime] | None = None,
) -> KnowledgeIngestionJobExecutionResult:
    """Claim, process with lease heartbeat, and finalize one ingestion job."""
    claim_started_monotonic = asyncio.get_running_loop().time()
    claimed = await claim_next_knowledge_ingestion_job(
        session_factory=session_factory,
        config=config,
        now=now,
    )
    if claimed is None:
        return KnowledgeIngestionJobExecutionResult(
            outcome=KnowledgeIngestionJobOutcome.NO_CANDIDATE
        )

    initial_conservative_deadline: float | None = None
    if config.heartbeat_interval_seconds is not None:
        safety_margin = _compute_heartbeat_safety_margin(
            lease_seconds=config.lease_seconds,
            heartbeat_interval_seconds=config.heartbeat_interval_seconds,
        )
        initial_conservative_deadline = (
            claim_started_monotonic + config.lease_seconds - safety_margin
        )

    try:
        await _run_handler_with_lease_heartbeat(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            handler=handler,
            now=now,
            initial_conservative_deadline=initial_conservative_deadline,
        )
    except IngestionLeaseLostError:
        return KnowledgeIngestionJobExecutionResult(
            outcome=KnowledgeIngestionJobOutcome.LEASE_LOST,
            job_id=claimed.job_id,
            workspace_id=claimed.workspace_id,
            document_id=claimed.document_id,
            version_id=claimed.version_id,
            attempt_count=claimed.attempt_count,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        return await fail_knowledge_ingestion_job(
            session_factory=session_factory,
            claimed=claimed,
            config=config,
            error=exc,
            now=now,
        )

    completed = await complete_knowledge_ingestion_job(
        session_factory=session_factory,
        job_id=claimed.job_id,
        lease_token=claimed.lease_token,
        now=now,
    )
    if not completed:
        # Handlers that persist chunks and mark the job COMPLETED atomically in
        # their final fenced transaction will already have transitioned the row.
        async with session_factory() as session:
            current_status = await session.scalar(
                select(KnowledgeIngestionJob.status).where(
                    KnowledgeIngestionJob.id == claimed.job_id,
                    KnowledgeIngestionJob.workspace_id == claimed.workspace_id,
                )
            )
        if current_status != KnowledgeIngestionJobStatus.COMPLETED.value:
            return KnowledgeIngestionJobExecutionResult(
                outcome=KnowledgeIngestionJobOutcome.LEASE_LOST,
                job_id=claimed.job_id,
                workspace_id=claimed.workspace_id,
                document_id=claimed.document_id,
                version_id=claimed.version_id,
                attempt_count=claimed.attempt_count,
            )

    return KnowledgeIngestionJobExecutionResult(
        outcome=KnowledgeIngestionJobOutcome.COMPLETED,
        job_id=claimed.job_id,
        workspace_id=claimed.workspace_id,
        document_id=claimed.document_id,
        version_id=claimed.version_id,
        attempt_count=claimed.attempt_count,
    )
