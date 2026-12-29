"""End-to-end PostgreSQL integration test for the archive worker."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.knowledge import KnowledgeBase
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.models.workspace import Workspace
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    create_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_verifier import (
    UploadArchiveVerificationOutcome,
    UploadArchiveVerifierConfig,
)
from app.services.knowledge_document_upload_archive_writer import (
    UploadArchiveWriteOutcome,
    UploadArchiveWriterConfig,
)
from app.services.storage.local import LocalStorage
from app.workers.knowledge_upload_archive_worker import (
    run_upload_archive_worker_once,
)

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_worker_writes_and_verifies_targeted_prepared_batch(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """The worker should write and verify one prepared batch."""

    # Use the integration test database and an outer transaction.
    # All worker-created sessions use savepoints on this connection.
    connection = await test_engine.connect()
    outer_transaction = await connection.begin()

    session_factory = async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        suffix = uuid4().hex[:12]
        resolved_at = FIXED_NOW - timedelta(days=90)

        # 1. Create isolated source records.
        async with session_factory() as session:
            workspace = Workspace(
                name=f"Archive Worker WS {suffix}",
                slug=f"archive-worker-ws-{suffix}",
            )
            session.add(workspace)
            await session.flush()

            knowledge_base = KnowledgeBase(
                workspace_id=workspace.id,
                name=f"Archive Worker KB {suffix}",
                slug=f"archive-worker-kb-{suffix}",
            )
            session.add(knowledge_base)
            await session.flush()

            operation = KnowledgeDocumentUploadOperation(
                id=uuid4(),
                workspace_id=workspace.id,
                knowledge_base_id=knowledge_base.id,
                document_id=None,
                version_id=None,
                storage_key=f"knowledge-documents/worker-{suffix}",
                original_filename="worker-integration-test.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                source_file_sha256=None,
                status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
                attempt_count=1,
                completed_at=None,
                cleaned_at=resolved_at,
                created_at=resolved_at,
                updated_at=resolved_at,
            )

            session.add(operation)
            await session.commit()

            workspace_id = workspace.id
            operation_id = operation.id
            original_storage_key = operation.storage_key

        # 2. Prepare one eligible archive batch.
        batch_creation = await create_upload_archive_batch(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
                batch_size=10,
            ),
            reason=f"worker-integration-{suffix}",
            now=lambda: FIXED_NOW,
        )

        assert batch_creation is not None

        batch_id = batch_creation.batch_id
        storage = LocalStorage(tmp_path)

        # 3. Execute the actual worker with selection disabled.
        result = await run_upload_archive_worker_once(
            session_factory=session_factory,
            storage=storage,
            selection_config=UploadArchiveSelectionConfig(
                enabled=False,
            ),
            writer_config=UploadArchiveWriterConfig(
                heartbeat_interval_seconds=None,
            ),
            verifier_config=UploadArchiveVerifierConfig(
                heartbeat_interval_seconds=None,
            ),
            now=lambda: FIXED_NOW,
            writer_batch_id=batch_id,
        )

        # 4. Verify that the worker did not create another batch.
        assert result.created_batch is None

        # 5. Verify successful archive writing.
        assert result.pipeline_result.writer_result.outcome == (
            UploadArchiveWriteOutcome.WRITTEN
        )
        assert result.pipeline_result.writer_result.batch_id == batch_id

        # 6. Verify successful archive verification.
        assert result.pipeline_result.verifier_result.outcome == (
            UploadArchiveVerificationOutcome.VERIFIED
        )
        assert result.pipeline_result.verification_batch_id == batch_id

        # 7. Verify the final persisted batch state.
        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                batch_id,
            )

            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
            )
            assert batch.verified_at is not None
            assert batch.archive_sha256 is not None
            assert batch.archive_size_bytes is not None
            assert batch.verification_attempt_count == 1

            # 8. Verify that the archive file exists.
            assert await storage.exists(batch.archive_key)

            # 9. Verify that the archive snapshot exists.
            items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem).where(
                            KnowledgeDocumentUploadArchiveItem.batch_id == batch_id
                        )
                    )
                ).all()
            )

            assert len(items) == 1
            assert items[0].operation_id == operation_id
            assert len(items[0].snapshot_sha256) == 64

            # 10. Verify the expected audit events.
            events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id
                        )
                    )
                ).all()
            )

            event_types = {event.event_type for event in events}

            assert event_types == {
                KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
                KnowledgeDocumentUploadArchiveEventType.ARCHIVE_WRITTEN.value,
                KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value,
            }

            # 11. Source operation must remain unchanged.
            source_operation = await session.get(
                KnowledgeDocumentUploadOperation,
                operation_id,
            )

            assert source_operation is not None
            assert (
                source_operation.status
                == KnowledgeDocumentUploadOperationStatus.CLEANED.value
            )
            assert source_operation.storage_key == original_storage_key
            assert source_operation.workspace_id == workspace_id

    finally:
        # Rolling back the outer transaction removes all test DB records.
        # The immutable audit-event trigger does not interfere with rollback.
        if outer_transaction.is_active:
            await outer_transaction.rollback()

        await connection.close()
