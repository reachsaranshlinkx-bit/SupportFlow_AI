"""PostgreSQL integration tests for knowledge upload archive purge preview."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select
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
from app.services import knowledge_document_upload_archive_purge as purge_svc
from app.services.knowledge_document_upload_archive_batch import (
    build_archive_storage_key,
)
from app.services.knowledge_document_upload_archive_format import (
    ARCHIVE_FORMAT_VERSION,
    build_upload_operation_snapshot,
    calculate_snapshot_sha256,
    serialize_archive_batch,
)
from app.services.knowledge_document_upload_archive_purge import (
    UploadArchivePurgeConfig,
    UploadArchivePurgeOutcome,
    preview_upload_archive_purge_candidates,
    purge_verified_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_restoration_service import (
    UploadArchiveRestorationOutcome,
    restore_purged_archive_batch,
)
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)


class _MemoryArchiveStorage:
    """Small in-memory storage fake for archive verification tests."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.requested_key: str | None = None

    def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        self.requested_key = storage_key

        async def _iterate() -> AsyncIterator[bytes]:
            for offset in range(0, len(self.payload), chunk_size):
                yield self.payload[offset : offset + chunk_size]

        return _iterate()


async def _seed_verified_batch(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
    verified_at: datetime,
    include_verified_event: bool = True,
) -> tuple[UUID, UUID, UUID]:
    """Create a consistent verified archive batch containing one CLEANED operation."""

    workspace_id = uuid4()
    knowledge_base_id = uuid4()
    operation_id = uuid4()
    batch_id = uuid4()

    operation_time = verified_at - timedelta(days=1)

    async with session_factory() as session, session.begin():
        workspace = Workspace(
            id=workspace_id,
            name=f"Purge Test Workspace {suffix}",
            slug=f"purge-test-ws-{suffix}",
        )
        session.add(workspace)
        await session.flush()

        knowledge_base = KnowledgeBase(
            id=knowledge_base_id,
            workspace_id=workspace_id,
            name=f"Purge Test KB {suffix}",
            slug=f"purge-test-kb-{suffix}",
        )
        session.add(knowledge_base)
        await session.flush()

        operation = KnowledgeDocumentUploadOperation(
            id=operation_id,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            document_id=None,
            version_id=None,
            storage_key=f"knowledge-documents/{operation_id.hex}",
            original_filename="purge-test.pdf",
            mime_type="application/pdf",
            size_bytes=1024,
            source_file_sha256=None,
            status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
            attempt_count=1,
            next_attempt_at=None,
            upload_lease_token=None,
            upload_lease_expires_at=None,
            recovery_lease_token=None,
            recovery_lease_expires_at=None,
            completed_at=None,
            cleaned_at=operation_time,
            created_at=operation_time,
            updated_at=operation_time,
        )
        session.add(operation)
        await session.flush()

        snapshot = build_upload_operation_snapshot(operation)

        serialized = serialize_archive_batch(
            archive_batch_id=batch_id,
            snapshots=[snapshot],
            schema_version=ARCHIVE_FORMAT_VERSION,
        )

        archive_key = build_archive_storage_key(batch_id)

        batch = KnowledgeDocumentUploadArchiveBatch(
            id=batch_id,
            status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
            archive_key=archive_key,
            format_version=ARCHIVE_FORMAT_VERSION,
            item_count=1,
            completed_item_count=0,
            cleaned_item_count=1,
            archive_size_bytes=serialized.archive_size_bytes,
            records_sha256=serialized.records_sha256,
            manifest_sha256=serialized.manifest_sha256,
            archive_sha256=serialized.archive_sha256,
            verified_at=verified_at,
            purged_at=None,
            archive_lease_token=None,
            archive_lease_expires_at=None,
            next_attempt_at=None,
            last_error_code=None,
            created_at=operation_time,
            updated_at=verified_at,
        )
        session.add(batch)
        await session.flush()

        archive_item = KnowledgeDocumentUploadArchiveItem(
            batch_id=batch_id,
            operation_id=operation_id,
            snapshot=snapshot,
            snapshot_sha256=calculate_snapshot_sha256(snapshot),
        )
        session.add(archive_item)

        if include_verified_event:
            session.add(
                KnowledgeDocumentUploadArchiveEvent(
                    batch_id=batch_id,
                    operation_id=None,
                    actor_user_id=None,
                    event_type=(
                        KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value
                    ),
                    details={
                        "archive_key": archive_key,
                        "record_count": serialized.record_count,
                        "records_sha256": serialized.records_sha256,
                        "manifest_sha256": serialized.manifest_sha256,
                        "archive_sha256": serialized.archive_sha256,
                    },
                    created_at=verified_at,
                )
            )

    return workspace_id, batch_id, operation_id


