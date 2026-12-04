"""Standalone single-batch CLI worker and operational controls for upload recovery."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

# Ensure backend root is on sys.path when invoked directly as a script.
_BACKEND_ROOT = str(Path(__file__).resolve().parents[2])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.config import settings as default_settings
from app.db.session import async_session_factory, engine
from app.models.knowledge_upload import KnowledgeDocumentUploadOperation
from app.services.knowledge_document_upload_recovery import (
    MAX_REQUEUE_ATTEMPTS_CEILING,
    ManualReviewOperationRecord,
    RequeueManualReviewOutcome,
    RequeueManualReviewResult,
    UploadRecoveryBatchResult,
    UploadRecoveryConfig,
    UploadRecoveryPreviewResult,
    collect_upload_operation_queue_gauges,
    inspect_manual_review_operations,
    preview_upload_recovery_batch,
    requeue_manual_review_operation,
    run_upload_recovery_batch,
)
from app.services.knowledge_upload_metrics import metrics_registry
from app.services.storage import StorageBackend, create_storage_backend

logger = logging.getLogger("supportflow.cli.recover_knowledge_uploads")

EXIT_OK = 0
EXIT_DB_CONFIG_FAILURE = 1
EXIT_INVALID_ARGS = 2
EXIT_PARTIAL_FAILURE = 3
EXIT_INTERRUPTED = 130


class InvalidCLIArgumentsError(ValueError):
    """Raised when CLI arguments or operational mode flags are invalid."""


def _json_default(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value"):
        return value.value
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def build_arg_parser() -> argparse.ArgumentParser:
    """Build argument parser for upload recovery dry-run, execute, inspect, and requeue."""

    parser = argparse.ArgumentParser(
        prog="recover_knowledge_uploads",
        description=(
            "Inspect, preview (dry-run by default), or execute Knowledge Document "
            "upload recovery."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Preview eligible recovery work without mutating DB or deleting files (default).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        default=False,
        help="Explicitly authorize DB updates and storage object cleanup.",
    )
    parser.add_argument(
        "--inspect-manual-review",
        action="store_true",
        default=False,
        help="List operations currently in MANUAL_REVIEW without mutating state.",
    )
    parser.add_argument("--inspect-limit", type=int, default=50)
    parser.add_argument(
        "--requeue-operation-id",
        type=str,
        default=None,
        help="Safely requeue one unreferenced MANUAL_REVIEW operation UUID (requires --execute).",
    )
    parser.add_argument("--reason", type=str, default=None)
    parser.add_argument("--operator", type=str, default=None)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--lease-seconds", type=int, default=None)
    parser.add_argument("--heartbeat-interval-seconds", type=int, default=None)
    parser.add_argument("--prepared-grace-seconds", type=int, default=None)
    parser.add_argument("--stored-grace-seconds", type=int, default=None)
    parser.add_argument("--max-attempts", type=int, default=None)
    parser.add_argument("--base-backoff-seconds", type=int, default=None)
    parser.add_argument("--max-backoff-seconds", type=int, default=None)
    return parser


def resolve_recovery_config(
    args: argparse.Namespace,
    settings_obj: Settings,
) -> UploadRecoveryConfig:
    """Build UploadRecoveryConfig from settings while enforcing configured limits."""

    base = UploadRecoveryConfig.from_settings(settings_obj)
    requested_batch_size = (
        args.batch_size if args.batch_size is not None else base.batch_size
    )
    if requested_batch_size < 1:
        raise ValueError("batch_size must be at least 1.")
    if requested_batch_size > settings_obj.UPLOAD_RECOVERY_BATCH_SIZE:
        raise ValueError(
            f"Requested batch_size ({requested_batch_size}) exceeds configured "
            f"UPLOAD_RECOVERY_BATCH_SIZE limit ({settings_obj.UPLOAD_RECOVERY_BATCH_SIZE})."
        )

    resolved_max_attempts = (
        args.max_attempts if args.max_attempts is not None else base.max_attempts
    )
    if resolved_max_attempts > MAX_REQUEUE_ATTEMPTS_CEILING:
        raise ValueError(
            f"Requested max_attempts ({resolved_max_attempts}) exceeds maximum "
            f"bounded ceiling ({MAX_REQUEUE_ATTEMPTS_CEILING})."
        )

    heartbeat_override = getattr(args, "heartbeat_interval_seconds", None)
    return UploadRecoveryConfig(
        batch_size=requested_batch_size,
        lease_seconds=(
            args.lease_seconds if args.lease_seconds is not None else base.lease_seconds
        ),
        heartbeat_interval_seconds=(
            heartbeat_override
            if heartbeat_override is not None
            else base.heartbeat_interval_seconds
        ),
        prepared_grace_seconds=(
            args.prepared_grace_seconds
            if args.prepared_grace_seconds is not None
            else base.prepared_grace_seconds
        ),
        stored_grace_seconds=(
            args.stored_grace_seconds
            if args.stored_grace_seconds is not None
            else base.stored_grace_seconds
        ),
        max_attempts=resolved_max_attempts,
        base_backoff_seconds=(
            args.base_backoff_seconds
            if args.base_backoff_seconds is not None
            else base.base_backoff_seconds
        ),
        max_backoff_seconds=(
            args.max_backoff_seconds
            if args.max_backoff_seconds is not None
            else base.max_backoff_seconds
        ),
    )


async def validate_database_environment(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Verify database connectivity and recovery ledger table accessibility."""

    async with session_factory() as session:
        try:
            await session.scalar(select(KnowledgeDocumentUploadOperation.id).limit(1))
        finally:
            await session.rollback()


