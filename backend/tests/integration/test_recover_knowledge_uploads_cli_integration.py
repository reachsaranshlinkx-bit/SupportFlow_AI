"""PostgreSQL end-to-end integration tests for the recovery CLI entrypoint."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.cli.recover_knowledge_uploads import (
    EXIT_DB_CONFIG_FAILURE,
    EXIT_OK,
    EXIT_PARTIAL_FAILURE,
)
from app.cli.recover_knowledge_uploads import (
    main as cli_main,
)
from app.core.config import Settings
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.workspace import Workspace
from app.services.storage import LocalStorage, StorageBackend
from app.services.storage.exceptions import StorageOperationError

pytestmark = pytest.mark.integration


async def _seed_cli_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        ws = Workspace(
            name=f"CLI Integration WS {suffix}",
            slug=f"cli-int-ws-{suffix}",
        )
        session.add(ws)
        await session.flush()

        kb = KnowledgeBase(
            workspace_id=ws.id,
            name=f"CLI Integration KB {suffix}",
            slug=f"cli-int-kb-{suffix}",
        )
        session.add(kb)
        await session.commit()
        return ws.id, kb.id


async def _cleanup_cli_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
        await session.commit()


async def _put_file(storage: LocalStorage, *, key: str, body: bytes) -> str:
    async def _chunks():
        yield body

    stored = await storage.put(
        _chunks(),
        namespace="knowledge-documents",
        storage_key=key,
    )
    return stored.sha256


def _run_cli_in_isolated_loop(
    database_url: str,
    argv: list[str],
    *,
    settings_obj: Settings,
    storage: StorageBackend,
) -> int:
    """Run CLI main() with a fresh AsyncEngine bound to supportflow_test."""

    local_engine = create_async_engine(database_url, echo=False, pool_pre_ping=True)
    local_factory = async_sessionmaker(bind=local_engine, expire_on_commit=False)
    try:
        return cli_main(
            argv,
            settings_obj=settings_obj,
            session_factory=local_factory,
            storage=storage,
            dispose_engine=False,
        )
    finally:
        asyncio.run(local_engine.dispose())


@pytest.mark.asyncio
async def test_cli_postgres_dry_run_and_execute_lifecycle(
    test_engine: AsyncEngine,
    test_database_url: str,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI main() dry-run, execute orphan cleanup, reference preservation, and exit codes."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_cli_workspace(session_factory, suffix=suffix)
    storage = LocalStorage(root=tmp_path / "private-documents")
    settings_obj = Settings(_env_file=None, UPLOAD_RECOVERY_BATCH_SIZE=10)

    body = b"%PDF-1.4\nCLI PostgreSQL end-to-end test\n"
    orphan_id = uuid4()
    referenced_id = uuid4()
    orphan_key = f"knowledge-documents/{orphan_id.hex}"
    referenced_key = f"knowledge-documents/{referenced_id.hex}"

    await _put_file(storage, key=orphan_key, body=body)
    ref_sha = await _put_file(storage, key=referenced_key, body=body)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)

    try:
        async with session_factory() as session:
            doc = KnowledgeDocument(
                workspace_id=workspace_id,
                knowledge_base_id=kb_id,
                display_id=f"DOC-CLI-{suffix[:6]}",
                title="CLI Protected Document",
                slug=f"cli-protected-{suffix}",
                category="Support",
                status=KnowledgeDocumentStatus.DRAFT,
                tags=[],
            )
            session.add(doc)
            await session.flush()

            ver = KnowledgeDocumentVersion(
                workspace_id=workspace_id,
                document_id=doc.id,
                version_number=1,
                version_label="v1.0",
                source_type=KnowledgeSourceType.UPLOAD,
                storage_key=referenced_key,
                original_filename="protected.pdf",
                mime_type="application/pdf",
                size_bytes=len(body),
                source_file_sha256=ref_sha,
                processing_status=KnowledgeProcessingStatus.PENDING,
            )
            session.add(ver)
            await session.flush()

            session.add_all(
                [
                    KnowledgeDocumentUploadOperation(
                        id=orphan_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=orphan_key,
                        original_filename="orphan.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                    KnowledgeDocumentUploadOperation(
                        id=referenced_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=kb_id,
                        storage_key=referenced_key,
                        original_filename="protected.pdf",
                        mime_type="application/pdf",
                        size_bytes=len(body),
                        source_file_sha256=ref_sha,
                        status=KnowledgeDocumentUploadOperationStatus.STORED,
                        created_at=stale_at,
                        updated_at=stale_at,
                    ),
                ]
            )
            await session.commit()

        # 1-2. Dry-run returns EXIT_OK, does not mutate DB rows, and never calls storage.delete().
        dry_storage = AsyncMock(wraps=storage)
        dry_storage.exists = storage.exists
        dry_storage.delete = AsyncMock()

        dry_code = await asyncio.to_thread(
            _run_cli_in_isolated_loop,
            test_database_url,
            ["--dry-run"],
            settings_obj=settings_obj,
            storage=dry_storage,
        )
        assert dry_code == EXIT_OK
        dry_payload = json.loads(capsys.readouterr().out)
        assert dry_payload["mode"] == "dry_run"
        assert dry_payload["delete_planned_count"] == 1
        assert dry_payload["referenced_count"] == 1
        dry_storage.delete.assert_not_awaited()
        assert await storage.exists(orphan_key)
        assert await storage.exists(referenced_key)

        async with session_factory() as verify_session:
            orphan_row = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == orphan_id
                )
            )
            assert orphan_row is not None
            assert orphan_row.status == KnowledgeDocumentUploadOperationStatus.PREPARED
            assert orphan_row.attempt_count == 0

        # 3-4. Execute cleans the orphan operation and preserves referenced object in MANUAL_REVIEW.
        exec_code = await asyncio.to_thread(
            _run_cli_in_isolated_loop,
            test_database_url,
            ["--execute"],
            settings_obj=settings_obj,
            storage=storage,
        )
        assert exec_code == EXIT_OK
        exec_payload = json.loads(capsys.readouterr().out)
        assert exec_payload["mode"] == "execute"
        assert exec_payload["claimed_count"] == 2
        assert exec_payload["cleaned_deleted_count"] == 1
        assert exec_payload["skipped_referenced_count"] == 1

        assert not await storage.exists(orphan_key)
        assert await storage.exists(referenced_key)

        async with session_factory() as verify_session:
            orphan_after = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == orphan_id
                )
            )
            ref_after = await verify_session.scalar(
                select(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == referenced_id
                )
            )
            assert orphan_after is not None
            assert orphan_after.status == KnowledgeDocumentUploadOperationStatus.CLEANED
            assert ref_after is not None
            assert (
                ref_after.status == KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW
            )
    finally:
        await _cleanup_cli_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_cli_postgres_partial_failure_and_db_failure_exit_codes(
    test_engine: AsyncEngine,
    test_database_url: str,
    tmp_path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """5. Verify CLI returns EXIT_PARTIAL_FAILURE on retry and EXIT_DB_CONFIG_FAILURE on DB error."""

    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    suffix = uuid4().hex[:12]
    workspace_id, kb_id = await _seed_cli_workspace(session_factory, suffix=suffix)
    real_storage = LocalStorage(root=tmp_path / "private-documents")
    settings_obj = Settings(_env_file=None, UPLOAD_RECOVERY_BATCH_SIZE=10)

    op_id = uuid4()
    storage_key = f"knowledge-documents/{op_id.hex}"
    body = b"%PDF-1.4\nCLI partial failure exit code test\n"
    await _put_file(real_storage, key=storage_key, body=body)
    stale_at = datetime.now(UTC) - timedelta(minutes=20)

    try:
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadOperation(
                    id=op_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=kb_id,
                    storage_key=storage_key,
                    original_filename="retry.pdf",
                    mime_type="application/pdf",
                    size_bytes=len(body),
                    status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                    created_at=stale_at,
                    updated_at=stale_at,
                )
            )
            await session.commit()

        failing_storage = AsyncMock(wraps=real_storage)
        failing_storage.exists = real_storage.exists
        failing_storage.delete = AsyncMock(
            side_effect=StorageOperationError("Transient disk failure")
        )

        partial_code = await asyncio.to_thread(
            _run_cli_in_isolated_loop,
            test_database_url,
            ["--execute"],
            settings_obj=settings_obj,
            storage=failing_storage,
        )
        assert partial_code == EXIT_PARTIAL_FAILURE
        partial_payload = json.loads(capsys.readouterr().out)
        assert partial_payload["retry_scheduled_count"] == 1

        # Unreachable database URL returns EXIT_DB_CONFIG_FAILURE (1).
        db_fail_code = await asyncio.to_thread(
            _run_cli_in_isolated_loop,
            "postgresql+asyncpg://postgres:postgres@127.0.0.1:1/supportflow_test",
            ["--execute"],
            settings_obj=settings_obj,
            storage=real_storage,
        )
        assert db_fail_code == EXIT_DB_CONFIG_FAILURE
    finally:
        await _cleanup_cli_workspace(session_factory, workspace_id)