@pytest.mark.asyncio
async def test_preview_excludes_batch_when_source_operation_is_missing(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, batch_id, operation_id = await _seed_verified_batch(
        session_factory,
        suffix=suffix,
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        async with session_factory() as session:
            await session.execute(
                delete(KnowledgeDocumentUploadOperation).where(
                    KnowledgeDocumentUploadOperation.id == operation_id
                )
            )
            await session.commit()

        result = await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
            ),
            now=lambda: FIXED_NOW,
        )

        assert result.returned_count == 0
        assert all(item.batch_id != batch_id for item in result.items)

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_preview_excludes_modified_source_operation(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, batch_id, operation_id = await _seed_verified_batch(
        session_factory,
        suffix=suffix,
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        async with session_factory() as session:
            operation = await session.get(
                KnowledgeDocumentUploadOperation,
                operation_id,
            )
            assert operation is not None

            operation.original_filename = "modified-after-archive.pdf"
            await session.commit()

        result = await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
            ),
            now=lambda: FIXED_NOW,
        )

        assert result.returned_count == 0
        assert all(item.batch_id != batch_id for item in result.items)

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_preview_excludes_invalid_snapshot_checksum(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, batch_id, _ = await _seed_verified_batch(
        session_factory,
        suffix=suffix,
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        async with session_factory() as session:
            item = await session.scalar(
                select(KnowledgeDocumentUploadArchiveItem).where(
                    KnowledgeDocumentUploadArchiveItem.batch_id == batch_id
                )
            )
            assert item is not None

            # A valid-format but incorrect checksum.
            item.snapshot_sha256 = "0" * 64
            await session.commit()

        result = await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
            ),
            now=lambda: FIXED_NOW,
        )

        assert result.returned_count == 0

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_preview_excludes_batch_with_archive_lease(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, batch_id, _ = await _seed_verified_batch(
        session_factory,
        suffix=suffix,
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                batch_id,
            )
            assert batch is not None

            batch.archive_lease_token = uuid4()
            batch.archive_lease_expires_at = FIXED_NOW + timedelta(minutes=5)
            await session.commit()

        result = await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
            ),
            now=lambda: FIXED_NOW,
        )

        assert result.returned_count == 0

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_preview_excludes_batch_with_previous_purge_attempt(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, batch_id, _ = await _seed_verified_batch(
        session_factory,
        suffix=suffix,
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadArchiveEvent(
                    batch_id=batch_id,
                    operation_id=None,
                    actor_user_id=None,
                    event_type=(
                        KnowledgeDocumentUploadArchiveEventType.PURGE_STARTED.value
                    ),
                    details={"reason": "integration-test"},
                    created_at=FIXED_NOW,
                )
            )
            await session.commit()

        result = await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
            ),
            now=lambda: FIXED_NOW,
        )

        assert result.returned_count == 0

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
) -> None:
    """Remove source operations and workspace, preserving archive history."""

    async with session_factory() as session:
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
        await session.commit()


