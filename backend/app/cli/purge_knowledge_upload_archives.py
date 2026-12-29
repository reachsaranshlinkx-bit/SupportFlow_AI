"""Operator-controlled CLI for previewing and purging verified upload archives."""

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
from app.services.knowledge_document_upload_archive_purge import (
    UploadArchivePurgeConfig,
    UploadArchivePurgeOutcome,
    UploadArchivePurgePreview,
    UploadArchivePurgeResult,
    preview_upload_archive_purge_candidates,
    purge_verified_upload_archive_batch,
)
from app.services.storage.base import StorageBackend
from app.services.storage.factory import create_storage_backend

logger = logging.getLogger("supportflow.cli.purge_knowledge_upload_archives")

EXIT_OK = 0
EXIT_DB_CONFIG_FAILURE = 1
EXIT_INVALID_ARGS = 2
EXIT_EXECUTION_BLOCKED = 3
EXIT_PURGE_FAILED = 4
EXIT_INTERRUPTED = 130

_SUCCESS_OUTCOMES: frozenset[UploadArchivePurgeOutcome] = frozenset(
    {
        UploadArchivePurgeOutcome.PURGED,
        UploadArchivePurgeOutcome.ALREADY_PURGED,
    }
)


class InvalidPurgeCLIArgumentsError(ValueError):
    """Raised when purge CLI arguments or confirmation checks fail."""


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the argument parser for preview and confirmed purge execution."""
    parser = argparse.ArgumentParser(
        prog="purge_knowledge_upload_archives",
        description=(
            "Preview eligible verified upload archive batches. Actual source-operation "
            "purging requires explicit execution confirmation and configuration."
        ),
    )
    parser.add_argument(
        "--batch-id",
        type=str,
        default=None,
        help="Archive batch UUID. Required with --execute.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        default=False,
        help="Execute the transactional source-operation purge. Preview is the default.",
    )
    parser.add_argument(
        "--confirm-batch-id",
        type=str,
        default=None,
        help="Required with --execute and must exactly match --batch-id.",
    )
    parser.add_argument(
        "--actor-user-id",
        type=str,
        default=None,
        help="Required with --execute. Valid user UUID recorded in the purge audit event.",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=None,
        help=(
            "Preview-only retention threshold. Required when no configured purge "
            "retention is available. Cannot override configured retention."
        ),
    )
    return parser


def _parse_cli_uuid(raw_value: str, *, flag_name: str) -> UUID:
    try:
        return UUID(raw_value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise InvalidPurgeCLIArgumentsError(
            f"Invalid UUID passed to {flag_name}."
        ) from exc


def validate_args(
    args: argparse.Namespace,
) -> tuple[UUID | None, bool, UUID | None]:
    """Validate batch, confirmation and actor arguments."""
    execute = bool(args.execute)

    batch_id: UUID | None = None
    if args.batch_id is not None:
        batch_id = _parse_cli_uuid(args.batch_id, flag_name="--batch-id")

    actor_user_id: UUID | None = None
    if args.actor_user_id is not None:
        actor_user_id = _parse_cli_uuid(
            args.actor_user_id,
            flag_name="--actor-user-id",
        )

    if execute:
        if batch_id is None:
            raise InvalidPurgeCLIArgumentsError(
                "--batch-id is required when --execute is specified."
            )

        if args.confirm_batch_id is None:
            raise InvalidPurgeCLIArgumentsError(
                "--confirm-batch-id is required when --execute is specified."
            )

        confirm_batch_id = _parse_cli_uuid(
            args.confirm_batch_id,
            flag_name="--confirm-batch-id",
        )
        if confirm_batch_id != batch_id:
            raise InvalidPurgeCLIArgumentsError(
                "--confirm-batch-id must exactly match --batch-id."
            )

        if actor_user_id is None:
            raise InvalidPurgeCLIArgumentsError(
                "--actor-user-id is required when --execute is specified."
            )

        if args.retention_days is not None:
            raise InvalidPurgeCLIArgumentsError(
                "--retention-days cannot be used with --execute. "
                "Execution must use configured retention."
            )
    else:
        if batch_id is not None:
            raise InvalidPurgeCLIArgumentsError(
                "--batch-id may only be used together with --execute."
            )

        if args.confirm_batch_id is not None:
            raise InvalidPurgeCLIArgumentsError(
                "--confirm-batch-id may only be used together with --execute."
            )

        if actor_user_id is not None:
            raise InvalidPurgeCLIArgumentsError(
                "--actor-user-id may only be used together with --execute."
            )

        if args.retention_days is not None and args.retention_days <= 0:
            raise InvalidPurgeCLIArgumentsError(
                "--retention-days must be a positive integer."
            )

    return batch_id, execute, actor_user_id


def serialize_preview(
    preview: UploadArchivePurgePreview,
    *,
    execution_enabled: bool,
) -> dict[str, Any]:
    """Serialize preview candidates without exposing archive keys or snapshots."""
    return {
        "mode": "preview",
        "execution_enabled": execution_enabled,
        "retention_days": preview.retention_days,
        "cutoff_at": (
            preview.cutoff_at.isoformat() if preview.cutoff_at is not None else None
        ),
        "batch_size": preview.batch_size,
        "returned_count": preview.returned_count,
        "has_more": preview.has_more,
        "items": [
            {
                "batch_id": str(item.batch_id),
                "verified_at": item.verified_at.isoformat(),
                "age_days": item.age_days,
                "item_count": item.item_count,
                "completed_item_count": item.completed_item_count,
                "cleaned_item_count": item.cleaned_item_count,
            }
            for item in preview.items
        ],
    }


def serialize_purge_result(
    result: UploadArchivePurgeResult,
) -> dict[str, Any]:
    """Serialize one purge result using safe, operator-relevant fields."""
    return {
        "mode": "execute",
        "outcome": result.outcome.value,
        "batch_id": str(result.batch_id),
        "status": result.status,
        "total_item_count": result.total_item_count,
        "purged_count": result.purged_count,
        "error_code": result.error_code,
        "purged_at": (
            result.purged_at.isoformat() if result.purged_at is not None else None
        ),
    }


async def run_purge_command(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    batch_id: UUID | None,
    execute: bool,
    actor_user_id: UUID | None,
    config: UploadArchivePurgeConfig,
    storage: StorageBackend | None,
    dispose_engine: bool,
) -> UploadArchivePurgePreview | UploadArchivePurgeResult:
    """Run a read-only preview or one confirmed transactional purge."""
    try:
        if execute:
            if batch_id is None:
                raise ValueError("batch_id is required for purge execution.")
            if actor_user_id is None:
                raise ValueError("actor_user_id is required for purge execution.")
            if storage is None:
                raise ValueError("Storage backend is required for purge execution.")

            return await purge_verified_upload_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=batch_id,
                config=config,
                actor_user_id=actor_user_id,
            )

        # Preview only. This function does not delete source rows or archive files.
        # The preview config is enabled to allow candidate selection even when
        # the separate execution feature flag is disabled.
        return await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=config,
        )
    finally:
        if dispose_engine:
            await engine.dispose()


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, sort_keys=True))


def main(
    argv: list[str] | None = None,
    *,
    settings_obj: Settings = default_settings,
    session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
    storage: StorageBackend | None = None,
    dispose_engine: bool = True,
) -> int:
    """CLI entrypoint. Preview is the default; execution is explicitly gated."""
    configure_logging(debug=settings_obj.DEBUG)
    parser = build_arg_parser()

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_INVALID_ARGS

    try:
        batch_id, execute, actor_user_id = validate_args(args)
    except InvalidPurgeCLIArgumentsError as exc:
        _print_json(
            {
                "mode": "execute" if args.execute else "preview",
                "outcome": "invalid_arguments",
                "error_code": "InvalidPurgeCLIArguments",
                "message": str(exc),
            }
        )
        return EXIT_INVALID_ARGS

    configured_retention = settings_obj.UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS

    if execute:
        if not settings_obj.UPLOAD_ARCHIVE_PURGE_ENABLED:
            _print_json(
                {
                    "mode": "execute",
                    "outcome": "execution_blocked",
                    "batch_id": str(batch_id),
                    "error_code": "ArchivePurgeDisabled",
                }
            )
            return EXIT_EXECUTION_BLOCKED

        if configured_retention is None:
            _print_json(
                {
                    "mode": "execute",
                    "outcome": "execution_blocked",
                    "batch_id": str(batch_id),
                    "error_code": "ArchivePurgeRetentionNotConfigured",
                }
            )
            return EXIT_EXECUTION_BLOCKED

        retention_days = configured_retention
    else:
        if configured_retention is not None and args.retention_days is not None:
            _print_json(
                {
                    "mode": "preview",
                    "outcome": "invalid_arguments",
                    "error_code": "ConfiguredRetentionCannotBeOverridden",
                }
            )
            return EXIT_INVALID_ARGS

        retention_days = (
            configured_retention
            if configured_retention is not None
            else args.retention_days
        )

        if retention_days is None:
            _print_json(
                {
                    "mode": "preview",
                    "outcome": "invalid_arguments",
                    "error_code": "PreviewRetentionRequired",
                    "message": (
                        "Configure UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS "
                        "or pass --retention-days for preview."
                    ),
                }
            )
            return EXIT_INVALID_ARGS

    try:
        config = UploadArchivePurgeConfig(
            # Preview requires enabled=True only for candidate selection.
            # Execution is independently protected by the setting check above.
            enabled=True,
            retention_days=retention_days,
            batch_size=settings_obj.UPLOAD_ARCHIVE_PURGE_BATCH_SIZE,
            max_archive_bytes=settings_obj.UPLOAD_ARCHIVE_MAX_BYTES,
        )

        resolved_storage = None
        if execute:
            resolved_storage = (
                storage if storage is not None else create_storage_backend(settings_obj)
            )

        result = asyncio.run(
            run_purge_command(
                session_factory=session_factory,
                batch_id=batch_id,
                execute=execute,
                actor_user_id=actor_user_id,
                config=config,
                storage=resolved_storage,
                dispose_engine=dispose_engine,
            )
        )
    except KeyboardInterrupt:
        logger.error("Knowledge upload archive purge CLI interrupted.")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Knowledge upload archive purge CLI failed: %s",
            type(exc).__name__,
        )
        _print_json(
            {
                "mode": "execute" if execute else "preview",
                "outcome": "failed",
                "error_code": "ArchivePurgeCLIError",
            }
        )
        return EXIT_DB_CONFIG_FAILURE

    if isinstance(result, UploadArchivePurgePreview):
        _print_json(
            serialize_preview(
                result,
                execution_enabled=settings_obj.UPLOAD_ARCHIVE_PURGE_ENABLED,
            )
        )
        return EXIT_OK

    _print_json(serialize_purge_result(result))
    if result.outcome in _SUCCESS_OUTCOMES:
        return EXIT_OK
    return EXIT_PURGE_FAILED


__all__ = [
    "EXIT_DB_CONFIG_FAILURE",
    "EXIT_EXECUTION_BLOCKED",
    "EXIT_INTERRUPTED",
    "EXIT_INVALID_ARGS",
    "EXIT_OK",
    "EXIT_PURGE_FAILED",
    "InvalidPurgeCLIArgumentsError",
    "build_arg_parser",
    "main",
    "run_purge_command",
    "serialize_preview",
    "serialize_purge_result",
    "validate_args",
]


if __name__ == "__main__":
    sys.exit(main())