async def run_recovery_once(
    *,
    settings_obj: Settings = default_settings,
    session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
    config: UploadRecoveryConfig | None = None,
    storage: StorageBackend | None = None,
    dispose_engine: bool = False,
) -> UploadRecoveryBatchResult:
    """Execute one standalone upload recovery batch."""

    resolved_config = (
        config
        if config is not None
        else UploadRecoveryConfig.from_settings(settings_obj)
    )
    resolved_storage = (
        storage if storage is not None else create_storage_backend(settings_obj)
    )
    try:
        await validate_database_environment(session_factory)
        return await run_upload_recovery_batch(
            session_factory=session_factory,
            storage=resolved_storage,
            config=resolved_config,
        )
    finally:
        if dispose_engine:
            await engine.dispose()


async def _run_cli_mode(
    *,
    args: argparse.Namespace,
    settings_obj: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend | None,
    config: UploadRecoveryConfig,
    requeue_op_id: UUID | None,
    dispose_engine: bool,
) -> tuple[int, dict[str, Any]]:
    resolved_storage = (
        storage if storage is not None else create_storage_backend(settings_obj)
    )
    try:
        await validate_database_environment(session_factory)

        if args.inspect_manual_review:
            records = await inspect_manual_review_operations(
                session_factory=session_factory,
                limit=args.inspect_limit,
            )
            await collect_upload_operation_queue_gauges(session_factory)
            payload = _build_inspect_payload(records)
            return EXIT_OK, payload

        if requeue_op_id is not None:
            operator = (
                args.operator
                or os.environ.get("USERNAME")
                or os.environ.get("USER")
                or "cli"
            )
            requeue_result = await requeue_manual_review_operation(
                session_factory=session_factory,
                storage=resolved_storage,
                operation_id=requeue_op_id,
                reason=args.reason,
                operator=operator,
                max_attempts_override=args.max_attempts,
            )
            exit_code = _exit_code_for_requeue(requeue_result)
            payload = _build_requeue_payload(requeue_result, exit_code=exit_code)
            return exit_code, payload

        if args.execute:
            batch_result = await run_upload_recovery_batch(
                session_factory=session_factory,
                storage=resolved_storage,
                config=config,
            )
            exit_code = _exit_code_for_batch(batch_result)
            payload = _build_batch_payload(batch_result, exit_code=exit_code)
            return exit_code, payload

        preview_result = await preview_upload_recovery_batch(
            session_factory=session_factory,
            storage=resolved_storage,
            config=config,
        )
        await collect_upload_operation_queue_gauges(session_factory)
        payload = _build_preview_payload(preview_result)
        return EXIT_OK, payload
    finally:
        if dispose_engine:
            await engine.dispose()


def _exit_code_for_batch(result: UploadRecoveryBatchResult) -> int:
    if result.db_error_count > 0:
        return EXIT_DB_CONFIG_FAILURE
    if (
        result.retry_scheduled_count > 0
        or result.max_retries_exceeded_count > 0
        or result.skipped_lease_lost_count > 0
    ):
        return EXIT_PARTIAL_FAILURE
    return EXIT_OK


def _exit_code_for_requeue(result: RequeueManualReviewResult) -> int:
    if result.outcome == RequeueManualReviewOutcome.REQUEUED:
        return EXIT_OK
    if result.outcome == RequeueManualReviewOutcome.NOT_FOUND:
        return EXIT_DB_CONFIG_FAILURE
    return EXIT_PARTIAL_FAILURE


def _build_preview_payload(result: UploadRecoveryPreviewResult) -> dict[str, Any]:
    return {
        "mode": "dry_run",
        "exit_code": EXIT_OK,
        "eligible_count": result.eligible_count,
        "delete_planned_count": result.delete_planned_count,
        "missing_count": result.missing_count,
        "referenced_count": result.referenced_count,
        "retry_blocked_count": result.retry_blocked_count,
        "operations": [asdict(item) for item in result.items],
        "metrics": metrics_registry.snapshot(),
    }