@pytest.mark.asyncio
async def test_preview_includes_old_verified_consistent_batch(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]
    verified_at = FIXED_NOW - timedelta(days=90)

    workspace_id, batch_id, operation_id = await _seed_verified_batch(
        session_factory,
        suffix=suffix,
        verified_at=verified_at,
    )

    try:
        result = await preview_upload_archive_purge_candidates(
            session_factory=session_factory,
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
                batch_size=10,
            ),
            now=lambda: FIXED_NOW,
        )

        assert result.enabled is True
        assert result.retention_days == 30
        assert result.cutoff_at == FIXED_NOW - timedelta(days=30)
        assert result.returned_count == 1
        assert result.has_more is False

        candidate = result.items[0]
        assert candidate.batch_id == batch_id
        assert candidate.verified_at == verified_at
        assert candidate.item_count == 1
        assert candidate.cleaned_item_count == 1

        # Prove that the preview did not modify source or archive state.
        async with session_factory() as session:
            operation = await session.get(
                KnowledgeDocumentUploadOperation,
                operation_id,
            )
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                batch_id,
            )

            items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem).where(
                            KnowledgeDocumentUploadArchiveItem.batch_id == batch_id
                        )
                    )
                ).all()
            )

            events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id == batch_id
                        )
                    )
                ).all()
            )

        assert operation is not None
        assert operation.status == KnowledgeDocumentUploadOperationStatus.CLEANED.value

        assert batch is not None
        assert batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
        assert batch.purged_at is None

        assert len(items) == 1
        assert len(events) == 1

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


async def _seed_verified_mixed_batch_with_storage(
    session_factory: async_sessionmaker[AsyncSession],
    storage: LocalStorage,
    *,
    suffix: str,
    verified_at: datetime,
) -> dict[str, UUID]:
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    op_completed_id = uuid4()
    op_cleaned_id = uuid4()
    batch_id = uuid4()

    op_time = verified_at - timedelta(days=1)
    completed_key = f"knowledge-documents/{op_completed_id.hex}"
    cleaned_key = f"knowledge-documents/{op_cleaned_id.hex}"
    completed_sha = "a" * 64

    async with session_factory() as session, session.begin():
        session.add(
            Workspace(
                id=ws_id,
                name=f"Purge Exec WS {suffix}",
                slug=f"purge-exec-ws-{suffix}",
            )
        )
        await session.flush()

        session.add(
            KnowledgeBase(
                id=kb_id,
                workspace_id=ws_id,
                name=f"Purge Exec KB {suffix}",
                slug=f"purge-exec-kb-{suffix}",
            )
        )
        await session.flush()

        session.add(
            KnowledgeDocument(
                id=doc_id,
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                display_id=f"DOC-{suffix[:8]}",
                title=f"Purge Exec Doc {suffix}",
                slug=f"purge-exec-doc-{suffix}",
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
                original_filename="completed.pdf",
                mime_type="application/pdf",
                size_bytes=4096,
                source_file_sha256=completed_sha,
                processing_status=KnowledgeProcessingStatus.PENDING.value,
            )
        )
        await session.flush()

        op_completed = KnowledgeDocumentUploadOperation(
            id=op_completed_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            document_id=doc_id,
            version_id=ver_id,
            storage_key=completed_key,
            original_filename="completed.pdf",
            mime_type="application/pdf",
            size_bytes=4096,
            source_file_sha256=completed_sha,
            status=KnowledgeDocumentUploadOperationStatus.COMPLETED.value,
            attempt_count=1,
            completed_at=op_time,
            created_at=op_time,
            updated_at=op_time,
        )
        op_cleaned = KnowledgeDocumentUploadOperation(
            id=op_cleaned_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            storage_key=cleaned_key,
            original_filename="cleaned.pdf",
            mime_type="application/pdf",
            size_bytes=1024,
            status=KnowledgeDocumentUploadOperationStatus.CLEANED.value,
            attempt_count=2,
            cleaned_at=op_time,
            created_at=op_time,
            updated_at=op_time,
        )
        session.add_all([op_completed, op_cleaned])
        await session.flush()

        snap1 = build_upload_operation_snapshot(op_completed)
        snap2 = build_upload_operation_snapshot(op_cleaned)
        serialized = serialize_archive_batch(
            archive_batch_id=batch_id,
            snapshots=[snap1, snap2],
            schema_version=ARCHIVE_FORMAT_VERSION,
        )
        archive_key = build_archive_storage_key(batch_id)

        session.add(
            KnowledgeDocumentUploadArchiveBatch(
                id=batch_id,
                status=KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value,
                archive_key=archive_key,
                format_version=ARCHIVE_FORMAT_VERSION,
                item_count=2,
                completed_item_count=1,
                cleaned_item_count=1,
                archive_size_bytes=serialized.archive_size_bytes,
                records_sha256=serialized.records_sha256,
                manifest_sha256=serialized.manifest_sha256,
                archive_sha256=serialized.archive_sha256,
                verified_at=verified_at,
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
                    snapshot_sha256=calculate_snapshot_sha256(snap1),
                    snapshot=snap1,
                ),
                KnowledgeDocumentUploadArchiveItem(
                    id=uuid4(),
                    batch_id=batch_id,
                    operation_id=op_cleaned_id,
                    snapshot_sha256=calculate_snapshot_sha256(snap2),
                    snapshot=snap2,
                ),
                KnowledgeDocumentUploadArchiveEvent(
                    batch_id=batch_id,
                    event_type=(
                        KnowledgeDocumentUploadArchiveEventType.ARCHIVE_VERIFIED.value
                    ),
                    created_at=verified_at,
                ),
            ]
        )

    async def _chunks():
        yield serialized.archive_bytes

    await storage.put(
        _chunks(),
        namespace="knowledge-upload-archives",
        storage_key=archive_key,
    )

    return {
        "workspace_id": ws_id,
        "batch_id": batch_id,
        "op_completed_id": op_completed_id,
        "op_cleaned_id": op_cleaned_id,
    }


