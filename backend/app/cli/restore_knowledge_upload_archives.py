"""Operator-controlled CLI for restoring purged upload-operation archive batches."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

# Ensure backend root is on sys.path when invoked directly as a script.
_BACKEND_ROOT = str(Path(__file__).resolve().parents[2])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.config import settings as default_settings
from app.core.logging_config import configure_logging
from app.db.session import async_session_factory, engine
from app.services.knowledge_document_upload_archive_restoration_service import (
    UploadArchiveRestorationConfig,
    UploadArchiveRestorationOutcome,
    UploadArchiveRestorationResult,
    preview_purged_archive_batch_restoration,
    restore_purged_archive_batch,
)
from app.services.storage.base import StorageBackend
from app.services.storage.factory import create_storage_backend

logger = logging.getLogger("supportflow.cli.restore_knowledge_upload_archives")

EXIT_OK = 0
EXIT_DB_CONFIG_FAILURE = 1
EXIT_INVALID_ARGS = 2
EXIT_EXECUTION_BLOCKED = 3
EXIT_RESTORATION_FAILED = 4
EXIT_INTERRUPTED = 130

_SUCCESS_OUTCOMES: frozenset[UploadArchiveRestorationOutcome] = frozenset(
    {
        UploadArchiveRestorationOutcome.DRY_RUN_READY,
        UploadArchiveRestorationOutcome.RESTORED,
        UploadArchiveRestorationOutcome.ALREADY_RESTORED,
    }
)


class InvalidRestoreCLIArgumentsError(ValueError):
    """Raised when restoration CLI arguments or confirmation checks fail."""


def build_arg_parser() -> argparse.ArgumentParser:
    """Build argument parser for operator-controlled archive restoration."""
    parser = argparse.ArgumentParser(
        prog="restore_knowledge_upload_archives",
        description=(
            "Operator-controlled CLI to dry-run or restore missing upload-operation "
            "database records from one verified purged archive batch."
        ),
    )
    parser.add_argument(
        "--batch-id",
        type=str,
        required=True,
        help="Archive batch UUID to preview or restore (must be in purged status).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        default=False,
        help=(
            "Execute database restoration. Without --execute, runs in strictly "
            "read-only dry-run mode."
        ),
    )
    parser.add_argument(
        "--confirm-batch-id",
        type=str,
        default=None,
        help=(
            "Required with --execute: must exactly match --batch-id to confirm "
            "execution."
        ),
    )
    parser.add_argument(
        "--actor-user-id",
        type=str,
        default=None,
        help="Optional operator user UUID recorded on the restore_completed audit event.",
    )
    return parser


def _parse_cli_uuid(raw_value: str, *, flag_name: str) -> UUID:
    try:
        return UUID(raw_value)
    except ValueError as exc:
        raise InvalidRestoreCLIArgumentsError(
            f"Invalid UUID passed to {flag_name}."
        ) from exc


def validate_args(
    args: argparse.Namespace,
) -> tuple[UUID, bool, UUID | None]:
    """Validate --batch-id, --execute/--confirm-batch-id, and --actor-user-id."""
    batch_id = _parse_cli_uuid(args.batch_id, flag_name="--batch-id")
    execute = bool(args.execute)

    if execute:
        if args.confirm_batch_id is None:
            raise InvalidRestoreCLIArgumentsError(
                "--confirm-batch-id is required when --execute is specified."
            )
        confirm_batch_id = _parse_cli_uuid(
            args.confirm_batch_id, flag_name="--confirm-batch-id"
        )
        if confirm_batch_id != batch_id:
            raise InvalidRestoreCLIArgumentsError(
                "--confirm-batch-id must exactly match --batch-id."
            )
    elif args.confirm_batch_id is not None:
        raise InvalidRestoreCLIArgumentsError(
            "--confirm-batch-id may only be used together with --execute."
        )

    actor_user_id: UUID | None = None
    if args.actor_user_id is not None:
        actor_user_id = _parse_cli_uuid(args.actor_user_id, flag_name="--actor-user-id")

    return batch_id, execute, actor_user_id


def serialize_restoration_result(
    result: UploadArchiveRestorationResult,
    *,
    execute: bool,
) -> dict[str, Any]:
    """Serialize restoration or dry-run outcome without exposing sensitive data."""
    return {
        "mode": "execute" if execute else "dry_run",
        "outcome": result.outcome.value,
        "batch_id": str(result.batch_id),
        "status": result.status,
        "total_item_count": result.total_item_count,
        "restored_count": result.restored_count,
        "already_restored_count": result.already_restored_count,
        "actor_references_cleared_count": result.actor_references_cleared_count,
        "error_code": result.error_code,
        "restored_at": (
            result.restored_at.isoformat() if result.restored_at is not None else None
        ),
    }


async def run_restore_command(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    batch_id: UUID,
    execute: bool,
    actor_user_id: UUID | None,
    config: UploadArchiveRestorationConfig,
    dispose_engine: bool,
) -> UploadArchiveRestorationResult:
    """Execute read-only dry-run or transactional restoration."""
    try:
        if execute:
            return await restore_purged_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=batch_id,
                config=config,
                actor_user_id=actor_user_id,
            )
        return await preview_purged_archive_batch_restoration(
            session_factory=session_factory,
            storage=storage,
            batch_id=batch_id,
            config=config,
            actor_user_id=actor_user_id,
        )
    finally:
        if dispose_engine:
            await engine.dispose()


def main(
    argv: list[str] | None = None,
    *,
    settings_obj: Settings = default_settings,
    session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
    storage: StorageBackend | None = None,
    dispose_engine: bool = True,
) -> int:
    """CLI entrypoint for dry-run and operator-confirmed archive restoration."""
    configure_logging(debug=settings_obj.DEBUG)
    parser = build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_INVALID_ARGS

    try:
        batch_id, execute, actor_user_id = validate_args(args)
    except InvalidRestoreCLIArgumentsError as exc:
        logger.error("Invalid archive restoration CLI arguments: %s", exc)
        return EXIT_INVALID_ARGS

    if execute and not settings_obj.UPLOAD_ARCHIVE_RESTORATION_ENABLED:
        blocked_payload = {
            "mode": "execute",
            "outcome": "execution_blocked",
            "batch_id": str(batch_id),
            "status": None,
            "total_item_count": 0,
            "restored_count": 0,
            "already_restored_count": 0,
            "actor_references_cleared_count": 0,
            "error_code": "ArchiveRestorationDisabled",
            "restored_at": None,
        }
        logger.error(
            "Archive restoration execution blocked: UPLOAD_ARCHIVE_RESTORATION_ENABLED is false."
        )
        print(json.dumps(blocked_payload))
        return EXIT_EXECUTION_BLOCKED

    try:
        resolved_storage = (
            storage if storage is not None else create_storage_backend(settings_obj)
        )
        config = UploadArchiveRestorationConfig.from_settings(settings_obj)
        result = asyncio.run(
            run_restore_command(
                session_factory=session_factory,
                storage=resolved_storage,
                batch_id=batch_id,
                execute=execute,
                actor_user_id=actor_user_id,
                config=config,
                dispose_engine=dispose_engine,
            )
        )
    except KeyboardInterrupt:
        logger.error("Archive restoration CLI interrupted.")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        logger.error("Archive restoration CLI failed: %s", type(exc).__name__)
        return EXIT_DB_CONFIG_FAILURE

    payload = serialize_restoration_result(result, execute=execute)
    print(json.dumps(payload))

    if result.outcome in _SUCCESS_OUTCOMES:
        return EXIT_OK
    return EXIT_RESTORATION_FAILED


__all__ = [
    "EXIT_DB_CONFIG_FAILURE",
    "EXIT_EXECUTION_BLOCKED",
    "EXIT_INTERRUPTED",
    "EXIT_INVALID_ARGS",
    "EXIT_OK",
    "EXIT_RESTORATION_FAILED",
    "InvalidRestoreCLIArgumentsError",
    "build_arg_parser",
    "main",
    "run_restore_command",
    "serialize_restoration_result",
    "validate_args",
]

if __name__ == "__main__":
    sys.exit(main())