def _build_batch_payload(
    result: UploadRecoveryBatchResult,
    *,
    exit_code: int,
) -> dict[str, Any]:
    return {
        "mode": "execute",
        "exit_code": exit_code,
        "claimed_count": result.claimed_count,
        "cleaned_deleted_count": result.cleaned_deleted_count,
        "cleaned_missing_count": result.cleaned_missing_count,
        "skipped_completed_count": result.skipped_completed_count,
        "skipped_already_cleaned_count": result.skipped_already_cleaned_count,
        "skipped_referenced_count": result.skipped_referenced_count,
        "skipped_missing_operation_count": result.skipped_missing_operation_count,
        "skipped_lease_lost_count": result.skipped_lease_lost_count,
        "retry_scheduled_count": result.retry_scheduled_count,
        "max_retries_exceeded_count": result.max_retries_exceeded_count,
        "db_error_count": result.db_error_count,
        "outcomes": [asdict(item) for item in result.outcomes],
        "metrics": metrics_registry.snapshot(),
    }


def _build_inspect_payload(
    records: tuple[ManualReviewOperationRecord, ...],
) -> dict[str, Any]:
    return {
        "mode": "inspect_manual_review",
        "exit_code": EXIT_OK,
        "manual_review_count": len(records),
        "operations": [asdict(item) for item in records],
        "metrics": metrics_registry.snapshot(),
    }


def _build_requeue_payload(
    result: RequeueManualReviewResult,
    *,
    exit_code: int,
) -> dict[str, Any]:
    data = asdict(result)
    data["mode"] = "requeue_manual_review"
    data["exit_code"] = exit_code
    data["metrics"] = metrics_registry.snapshot()
    return data


def _validate_mode_arguments(args: argparse.Namespace) -> UUID | None:
    if args.dry_run and args.execute:
        raise InvalidCLIArgumentsError("--dry-run and --execute cannot be combined.")
    if args.inspect_manual_review and args.execute:
        raise InvalidCLIArgumentsError(
            "--inspect-manual-review cannot be combined with --execute."
        )
    if args.inspect_manual_review and args.requeue_operation_id is not None:
        raise InvalidCLIArgumentsError(
            "--inspect-manual-review cannot be combined with --requeue-operation-id."
        )
    if args.inspect_limit < 1:
        raise InvalidCLIArgumentsError("--inspect-limit must be at least 1.")

    requeue_op_id: UUID | None = None
    if args.requeue_operation_id is not None:
        if args.dry_run or not args.execute:
            raise InvalidCLIArgumentsError(
                "--requeue-operation-id requires explicit --execute and cannot run in dry-run mode."
            )
        if not isinstance(args.reason, str) or not args.reason.strip():
            raise InvalidCLIArgumentsError(
                "--reason is required when using --requeue-operation-id."
            )
        try:
            requeue_op_id = UUID(args.requeue_operation_id)
        except ValueError as exc:
            raise InvalidCLIArgumentsError(
                "Invalid UUID passed to --requeue-operation-id."
            ) from exc
    return requeue_op_id


def main(
    argv: list[str] | None = None,
    *,
    settings_obj: Settings = default_settings,
    session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
    storage: StorageBackend | None = None,
    dispose_engine: bool = True,
) -> int:
    """CLI entrypoint returning structured JSON summary and explicit exit code."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    parser = build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_INVALID_ARGS

    try:
        requeue_op_id = _validate_mode_arguments(args)
        config = resolve_recovery_config(args, settings_obj)
    except InvalidCLIArgumentsError as exc:
        logger.error("Invalid upload recovery CLI arguments: %s", exc)
        return EXIT_INVALID_ARGS
    except ValueError as exc:
        logger.error("Invalid upload recovery configuration: %s", exc)
        return EXIT_INVALID_ARGS

    try:
        exit_code, payload = asyncio.run(
            _run_cli_mode(
                args=args,
                settings_obj=settings_obj,
                session_factory=session_factory,
                storage=storage,
                config=config,
                requeue_op_id=requeue_op_id,
                dispose_engine=dispose_engine,
            )
        )
    except InvalidCLIArgumentsError as exc:
        logger.error("Invalid upload recovery CLI arguments: %s", exc)
        return EXIT_INVALID_ARGS
    except ValueError as exc:
        logger.error("Invalid upload recovery configuration: %s", exc)
        return EXIT_INVALID_ARGS
    except KeyboardInterrupt:
        logger.error("Upload recovery interrupted.")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        logger.error("Upload recovery CLI failed: %s", type(exc).__name__)
        return EXIT_DB_CONFIG_FAILURE

    print(json.dumps(payload, default=_json_default))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
