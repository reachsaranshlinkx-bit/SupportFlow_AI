"""PostgreSQL integration tests for the archive restoration CLI."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.cli import restore_knowledge_upload_archives as cli
from app.core.config import Settings
from app.models.knowledge_upload import KnowledgeDocumentUploadOperation
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
)
from app.services.knowledge_document_upload_archive_restoration_service import (
    UploadArchiveRestorationConfig,
    UploadArchiveRestorationOutcome,
)
from app.services.storage.local import LocalStorage
from tests.integration.test_knowledge_document_upload_archive_restoration_integration import (
    _cleanup_seeded_records,
    _seed_purged_archive_batch_in_pg,
)

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 7, 12, 30, 0, tzinfo=UTC)


def _cli_settings(tmp_path: Path, *, restoration_enabled: bool) -> Settings:
    return cast(
        Settings,
        SimpleNamespace(
            DEBUG=False,
            UPLOAD_ARCHIVE_RESTORATION_ENABLED=restoration_enabled,
            UPLOAD_ARCHIVE_MAX_BYTES=50 * 1024 * 1024,
            DOCUMENT_STORAGE_BACKEND="local",
            DOCUMENT_STORAGE_ROOT=tmp_path,
        ),
    )


async def _run_cli_in_thread(
    argv: list[str],
    *,
    settings_obj: Settings,
    database_url: str,
    storage: LocalStorage,
) -> int:
    def _invoke() -> int:
        thread_engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            thread_factory = async_sessionmaker(
                bind=thread_engine, expire_on_commit=False
            )
            return cli.main(
                argv,
                settings_obj=settings_obj,
                session_factory=thread_factory,
                storage=storage,
                dispose_engine=False,
            )
        finally:
            asyncio.run(thread_engine.dispose())

    return await asyncio.to_thread(_invoke)


@pytest.mark.asyncio
async def test_cli_dry_run_execute_idempotency_and_flag_guard_in_pg(
    test_engine: AsyncEngine,
    test_database_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_purged_archive_batch_in_pg(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
    )

    try:
        batch_id = seeded["batch_id"]

        # 1. Default dry-run invocation succeeds even when execution flag is false,
        # and creates zero upload operations or restore_completed events.
        dry_code = await _run_cli_in_thread(
            ["--batch-id", str(batch_id)],
            settings_obj=_cli_settings(tmp_path, restoration_enabled=False),
            database_url=test_database_url,
            storage=storage,
        )
        assert dry_code == cli.EXIT_OK
        dry_out = capsys.readouterr().out
        dry_payload = json.loads(dry_out)
        assert dry_payload["mode"] == "dry_run"
        assert dry_payload["outcome"] == "dry_run_ready"
        assert dry_payload["restored_count"] == 2
        assert dry_payload["actor_references_cleared_count"] == 1
        assert "knowledge-upload-archives" not in dry_out

        async with session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadOperation)
                    .where(
                        KnowledgeDocumentUploadOperation.workspace_id
                        == seeded["workspace_id"]
                    )
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveEvent)
                    .where(
                        KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id,
                        KnowledgeDocumentUploadArchiveEvent.event_type
                        == KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value,
                    )
                )
            ) == 0

        # 2. Execution is blocked when UPLOAD_ARCHIVE_RESTORATION_ENABLED is false.
        blocked_code = await _run_cli_in_thread(
            [
                "--batch-id",
                str(batch_id),
                "--execute",
                "--confirm-batch-id",
                str(batch_id),
            ],
            settings_obj=_cli_settings(tmp_path, restoration_enabled=False),
            database_url=test_database_url,
            storage=storage,
        )
        assert blocked_code == cli.EXIT_EXECUTION_BLOCKED
        blocked_payload = json.loads(capsys.readouterr().out)
        assert blocked_payload["error_code"] == "ArchiveRestorationDisabled"

        # 3. Confirmed execution with flag enabled restores rows and writes 1 event.
        exec_code = await _run_cli_in_thread(
            [
                "--batch-id",
                str(batch_id),
                "--execute",
                "--confirm-batch-id",
                str(batch_id),
                "--actor-user-id",
                str(seeded["user_id"]),
            ],
            settings_obj=_cli_settings(tmp_path, restoration_enabled=True),
            database_url=test_database_url,
            storage=storage,
        )
        assert exec_code == cli.EXIT_OK
        exec_out = capsys.readouterr().out
        exec_payload = json.loads(exec_out)
        assert exec_payload["mode"] == "execute"
        assert exec_payload["outcome"] == "restored"
        assert exec_payload["restored_count"] == 2
        assert "knowledge-upload-archives" not in exec_out

        async with session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadOperation)
                    .where(
                        KnowledgeDocumentUploadOperation.workspace_id
                        == seeded["workspace_id"]
                    )
                )
            ) == 2
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveEvent)
                    .where(
                        KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id,
                        KnowledgeDocumentUploadArchiveEvent.event_type
                        == KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value,
                    )
                )
            ) == 1

        # 4. Repeated execution remains idempotent.
        repeat_code = await _run_cli_in_thread(
            [
                "--batch-id",
                str(batch_id),
                "--execute",
                "--confirm-batch-id",
                str(batch_id),
            ],
            settings_obj=_cli_settings(tmp_path, restoration_enabled=True),
            database_url=test_database_url,
            storage=storage,
        )
        assert repeat_code == cli.EXIT_OK
        repeat_payload = json.loads(capsys.readouterr().out)
        assert repeat_payload["outcome"] == "already_restored"
        assert repeat_payload["restored_count"] == 0
        assert repeat_payload["already_restored_count"] == 2
    finally:
        await _cleanup_seeded_records(
            session_factory,
            batch_id=seeded["batch_id"],
            workspace_id=seeded["workspace_id"],
            user_id=seeded["user_id"],
        )


@pytest.mark.asyncio
async def test_cli_concurrent_execution_and_error_cases_in_pg(
    test_engine: AsyncEngine,
    test_database_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_purged_archive_batch_in_pg(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
    )
    non_purged_batch_id = uuid4()

    try:
        batch_id = seeded["batch_id"]
        cfg = UploadArchiveRestorationConfig()

        # Concurrent execution through CLI command runner stays safe with 1 audit event.
        results = await asyncio.gather(
            cli.run_restore_command(
                session_factory=session_factory,
                storage=storage,
                batch_id=batch_id,
                execute=True,
                actor_user_id=seeded["user_id"],
                config=cfg,
                dispose_engine=False,
            ),
            cli.run_restore_command(
                session_factory=session_factory,
                storage=storage,
                batch_id=batch_id,
                execute=True,
                actor_user_id=seeded["user_id"],
                config=cfg,
                dispose_engine=False,
            ),
        )
        assert sorted(r.outcome.value for r in results) == [
            UploadArchiveRestorationOutcome.ALREADY_RESTORED.value,
            UploadArchiveRestorationOutcome.RESTORED.value,
        ]

        # Non-purged batch rejected safely via CLI.
        async with session_factory() as session, session.begin():
            session.add(
                KnowledgeDocumentUploadArchiveBatch(
                    id=non_purged_batch_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
                    archive_key=f"knowledge-upload-archives/{non_purged_batch_id.hex}",
                    format_version=1,
                    item_count=1,
                    completed_item_count=1,
                    cleaned_item_count=0,
                    archive_size_bytes=1024,
                    records_sha256="a" * 64,
                    manifest_sha256="b" * 64,
                    archive_sha256="c" * 64,
                    verified_at=FIXED_NOW - timedelta(minutes=5),
                )
            )

        non_purged_code = await _run_cli_in_thread(
            ["--batch-id", str(non_purged_batch_id)],
            settings_obj=_cli_settings(tmp_path, restoration_enabled=False),
            database_url=test_database_url,
            storage=storage,
        )
        assert non_purged_code == cli.EXIT_RESTORATION_FAILED
        assert (
            json.loads(capsys.readouterr().out)["error_code"] == "ArchiveBatchNotPurged"
        )
    finally:
        await _cleanup_seeded_records(
            session_factory,
            batch_id=seeded["batch_id"],
            workspace_id=seeded["workspace_id"],
            user_id=seeded["user_id"],
        )
        async with session_factory() as session, session.begin():
            row = await session.get(
                KnowledgeDocumentUploadArchiveBatch, non_purged_batch_id
            )
            if row is not None:
                await session.delete(row)