@pytest.mark.asyncio
async def test_purge_executes_atomically_and_allows_post_purge_restoration_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=30),
    )
    config = UploadArchivePurgeConfig(enabled=True, retention_days=30)
    actor_user_id = uuid4()

    async with session_factory() as session, session.begin():
        session.add(
            User(
                id=actor_user_id,
                email=f"purge-actor-{uuid4().hex}@example.com",
                full_name="Purge Test Operator",
            )
        )

    try:
        result = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=seeded["batch_id"],
            config=config,
            actor_user_id=actor_user_id,
            now=lambda: FIXED_NOW,
        )

        assert result.outcome == UploadArchivePurgeOutcome.PURGED
        assert result.status == KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
        assert result.total_item_count == 2
        assert result.purged_count == 2
        assert result.purged_at == FIXED_NOW

        archive_key = build_archive_storage_key(seeded["batch_id"])
        assert await storage.exists(archive_key) is True

        async with session_factory() as session:
            remaining_ops = int(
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
            assert remaining_ops == 0

            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch, seeded["batch_id"]
            )
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.PURGED.value
            )
            assert batch.purged_at == FIXED_NOW

            events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == seeded["batch_id"]
                        )
                    )
                ).all()
            )
            purge_event = next(
                (
                    event
                    for event in events
                    if event.event_type
                    == KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value
                ),
                None,
            )

            assert purge_event is not None
            assert purge_event.actor_user_id == actor_user_id
            event_types = [e.event_type for e in events]
            assert (
                KnowledgeDocumentUploadArchiveEventType.PURGE_STARTED.value
                not in event_types
            )
            assert (
                KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value
                in event_types
            )

        # Restoration after purge must succeed cleanly.
        restore_res = await restore_purged_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=seeded["batch_id"],
            now=lambda: FIXED_NOW + timedelta(minutes=1),
        )
        assert restore_res.outcome == UploadArchiveRestorationOutcome.RESTORED
        assert restore_res.restored_count == 2

        async with session_factory() as session:
            restored_ops = int(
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
            assert restored_ops == 2
    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_purge_rejects_unknown_actor_without_deleting_source_operations_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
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

    unknown_actor_id = uuid4()

    try:
        result = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=seeded["batch_id"],
            config=UploadArchivePurgeConfig(
                enabled=True,
                retention_days=30,
            ),
            actor_user_id=unknown_actor_id,
            now=lambda: FIXED_NOW,
        )

        assert result.outcome == UploadArchivePurgeOutcome.CONFLICT
        assert result.error_code == "InvalidActorUserId"

        async with session_factory() as session:
            remaining_ops = int(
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

        assert remaining_ops == 2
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
async def test_concurrent_purge_is_idempotent_with_single_audit_event_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    config = UploadArchivePurgeConfig(enabled=True, retention_days=30)

    try:
        results = await asyncio.gather(
            purge_verified_upload_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=seeded["batch_id"],
                config=config,
                now=lambda: FIXED_NOW,
            ),
            purge_verified_upload_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=seeded["batch_id"],
                config=config,
                now=lambda: FIXED_NOW,
            ),
        )
        outcomes = sorted(r.outcome.value for r in results)
        assert outcomes == [
            UploadArchivePurgeOutcome.ALREADY_PURGED.value,
            UploadArchivePurgeOutcome.PURGED.value,
        ]

        async with session_factory() as session:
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
            assert len(purge_events) == 1
    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_purge_rejects_retention_boundary_missing_corrupt_and_oversized_archive_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)

    # 1. Retention boundary: 1 second too recent
    ws1 = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=30) + timedelta(seconds=1),
    )
    # 2. Missing physical archive
    ws2 = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    # 3. Corrupted physical archive
    ws3 = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        cfg = UploadArchivePurgeConfig(enabled=True, retention_days=30)

        r_recent = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=ws1["batch_id"],
            config=cfg,
            now=lambda: FIXED_NOW,
        )
        assert r_recent.outcome == UploadArchivePurgeOutcome.INELIGIBLE_STATUS
        assert r_recent.error_code == "ArchiveBatchRetentionNotElapsed"

        # Delete physical archive from storage for ws2
        await storage.delete(build_archive_storage_key(ws2["batch_id"]))
        r_missing = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=ws2["batch_id"],
            config=cfg,
            now=lambda: FIXED_NOW,
        )
        assert r_missing.outcome == UploadArchivePurgeOutcome.STORAGE_ERROR
        assert r_missing.error_code == "ObjectNotFoundError"

        # Oversized rejection via max_archive_bytes on ws3
        r_oversized = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=ws3["batch_id"],
            config=UploadArchivePurgeConfig(
                enabled=True, retention_days=30, max_archive_bytes=64, chunk_size=32
            ),
            now=lambda: FIXED_NOW,
        )
        assert r_oversized.outcome == UploadArchivePurgeOutcome.VERIFICATION_FAILED
        assert r_oversized.error_code == "InvalidArchiveBatchMetadata"

        # Corrupt physical archive file on disk for ws3
        corrupt_key = build_archive_storage_key(ws3["batch_id"])
        corrupt_path = storage._path_for_key(corrupt_key)
        original_bytes = corrupt_path.read_bytes()
        corrupt_path.write_bytes(original_bytes[:-1] + b"x")
        r_corrupt = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=ws3["batch_id"],
            config=cfg,
            now=lambda: FIXED_NOW,
        )
        assert r_corrupt.outcome == UploadArchivePurgeOutcome.VERIFICATION_FAILED
        assert r_corrupt.error_code == "ArchiveChecksumMismatch"

        # Verify zero source operations were deleted in any failure case
        async with session_factory() as session:
            for ws_data in (ws1, ws2, ws3):
                count = int(
                    (
                        await session.scalar(
                            select(func.count())
                            .select_from(KnowledgeDocumentUploadOperation)
                            .where(
                                KnowledgeDocumentUploadOperation.workspace_id
                                == ws_data["workspace_id"]
                            )
                        )
                    )
                    or 0
                )
                assert count == 2
    finally:
        await _cleanup_workspace(session_factory, workspace_id=ws1["workspace_id"])
        await _cleanup_workspace(session_factory, workspace_id=ws2["workspace_id"])
        await _cleanup_workspace(session_factory, workspace_id=ws3["workspace_id"])


@pytest.mark.asyncio
async def test_purge_rolls_back_on_audit_event_failure_and_rejects_source_mutations_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    cfg = UploadArchivePurgeConfig(enabled=True, retention_days=30)

    try:
        # Simulate failure when adding PURGE_COMPLETED audit event -> rollback delete!
        original_add = AsyncSession.add

        def _failing_add(self: AsyncSession, instance: object) -> None:
            if type(instance) is KnowledgeDocumentUploadArchiveEvent:
                raise RuntimeError("Simulated audit event write failure")
            original_add(self, instance)

        monkeypatch.setattr(AsyncSession, "add", _failing_add)
        with pytest.raises(RuntimeError, match="Simulated audit event write failure"):
            await purge_verified_upload_archive_batch(
                session_factory=session_factory,
                storage=storage,
                batch_id=seeded["batch_id"],
                config=cfg,
                now=lambda: FIXED_NOW,
            )

        async with session_factory() as session:
            count = int(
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
            assert count == 2
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch, seeded["batch_id"]
            )
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
            )
            assert batch.purged_at is None
    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )


@pytest.mark.asyncio
async def test_purge_rejects_source_operation_mutation_during_preflight_to_tx_gap_in_pg(
    test_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    storage = LocalStorage(tmp_path)
    seeded = await _seed_verified_mixed_batch_with_storage(
        session_factory,
        storage,
        suffix=uuid4().hex[:12],
        verified_at=FIXED_NOW - timedelta(days=90),
    )
    cfg = UploadArchivePurgeConfig(enabled=True, retention_days=30)

    try:
        original_reader = purge_svc._read_archive_bytes_bounded

        async def _mutating_reader(**kwargs):
            archive_bytes = await original_reader(**kwargs)
            async with session_factory() as mutate_session, mutate_session.begin():
                op = await mutate_session.get(
                    KnowledgeDocumentUploadOperation, seeded["op_cleaned_id"]
                )
                assert op is not None
                op.original_filename = "mutated-during-gap.pdf"
            return archive_bytes

        monkeypatch.setattr(purge_svc, "_read_archive_bytes_bounded", _mutating_reader)

        result = await purge_verified_upload_archive_batch(
            session_factory=session_factory,
            storage=storage,
            batch_id=seeded["batch_id"],
            config=cfg,
            now=lambda: FIXED_NOW,
        )

        assert result.outcome == UploadArchivePurgeOutcome.VERIFICATION_FAILED
        assert result.error_code == "ArchiveSnapshotConsistencyMismatch"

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
            assert op_count == 2

            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch, seeded["batch_id"]
            )
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.VERIFIED.value
            )
            assert batch.purged_at is None

            purge_event_count = int(
                (
                    await session.scalar(
                        select(func.count())
                        .select_from(KnowledgeDocumentUploadArchiveEvent)
                        .where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == seeded["batch_id"],
                            KnowledgeDocumentUploadArchiveEvent.event_type
                            == KnowledgeDocumentUploadArchiveEventType.PURGE_COMPLETED.value,
                        )
                    )
                )
                or 0
            )
            assert purge_event_count == 0
    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=seeded["workspace_id"],
        )
