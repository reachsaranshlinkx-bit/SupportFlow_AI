"""PostgreSQL integration tests for database archive batch restoration."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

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
from app.models.knowledge_upload_archive import (
    KnowledgeDocumentUploadArchiveBatch,
    KnowledgeDocumentUploadArchiveBatchStatus,
    KnowledgeDocumentUploadArchiveEvent,
    KnowledgeDocumentUploadArchiveEventType,
    KnowledgeDocumentUploadArchiveItem,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    serialize_archive_batch,
)
from app.services.knowledge_document_upload_archive_restoration_service import (
    UploadArchiveRestorationOutcome,
    restore_purged_archive_batch,
)
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 7, 11, 30, 0, tzinfo=UTC)


async def _seed_purged_archive_batch_in_pg(
    session_factory: async_sessionmaker[AsyncSession],
    storage: LocalStorage,
    *,
    suffix: str,
    seed_conflicting_op: bool = False,
) -> dict[str, UUID]:
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    deleted_actor_id = uuid4()
    existing_actor_id = uuid4()
    op_completed_id = uuid4()
    op_cleaned_id = uuid4()
    batch_id = uuid4()

    completed_key = f"knowledge-documents/{op_completed_id.hex}"
    cleaned_key = f"knowledge-documents/{op_cleaned_id.hex}"
    completed_sha = "a" * 64

    async with session_factory() as session, session.begin():
        session.add(
            User(
                id=existing_actor_id,
                email=f"restore-actor-{suffix}@example.com",
                full_name="Restore Actor",
                is_active=True,
            )
        )
        session.add(
            Workspace(
                id=ws_id,
                name=f"Restore WS {suffix}",
                slug=f"restore-ws-{suffix}",
            )
        )
        await session.flush()

        session.add(
            KnowledgeBase(
                id=kb_id,
                workspace_id=ws_id,
                name=f"Restore KB {suffix}",
                slug=f"restore-kb-{suffix}",
            )
        )
        await session.flush()

        session.add(
            KnowledgeDocument(
                id=doc_id,
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id=f"DOC-{suffix[:8]}",
                title=f"Restored Doc {suffix}",
                slug=f"restored-doc-{suffix}",
                category="general",
                status=KnowledgeDocumentStatus.DRAFT.value,
            )
        )
        await session.flush()

        session.add(
            KnowledgeDocumentVersion(
                id=ver_id,
                workspace_id=ws_id,
                document_id=doc_id,
                version_number=1,
                version_label="v1",
                source_type=KnowledgeSourceType.UPLOAD.value,
                storage_key=completed_key,
                original_filename="restored.pdf",
                mime_type="application/pdf",
                size_bytes=4096,
                source_file_sha256=completed_sha,
                processing_status=KnowledgeProcessingStatus.PENDING.value,
            )
        )
        await session.flush()

        if seed_conflicting_op:
            session.add(
                KnowledgeDocumentUploadOperation(
                    id=uuid4(),
                    workspace_id=ws_id,
                    knowledge_base_id=kb_id,
                    storage_key=cleaned_key,
                    original_filename="conflict.pdf",
                    mime_type="application/pdf",
                    size_bytes=512,
                    status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
                    attempt_count=1,
                    cleaned_at=FIXED_NOW - timedelta(minutes=2),
                    created_at=FIXED_NOW - timedelta(minutes=5),
                    updated_at=FIXED_NOW - timedelta(minutes=2),
                )
            )
            await session.flush()

    op_completed = KnowledgeDocumentUploadOperation(
        id=op_completed_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        actor_user_id=deleted_actor_id,
        document_id=doc_id,
        version_id=ver_id,
        storage_key=completed_key,
        original_filename="restored.pdf",
        mime_type="application/pdf",
        size_bytes=4096,
        source_file_sha256=completed_sha,
        status=KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
        attempt_count=2,
        last_attempt_at=FIXED_NOW - timedelta(minutes=20),
        next_attempt_at=None,
        last_error_code=None,
        completed_at=FIXED_NOW - timedelta(minutes=19),
        cleaned_at=None,
        created_at=FIXED_NOW - timedelta(minutes=25),
        updated_at=FIXED_NOW - timedelta(minutes=19),
    )
    op_cleaned = KnowledgeDocumentUploadOperation(
        id=op_cleaned_id,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        actor_user_id=existing_actor_id,
        document_id=None,
        version_id=None,
        storage_key=cleaned_key,
        original_filename="cleaned.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        source_file_sha256=None,
        status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
        attempt_count=3,
        last_attempt_at=FIXED_NOW - timedelta(minutes=30),
        next_attempt_at=None,
        last_error_code="StorageOperationError",
        completed_at=None,
        cleaned_at=FIXED_NOW - timedelta(minutes=29),
        created_at=FIXED_NOW - timedelta(minutes=35),
        updated_at=FIXED_NOW - timedelta(minutes=29),
    )

    snap_completed = build_upload_operation_snapshot(op_completed)
    snap_cleaned = build_upload_operation_snapshot(op_cleaned)
    serialized = serialize_archive_batch(
        archive_batch_id=batch_id,
        snapshots=[snap_completed, snap_cleaned],
    )

    archive_key = f"knowledge-upload-archives/{batch_id.hex}"

    async def _chunks():
        yield serialized.archive_bytes

    await storage.put(
        _chunks(),
        namespace="knowledge-upload-archives",
        storage_key=archive_key,
    )

    async with session_factory() as session, session.begin():
        session.add(
            KnowledgeDocumentUploadArchiveBatch(
                id=batch_id,
                status=KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value,
                archive_key=archive_key,
                format_version=ARCHIVE_FORMAT_VERSION,
                item_count=2,
                completed_item_count=1,
                cleaned_item_count=1,
                archive_size_bytes=serialized.archive_size_bytes,
                records_sha256=serialized.records_sha256,
                manifest_sha256=serialized.manifest_sha256,
                archive_sha256=serialized.archive_sha256,
                verified_at=FIXED_NOW - timedelta(minutes=10),
                purged_at=FIXED_NOW - timedelta(minutes=5),
                reason="scheduled_retention",
            )
        )
        await session.flush()

        session.add_all(
            [
                KnowledgeDocumentUploadArchiveItem(
                    id=uuid4(),
                    batch_id=batch_id,
                    operation_id=op_completed_id,
                    snapshot_sha256=calculate_snapshot_sha256(snap_completed),
                    snapshot=snap_completed,
                ),
                KnowledgeDocumentUploadArchiveItem(
                    id=uuid4(),
                    batch_id=batch_id,
                    operation_id=op_cleaned_id,
                    snapshot_sha256=calculate_snapshot_sha256(snap_cleaned),
                    snapshot=snap_cleaned,
                ),
            ]
        )

    return {
        "batch_id": batch_id,
        "workspace_id": ws_id,
        "user_id": existing_actor_id,
        "op_completed_id": op_completed_id,
        "op_cleaned_id": op_cleaned_id,
    }


async def _cleanup_seeded_records(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    batch_id: UUID,
    workspace_id: UUID,
    user_id: UUID,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            text(
                "ALTER TABLE knowledge_document_upload_archive_events "
                "DISABLE TRIGGER trg_kdoc_upload_archive_events_immutable"
            )
        )
        try:
            await session.execute(
                delete(KnowledgeDocumentUploadArchiveEvent).where(
                    KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id
                )
            )
        finally:
            await session.execute(
                text(
                    "ALTER TABLE knowledge_document_upload_archive_events "
                    "ENABLE TRIGGER trg_kdoc_upload_archive_events_immutable"
                )
            )

        await session.execute(
            delete(KnowledgeDocumentUploadArchiveItem).where(
                KnowledgeDocumentUploadArchiveItem.batch_id == batch_id
            )
        )
        await session.execute(
            delete(KnowledgeDocumentUploadArchiveBatch).where(
                KnowledgeDocumentUploadArchiveBatch.id == batch_id
            )
        )
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
        await session.execute(delete(User).where(User.id == user_id))


@pytest.mark.asyncio
async def test_concurrent_restoration_idempotency_and_audit_event_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_purged_archive_batch_in_pg(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
    )

    try:
        results = await asyncio.gather(
            restore_purged_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=seeded["batch_id"],
                now=lambda: FIXED_NOW,
            ),
            restore_purged_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=seeded["batch_id"],
                now=lambda: FIXED_NOW,
            ),
        )

        outcomes = sorted(r.outcome.value for r in results)
        assert outcomes == [
            UploadArchiveRestorationOutcome.ALREADY_RESTORED.value,
            UploadArchiveRestorationOutcome.RESTORED.value,
        ]

        restored_result = next(
            r for r in results if r.outcome == UploadArchiveRestorationOutcome.RESTORED
        )
        assert restored_result.restored_count == 2
        assert restored_result.actor_references_cleared_count == 1
        assert restored_result.status == "purged"

        async with session_factory() as session:
            ops = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadOperation).where(
                            KnowledgeDocumentUploadOperation.workspace_id
                            == seeded["workspace_id"]
                        )
                    )
                ).all()
            )
            assert len(ops) == 2
            by_id = {op.id: op for op in ops}
            assert by_id[seeded["op_completed_id"]].actor_user_id is None
            assert by_id[seeded["op_cleaned_id"]].actor_user_id == seeded["user_id"]

            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch, seeded["batch_id"]
            )
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
            )

            restore_events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == seeded["batch_id"],
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value,
                        )
                    )
                ).all()
            )
            assert len(restore_events) == 1
            assert restore_events[0].details is not None
            assert "archive_key" not in restore_events[0].details
            assert restore_events[0].details["restored_count"] == 2
            assert restore_events[0].details["actor_references_cleared_count"] == 1
    finally:
        await _cleanup_seeded_records(
            session_factory,
            batch_id=seeded["batch_id"],
            workspace_id=seeded["workspace_id"],
            user_id=seeded["user_id"],
        )
        async with session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveEvent)
                    .where(
                        KnowledgeDocumentUploadArchiveEvent.batch_id
                        == seeded["batch_id"]
                    )
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveItem)
                    .where(
                        KnowledgeDocumentUploadArchiveItem.batch_id
                        == seeded["batch_id"]
                    )
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveBatch)
                    .where(KnowledgeDocumentUploadArchiveBatch.id == seeded["batch_id"])
                )
            ) == 0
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
                    .select_from(Workspace)
                    .where(Workspace.id == seeded["workspace_id"])
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(User)
                    .where(User.id == seeded["user_id"])
                )
            ) == 0


@pytest.mark.asyncio
async def test_conflict_aborts_transaction_without_partial_inserts_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_purged_archive_batch_in_pg(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        seed_conflicting_op=True,
    )

    try:
        result = await restore_purged_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=seeded["batch_id"],
            now=lambda: FIXED_NOW,
        )
        assert result.outcome == UploadArchiveRestorationOutcome.CONFLICT
        assert result.error_code == "StorageKeyConflict"

        async with session_factory() as session:
            op_count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(KnowledgeDocumentUploadOperation)
                        .where(
                            KnowledgeDocumentUploadOperation.workspace_id
                            == seeded["workspace_id"]
                        )
                    )
                )
                or 0
            )
            assert op_count == 1

            restore_event_count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(KnowledgeDocumentUploadArchiveEvent)
                        .where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == seeded["batch_id"],
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.RESTORE_COMPLETED.value,
                        )
                    )
                )
                or 0
            )
            assert restore_event_count == 0
    finally:
        await _cleanup_seeded_records(
            session_factory,
            batch_id=seeded["batch_id"],
            workspace_id=seeded["workspace_id"],
            user_id=seeded["user_id"],
        )
        async with session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveEvent)
                    .where(
                        KnowledgeDocumentUploadArchiveEvent.batch_id
                        == seeded["batch_id"]
                    )
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveItem)
                    .where(
                        KnowledgeDocumentUploadArchiveItem.batch_id
                        == seeded["batch_id"]
                    )
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(KnowledgeDocumentUploadArchiveBatch)
                    .where(KnowledgeDocumentUploadArchiveBatch.id == seeded["batch_id"])
                )
            ) == 0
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
                    .select_from(Workspace)
                    .where(Workspace.id == seeded["workspace_id"])
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(User)
                    .where(User.id == seeded["user_id"])
                )
            ) == 0
