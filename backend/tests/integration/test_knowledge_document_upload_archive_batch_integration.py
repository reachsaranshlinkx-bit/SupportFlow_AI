"""PostgreSQL integration tests for knowledge upload archive batch creation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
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
from app.models.workspace import Workspace
from app.services import knowledge_document_upload_archive_batch as batch_service
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
)
from app.services.knowledge_document_upload_archive_batch import (
    backfill_missing_batch_prepared_events,
    create_upload_archive_batch,
)
from app.services.knowledge_document_upload_archive_format import (
    calculate_snapshot_sha256,
)
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.integration

FIXED_NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)


async def _seed_workspace_and_kb(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        workspace = Workspace(
            name=f"Archive Batch Workspace {suffix}",
            slug=f"archive-batch-ws-{suffix}",
        )
        session.add(workspace)
        await session.flush()

        knowledge_base = KnowledgeBase(
            workspace_id=workspace.id,
            name=f"Archive Batch KB {suffix}",
            slug=f"archive-batch-kb-{suffix}",
        )
        session.add(knowledge_base)
        await session.commit()

        return workspace.id, knowledge_base.id


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
) -> None:
    async with session_factory() as session:
        # Remove source operations so their RESTRICT foreign keys
        # no longer prevent workspace deletion.
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )

        # Keep archive batches, snapshots, and append-only audit events.
        # They are deliberately independent of source operations.
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))

        await session.commit()


async def _add_document_version(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    suffix: str,
    storage_key: str,
) -> tuple[KnowledgeDocument, KnowledgeDocumentVersion]:
    document = KnowledgeDocument(
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        display_id=f"DOC-ARCH-{suffix[:8].upper()}",
        title=f"Archive Batch Document {suffix}",
        slug=f"archive-batch-doc-{suffix}",
        category="Operations",
        status=KnowledgeDocumentStatus.DRAFT,
        tags=[],
    )
    session.add(document)
    await session.flush()

    version = KnowledgeDocumentVersion(
        workspace_id=workspace_id,
        document_id=document.id,
        version_number=1,
        version_label="v1.0",
        source_type=KnowledgeSourceType.UPLOAD,
        storage_key=storage_key,
        original_filename="archive-test.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        source_file_sha256="a" * 64,
        processing_status=KnowledgeProcessingStatus.PENDING,
    )
    session.add(version)
    await session.flush()

    document.current_version_id = version.id
    await session.flush()

    return document, version


def _make_operation(
    *,
    operation_id: UUID,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    status: KnowledgeDocumentUploadOperationStatus,
    storage_key: str,
    resolved_at: datetime,
    document_id: UUID | None = None,
    version_id: UUID | None = None,
) -> KnowledgeDocumentUploadOperation:
    is_completed = status == KnowledgeDocumentUploadOperationStatus.COMPLETED
    is_cleaned = status == KnowledgeDocumentUploadOperationStatus.CLEANED

    return KnowledgeDocumentUploadOperation(
        id=operation_id,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        document_id=document_id,
        version_id=version_id,
        storage_key=storage_key,
        original_filename="archive-test.pdf",
        mime_type="application/pdf",
        size_bytes=1024,
        source_file_sha256="a" * 64 if is_completed else None,
        status=status.value,
        attempt_count=2,
        next_attempt_at=None,
        upload_lease_token=None,
        upload_lease_expires_at=None,
        recovery_lease_token=None,
        recovery_lease_expires_at=None,
        completed_at=resolved_at if is_completed else None,
        cleaned_at=resolved_at if is_cleaned else None,
        created_at=resolved_at,
        updated_at=resolved_at,
    )


async def _seed_eligible_operations(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    suffix: str,
    resolved_at: datetime,
) -> tuple[UUID, UUID]:
    completed_id = uuid4()
    cleaned_id = uuid4()
    completed_key = f"knowledge-documents/{completed_id.hex}"

    async with session_factory() as session:
        document, version = await _add_document_version(
            session,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            suffix=f"completed-{suffix}",
            storage_key=completed_key,
        )

        completed = _make_operation(
            operation_id=completed_id,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
            storage_key=completed_key,
            resolved_at=resolved_at,
            document_id=document.id,
            version_id=version.id,
        )

        cleaned = _make_operation(
            operation_id=cleaned_id,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            status=KnowledgeDocumentUploadOperationStatus.CLEANED,
            storage_key=f"knowledge-documents/{cleaned_id.hex}",
            resolved_at=resolved_at,
        )

        session.add_all([completed, cleaned])
        await session.commit()

    return completed_id, cleaned_id


async def _count_batches_for_reason(
    session_factory: async_sessionmaker[AsyncSession],
    reason: str,
) -> int:
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(KnowledgeDocumentUploadArchiveBatch)
            .where(KnowledgeDocumentUploadArchiveBatch.reason == reason)
        )
        return int(count or 0)


@pytest.mark.asyncio
async def test_creates_batch_with_completed_and_cleaned_snapshots(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]
    reason = f"batch-create-{suffix}"

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    operation_ids = await _seed_eligible_operations(
        session_factory,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        suffix=suffix,
        resolved_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        result = await create_upload_archive_batch(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
                batch_size=10,
            ),
            reason=reason,
            now=lambda: FIXED_NOW,
        )

        assert result is not None

        assert result.item_count == 2
        assert result.completed_item_count == 1
        assert result.cleaned_item_count == 1
        assert set(result.operation_ids) == set(operation_ids)
        assert result.archive_key == f"knowledge-upload-archives/{result.batch_id.hex}"
        assert LocalStorage._parse_key(result.archive_key) == (
            "knowledge-upload-archives",
            result.batch_id.hex,
        )

        async with session_factory() as session:
            batch = await session.get(
                KnowledgeDocumentUploadArchiveBatch,
                result.batch_id,
            )
            assert batch is not None
            assert (
                batch.status == KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value
            )
            assert batch.item_count == 2
            assert batch.completed_item_count == 1
            assert batch.cleaned_item_count == 1
            assert batch.archive_size_bytes is None
            assert batch.archive_sha256 is None
            assert batch.archive_lease_token is None
            assert batch.archive_lease_expires_at is None

            items = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveItem).where(
                            KnowledgeDocumentUploadArchiveItem.batch_id
                            == result.batch_id
                        )
                    )
                ).all()
            )
            events = list(
                (
                    await session.scalars(
                        select(KnowledgeDocumentUploadArchiveEvent).where(
                            KnowledgeDocumentUploadArchiveEvent.batch_id
                            == result.batch_id
                        )
                    )
                ).all()
            )

        assert len(events) == 1
        assert (
            events[0].event_type
            == KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value
        )
        assert events[0].details is not None
        assert events[0].details["archive_key"] == result.archive_key
        assert events[0].details["item_count"] == 2

        assert len(items) == 2
        assert {item.operation_id for item in items} == set(operation_ids)

        for item in items:
            assert item.snapshot["operation_id"] == str(item.operation_id)
            assert calculate_snapshot_sha256(item.snapshot) == item.snapshot_sha256

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_source_operations_remain_unchanged(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    operation_ids = await _seed_eligible_operations(
        session_factory,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        suffix=suffix,
        resolved_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        async with session_factory() as session:
            before = {
                operation.id: (
                    operation.status,
                    operation.storage_key,
                    operation.attempt_count,
                    operation.updated_at,
                    operation.completed_at,
                    operation.cleaned_at,
                )
                for operation in (
                    await session.scalars(
                        select(KnowledgeDocumentUploadOperation).where(
                            KnowledgeDocumentUploadOperation.id.in_(operation_ids)
                        )
                    )
                ).all()
            }

        result = await create_upload_archive_batch(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
            ),
            reason=f"source-unchanged-{suffix}",
            now=lambda: FIXED_NOW,
        )
        assert result is not None

        async with session_factory() as session:
            after_operations = (
                await session.scalars(
                    select(KnowledgeDocumentUploadOperation).where(
                        KnowledgeDocumentUploadOperation.id.in_(operation_ids)
                    )
                )
            ).all()

        after = {
            operation.id: (
                operation.status,
                operation.storage_key,
                operation.attempt_count,
                operation.updated_at,
                operation.completed_at,
                operation.cleaned_at,
            )
            for operation in after_operations
        }

        assert after == before
        assert set(after) == set(operation_ids)

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_disabled_archive_creation_does_not_write_records(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )

    result = await create_upload_archive_batch(
        session_factory=session_factory,
        config=UploadArchiveSelectionConfig(enabled=False),
    )

    assert result is None


@pytest.mark.asyncio
async def test_no_eligible_operations_creates_no_empty_batch(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]
    reason = f"no-eligible-{suffix}"

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    try:
        recent = FIXED_NOW - timedelta(days=2)

        async with session_factory() as session:
            operation = _make_operation(
                operation_id=uuid4(),
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                storage_key=f"knowledge-documents/{uuid4().hex}",
                resolved_at=recent,
            )
            session.add(operation)
            await session.commit()

        result = await create_upload_archive_batch(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
            ),
            reason=reason,
            now=lambda: FIXED_NOW,
        )

        assert result is None
        assert await _count_batches_for_reason(session_factory, reason) == 0

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_archived_operations_are_not_selected_again(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    await _seed_eligible_operations(
        session_factory,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        suffix=suffix,
        resolved_at=FIXED_NOW - timedelta(days=90),
    )

    try:
        config = UploadArchiveSelectionConfig(
            enabled=True,
            retention_days=30,
            batch_size=10,
        )

        first = await create_upload_archive_batch(
            session_factory=session_factory,
            config=config,
            reason=f"duplicate-first-{suffix}",
            now=lambda: FIXED_NOW,
        )

        assert first is not None

        second = await create_upload_archive_batch(
            session_factory=session_factory,
            config=config,
            reason=f"duplicate-second-{suffix}",
            now=lambda: FIXED_NOW,
        )

        assert second is None
        assert (
            await _count_batches_for_reason(
                session_factory,
                f"duplicate-first-{suffix}",
            )
            == 1
        )
        assert (
            await _count_batches_for_reason(
                session_factory,
                f"duplicate-second-{suffix}",
            )
            == 0
        )

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_batch_transaction_rolls_back_on_checksum_failure(
    test_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]
    reason = f"rollback-checksum-{suffix}"

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    await _seed_eligible_operations(
        session_factory,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        suffix=suffix,
        resolved_at=FIXED_NOW - timedelta(days=90),
    )

    def fail_checksum(snapshot: dict[str, object]) -> str:
        raise RuntimeError("Forced checksum failure for rollback test.")

    try:
        async with session_factory() as session:
            before_event_count = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(
                            KnowledgeDocumentUploadArchiveEvent
                        )
                    )
                )
                or 0
            )

        monkeypatch.setattr(
            batch_service,
            "calculate_snapshot_sha256",
            fail_checksum,
        )

        with pytest.raises(RuntimeError, match="Forced checksum failure"):
            await create_upload_archive_batch(
                session_factory=session_factory,
                config=UploadArchiveSelectionConfig(
                    enabled=True,
                    retention_days=30,
                    batch_size=10,
                ),
                reason=reason,
                now=lambda: FIXED_NOW,
            )

        assert await _count_batches_for_reason(session_factory, reason) == 0

        async with session_factory() as session:
            after_event_count = int(
                (
                    await session.scalar(
                        select(func.count()).select_from(
                            KnowledgeDocumentUploadArchiveEvent
                        )
                    )
                )
                or 0
            )
        assert after_event_count == before_event_count

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_locked_candidates_are_skipped_until_lock_is_released(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    operation_ids = await _seed_eligible_operations(
        session_factory,
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        suffix=suffix,
        resolved_at=FIXED_NOW - timedelta(days=90),
    )

    config = UploadArchiveSelectionConfig(
        enabled=True,
        retention_days=30,
        batch_size=10,
    )

    try:
        async with session_factory() as locking_session, locking_session.begin():
            locked_operations = (
                await locking_session.scalars(
                    select(KnowledgeDocumentUploadOperation)
                    .where(KnowledgeDocumentUploadOperation.id.in_(operation_ids))
                    .with_for_update()
                )
            ).all()

            assert len(locked_operations) == 2

            skipped = await create_upload_archive_batch(
                session_factory=session_factory,
                config=config,
                reason=f"locked-skipped-{suffix}",
                now=lambda: FIXED_NOW,
            )

            assert skipped is None

        after_release = await create_upload_archive_batch(
            session_factory=session_factory,
            config=config,
            reason=f"after-lock-release-{suffix}",
            now=lambda: FIXED_NOW,
        )

        assert after_release is not None
        assert after_release.item_count == 2

    finally:
        await _cleanup_workspace(
            session_factory,
            workspace_id=workspace_id,
        )


@pytest.mark.asyncio
async def test_archive_lease_pair_constraint_enforced_in_postgresql(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )

    both_null_id = uuid4()
    both_set_id = uuid4()
    async with session_factory() as session:
        session.add_all(
            [
                KnowledgeDocumentUploadArchiveBatch(
                    id=both_null_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                    archive_key=f"knowledge-upload-archives/{both_null_id.hex}",
                    item_count=0,
                    completed_item_count=0,
                    cleaned_item_count=0,
                    archive_lease_token=None,
                    archive_lease_expires_at=None,
                ),
                KnowledgeDocumentUploadArchiveBatch(
                    id=both_set_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                    archive_key=f"knowledge-upload-archives/{both_set_id.hex}",
                    item_count=0,
                    completed_item_count=0,
                    cleaned_item_count=0,
                    archive_lease_token=uuid4(),
                    archive_lease_expires_at=FIXED_NOW + timedelta(minutes=2),
                ),
            ]
        )
        await session.commit()

    only_token_id = uuid4()
    with pytest.raises(IntegrityError):
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadArchiveBatch(
                    id=only_token_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                    archive_key=f"knowledge-upload-archives/{only_token_id.hex}",
                    item_count=0,
                    completed_item_count=0,
                    cleaned_item_count=0,
                    archive_lease_token=uuid4(),
                    archive_lease_expires_at=None,
                )
            )
            await session.commit()

    only_expiry_id = uuid4()
    with pytest.raises(IntegrityError):
        async with session_factory() as session:
            session.add(
                KnowledgeDocumentUploadArchiveBatch(
                    id=only_expiry_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                    archive_key=f"knowledge-upload-archives/{only_expiry_id.hex}",
                    item_count=0,
                    completed_item_count=0,
                    cleaned_item_count=0,
                    archive_lease_token=None,
                    archive_lease_expires_at=FIXED_NOW + timedelta(minutes=2),
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_backfill_missing_batch_prepared_events_is_idempotent(
    test_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    missing_event_batch_id = uuid4()
    existing_event_batch_id = uuid4()

    async with session_factory() as session:
        session.add_all(
            [
                KnowledgeDocumentUploadArchiveBatch(
                    id=missing_event_batch_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                    archive_key=(
                        f"knowledge-upload-archives/v1/{missing_event_batch_id}/records.jsonl"
                    ),
                    item_count=1,
                    completed_item_count=1,
                    cleaned_item_count=0,
                ),
                KnowledgeDocumentUploadArchiveBatch(
                    id=existing_event_batch_id,
                    status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
                    archive_key=(
                        f"knowledge-upload-archives/{existing_event_batch_id.hex}"
                    ),
                    item_count=2,
                    completed_item_count=1,
                    cleaned_item_count=1,
                ),
            ]
        )
        await session.flush()

        session.add(
            KnowledgeDocumentUploadArchiveEvent(
                batch_id=existing_event_batch_id,
                operation_id=None,
                actor_user_id=None,
                event_type=KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
                details={
                    "archive_key": f"knowledge-upload-archives/{existing_event_batch_id.hex}"
                },
            )
        )
        await session.commit()

    async with session_factory() as session, session.begin():
        inserted_first = await backfill_missing_batch_prepared_events(session)
        assert inserted_first >= 1

    async with session_factory() as session, session.begin():
        inserted_second = await backfill_missing_batch_prepared_events(session)
        assert inserted_second == 0

    async with session_factory() as session:
        missing_events = list(
            (
                await session.scalars(
                    select(KnowledgeDocumentUploadArchiveEvent).where(
                        KnowledgeDocumentUploadArchiveEvent.batch_id
                        == missing_event_batch_id,
                        KnowledgeDocumentUploadArchiveEvent.event_type
                        == KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
                    )
                )
            ).all()
        )
        existing_events = list(
            (
                await session.scalars(
                    select(KnowledgeDocumentUploadArchiveEvent).where(
                        KnowledgeDocumentUploadArchiveEvent.batch_id
                        == existing_event_batch_id,
                        KnowledgeDocumentUploadArchiveEvent.event_type
                        == KnowledgeDocumentUploadArchiveEventType.BATCH_PREPARED.value,
                    )
                )
            ).all()
        )

    assert len(missing_events) == 1
    assert missing_events[0].details is not None
    assert missing_events[0].details["backfilled"] is True
    assert len(existing_events) == 1
    assert "backfilled" not in (existing_events[0].details or {})
