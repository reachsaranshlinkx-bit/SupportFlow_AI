"""PostgreSQL integration tests for the knowledge archive purge CLI."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.cli import purge_knowledge_upload_archives as cli
from app.core.config import Settings
from app.models.knowledge_upload import KnowledgeDocumentUploadOperation
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
)
from app.models.user import User
from app.services.knowledge_document_upload_archive_batch import (
    build_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_purge import (
    UploadArchivePurgeOutcome,
)
from app.services.storage.local import LocalStorage
from tests.integration.test_knowledge_document_upload_archive_purge_integration import (
    FIXED_NOW,
    _cleanup_workspace,
    _seed_verified_mixed_batch_with_storage,
)

pytestmark = pytest.mark.integration

RETENTION_DAYS = 30


def _make_settings(
    *,
    enabled: bool,
    retention_days: int | None = RETENTION_DAYS,
) -> Settings:
    return Settings(
        _env_file=None,
        DEBUG=False,
        UPLOAD_ARCHIVE_PURGE_ENABLED=enabled,
        UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS=retention_days,
        UPLOAD_ARCHIVE_PURGE_BATCH_SIZE=100,
        UPLOAD_ARCHIVE_MAX_BYTES=50 * 1024 * 1024,
    )


async def _run_cli(
    *,
    test_engine: AsyncEngine,
    argv: list[str],
    settings_obj: Settings,
    storage: LocalStorage | None = None,
) -> int:
    """Run the synchronous CLI on its own event loop and NullPool engine."""

    cli_engine = create_async_engine(
        test_engine.url,
        poolclass=NullPool,
        echo=False,
    )
    cli_session_factory = async_sessionmaker(
        bind=cli_engine,
        expire_on_commit=False,
    )

    def invoke() -> int:
        try:
            return cli.main(
                argv,
                settings_obj=settings_obj,
                session_factory=cli_session_factory,
                storage=storage,
                dispose_engine=False,
            )
        finally:
            # Dispose on the same worker thread used by the CLI.
            asyncio.run(cli_engine.dispose())

    return await asyncio.to_thread(invoke)


TEST_ACTOR_EMAIL = "purge-cli-integration-operator@example.com"


async def _create_actor(
    session_factory: async_sessionmaker[AsyncSession],
) -> UUID:
    async with session_factory() as session, session.begin():
        actor = await session.scalar(select(User).where(User.email == TEST_ACTOR_EMAIL))

        if actor is None:
            actor = User(
                id=uuid4(),
                email=TEST_ACTOR_EMAIL,
                full_name="Purge CLI Test Operator",
            )
            session.add(actor)
            await session.flush()

        actor_id = actor.id

    return actor_id


async def _count_source_operations(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id,
) -> int:
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(KnowledgeDocumentUploadOperation)
            .where(KnowledgeDocumentUploadOperation.workspace_id == workspace_id)
        )
    return int(count or 0)


@pytest.mark.asyncio
async def test_cli_preview_is_read_only_when_execution_is_disabled(
    test_engine: AsyncEngine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    storage = LocalStorage(tmp_path)

    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        exit_code = await _run_cli(
            test_engine=test_engine,
            argv=["--retention-days", str(RETENTION_DAYS)],
            settings_obj=_make_settings(enabled=False, retention_days=None),
            storage=storage,
        )

        payload = json.loads(capsys.readouterr().out)

        assert exit_code == cli.EXIT_OK
        assert payload["mode"] == "preview"
        assert payload["execution_enabled"] is False
        assert payload["returned_count"] >= 1

        candidate_ids = {item["batch_id"] for item in payload["items"]}
        assert str(seeded["batch_id"]) in candidate_ids

        assert (
            await _count_source_operations(
                session_factory,
                seeded["workspace_id"],
            )
            == 2
        )

        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                seeded["batch_id"],
            )
            purge_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == seeded["batch_id"],
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value,
                        )
                    )
                ).all()
            )

        assert batch is not None
        assert batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
        assert batch.purged_at is None
        assert purge_events == []

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_cli_execution_is_blocked_when_feature_flag_is_disabled(
    test_engine: AsyncEngine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    storage = LocalStorage(tmp_path)

    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        exit_code = await _run_cli(
            test_engine=test_engine,
            argv=[
                "--execute",
                "--batch-id",
                str(seeded["batch_id"]),
                "--confirm-batch-id",
                str(seeded["batch_id"]),
                "--actor-user-id",
                str(uuid4()),
            ],
            settings_obj=_make_settings(enabled=False),
            storage=storage,
        )

        payload = json.loads(capsys.readouterr().out)

        assert exit_code == cli.EXIT_EXECUTION_BLOCKED
        assert payload["error_code"] == "ArchivePurgeDisabled"

        assert (
            await _count_source_operations(
                session_factory,
                seeded["workspace_id"],
            )
            == 2
        )

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_cli_success_records_actor_and_purges_source_operations(
    test_engine: AsyncEngine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    storage = LocalStorage(tmp_path)

    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    actor_id = await _create_actor(session_factory)

    try:
        exit_code = await _run_cli(
            test_engine=test_engine,
            argv=[
                "--execute",
                "--batch-id",
                str(seeded["batch_id"]),
                "--confirm-batch-id",
                str(seeded["batch_id"]),
                "--actor-user-id",
                str(actor_id),
            ],
            settings_obj=_make_settings(enabled=True),
            storage=storage,
        )

        payload = json.loads(capsys.readouterr().out)

        assert exit_code == cli.EXIT_OK
        assert payload["outcome"] == UploadArchivePurgeOutcome.PURGED.value
        assert payload["purged_count"] == 2

        assert (
            await _count_source_operations(
                session_factory,
                seeded["workspace_id"],
            )
            == 0
        )

        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                seeded["batch_id"],
            )
            purge_event = await session.scalar(
                select(KnowledgeDocumentUploadArchiveEvent).where(
                    KnowledgeDocumentUploadArchiveEvent.batch_id == seeded["batch_id"],
                    KnowledgeDocumentUploadArchiveEvent.event_type
                    == KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value,
                )
            )

        assert batch is not None
        assert batch.status == KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
        assert purge_event is not None
        assert purge_event.actor_user_id == actor_id

        archive_key = build_archive_storage_key(seeded["batch_id"])
        assert await storage.exists(archive_key) is True

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_cli_rejects_unknown_actor_without_deleting_source_operations(
    test_engine: AsyncEngine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    storage = LocalStorage(tmp_path)

    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        exit_code = await _run_cli(
            test_engine=test_engine,
            argv=[
                "--execute",
                "--batch-id",
                str(seeded["batch_id"]),
                "--confirm-batch-id",
                str(seeded["batch_id"]),
                "--actor-user-id",
                str(uuid4()),
            ],
            settings_obj=_make_settings(enabled=True),
            storage=storage,
        )

        payload = json.loads(capsys.readouterr().out)

        assert exit_code == cli.EXIT_PURGE_FAILED
        assert payload["outcome"] == UploadArchivePurgeOutcome.CONFLICT.value
        assert payload["error_code"] == "InvalidActorUserId"

        assert (
            await _count_source_operations(
                session_factory,
                seeded["workspace_id"],
            )
            == 2
        )

        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                seeded["batch_id"],
            )

        assert batch is not None
        assert batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
        assert batch.purged_at is None

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_cli_audit_failure_rolls_back_source_operation_deletion(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    storage = LocalStorage(tmp_path)

    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    actor_id = await _create_actor(session_factory)

    original_add = AsyncSession.add

    def failing_add(self, instance, _warn=True):
        if (
            isinstance(instance, KnowledgeDocumentUploadArchiveEvent)
            and instance.event_type
            == KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value
        ):
            raise RuntimeError("Simulated purge audit insertion failure")

        return original_add(self, instance, _warn=_warn)

    try:
        monkeypatch.setattr(AsyncSession, "add", failing_add)

        exit_code = await _run_cli(
            test_engine=test_engine,
            argv=[
                "--execute",
                "--batch-id",
                str(seeded["batch_id"]),
                "--confirm-batch-id",
                str(seeded["batch_id"]),
                "--actor-user-id",
                str(actor_id),
            ],
            settings_obj=_make_settings(enabled=True),
            storage=storage,
        )

        payload = json.loads(capsys.readouterr().out)

        assert exit_code == cli.EXIT_DB_CONFIG_FAILURE
        assert payload["error_code"] == "ArchivePurgeCLIError"

        assert (
            await _count_source_operations(
                session_factory,
                seeded["workspace_id"],
            )
            == 2
        )

        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                seeded["batch_id"],
            )

        assert batch is not None
        assert batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
        assert batch.purged_at is None

    finally:
        monkeypatch.setattr(AsyncSession, "add", original_add)
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_cli_repeat_execution_returns_success_without_duplicate_audit_event(
    test_engine: AsyncEngine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    storage = LocalStorage(tmp_path)

    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    actor_id = await _create_actor(session_factory)

    argv = [
        "--execute",
        "--batch-id",
        str(seeded["batch_id"]),
        "--confirm-batch-id",
        str(seeded["batch_id"]),
        "--actor-user-id",
        str(actor_id),
    ]

    try:
        # First execution: the batch should be purged.
        first_exit_code = await _run_cli(
            test_engine=test_engine,
            argv=argv,
            settings_obj=_make_settings(enabled=True),
            storage=storage,
        )
        first_payload = json.loads(capsys.readouterr().out)

        assert first_exit_code == cli.EXIT_OK
        assert first_payload["outcome"] == UploadArchivePurgeOutcome.PURGED.value

        # Second execution: the batch is already purged.
        second_exit_code = await _run_cli(
            test_engine=test_engine,
            argv=argv,
            settings_obj=_make_settings(enabled=True),
            storage=storage,
        )
        second_payload = json.loads(capsys.readouterr().out)

        assert second_exit_code == cli.EXIT_OK
        assert (
            second_payload["outcome"] == UploadArchivePurgeOutcome.ALREADY_PURGED.value
        )

        # Verify no further source deletion or duplicate audit event.
        assert (
            await _count_source_operations(
                session_factory,
                seeded["workspace_id"],
            )
            == 0
        )

        async with session_factory() as session:
            purge_event_count = await session.scalar(
                select(func.count())
                .select_from(KnowledgeDocumentUploadArchiveEvent)
                .where(
                    KnowledgeDocumentUploadArchiveEvent.batch_id == seeded["batch_id"],
                    KnowledgeDocumentUploadArchiveEvent.event_type
                    == KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value,
                )
            )

        assert purge_event_count == 1

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )
