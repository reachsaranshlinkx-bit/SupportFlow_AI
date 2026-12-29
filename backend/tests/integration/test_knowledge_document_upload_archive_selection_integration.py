"""PostgreSQL integration tests for upload archive candidate selection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
)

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
    KnowledgeDocumentUploadArchiveItem,
)
from app.models.workspace import Workspace
from app.services.knowledge_document_upload_archive import (
    UploadArchiveSelectionConfig,
    preview_upload_archive_candidates,
)

pytestmark = pytest.mark.integration


async def _seed_workspace_and_kb(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    suffix: str,
) -> tuple[UUID, UUID]:
    async with session_factory() as session:
        workspace = Workspace(
            name=f"Archive Test Workspace {suffix}",
            slug=f"archive-test-ws-{suffix}",
        )
        session.add(workspace)
        await session.flush()

        knowledge_base = KnowledgeBase(
            workspace_id=workspace.id,
            name=f"Archive Test KB {suffix}",
            slug=f"archive-test-kb-{suffix}",
        )
        session.add(knowledge_base)
        await session.commit()

        return workspace.id, knowledge_base.id


async def _cleanup_workspace(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id,
) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(KnowledgeDocumentUploadOperation).where(
                KnowledgeDocumentUploadOperation.workspace_id == workspace_id
            )
        )
        await session.execute(delete(Workspace).where(Workspace.id == workspace_id))
        await session.commit()


async def _add_document_version(
    session: AsyncSession,
    *,
    workspace_id,
    knowledge_base_id,
    suffix: str,
    storage_key: str,
    sha256: str = "a" * 64,
):
    document = KnowledgeDocument(
        workspace_id=workspace_id,
        knowledge_base_id=knowledge_base_id,
        display_id=f"DOC-ARCH-{suffix[:8].upper()}",
        title=f"Archive Test Document {suffix}",
        slug=f"archive-test-doc-{suffix}",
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
        source_file_sha256=sha256,
        processing_status=KnowledgeProcessingStatus.PENDING,
    )
    session.add(version)
    await session.flush()

    document.current_version_id = version.id
    await session.flush()

    return document, version


def _make_operation(
    *,
    operation_id,
    workspace_id,
    knowledge_base_id,
    status: KnowledgeDocumentUploadOperationStatus,
    storage_key: str,
    resolved_at: datetime | None = None,
    document_id=None,
    version_id=None,
    sha256: str | None = None,
) -> KnowledgeDocumentUploadOperation:
    completed_at = (
        resolved_at
        if status == KnowledgeDocumentUploadOperationStatus.COMPLETED
        else None
    )
    cleaned_at = (
        resolved_at
        if status == KnowledgeDocumentUploadOperationStatus.CLEANED
        else None
    )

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
        source_file_sha256=sha256,
        status=status,
        completed_at=completed_at,
        cleaned_at=cleaned_at,
        created_at=resolved_at or datetime(2026, 1, 1, tzinfo=UTC),
        updated_at=resolved_at or datetime(2026, 1, 1, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_selects_only_old_resolved_consistent_operations(
    test_engine: AsyncEngine,
) -> None:
    """Only old COMPLETED/CLEANED records satisfying consistency checks qualify."""

    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    old = now - timedelta(days=90)
    recent = now - timedelta(days=3)

    eligible_completed_id = uuid4()
    eligible_cleaned_id = uuid4()
    recent_completed_id = uuid4()
    mismatched_completed_id = uuid4()
    referenced_cleaned_id = uuid4()

    completed_key = f"knowledge-documents/{eligible_completed_id.hex}"
    recent_key = f"knowledge-documents/{recent_completed_id.hex}"
    mismatch_operation_key = f"knowledge-documents/{mismatched_completed_id.hex}"
    mismatch_version_key = f"knowledge-documents/{uuid4().hex}"
    referenced_cleaned_key = f"knowledge-documents/{referenced_cleaned_id.hex}"

    try:
        async with session_factory() as session:
            completed_doc, completed_version = await _add_document_version(
                session,
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                suffix=f"eligible-{suffix}",
                storage_key=completed_key,
            )

            recent_doc, recent_version = await _add_document_version(
                session,
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                suffix=f"recent-{suffix}",
                storage_key=recent_key,
            )

            mismatch_doc, mismatch_version = await _add_document_version(
                session,
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                suffix=f"mismatch-{suffix}",
                storage_key=mismatch_version_key,
            )

            await _add_document_version(
                session,
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                suffix=f"referenced-cleaned-{suffix}",
                storage_key=referenced_cleaned_key,
            )

            operations = [
                _make_operation(
                    operation_id=eligible_completed_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
                    storage_key=completed_key,
                    resolved_at=old,
                    document_id=completed_doc.id,
                    version_id=completed_version.id,
                    sha256="a" * 64,
                ),
                _make_operation(
                    operation_id=eligible_cleaned_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                    storage_key=f"knowledge-documents/{eligible_cleaned_id.hex}",
                    resolved_at=old,
                ),
                _make_operation(
                    operation_id=recent_completed_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
                    storage_key=recent_key,
                    resolved_at=recent,
                    document_id=recent_doc.id,
                    version_id=recent_version.id,
                    sha256="a" * 64,
                ),
                _make_operation(
                    operation_id=mismatched_completed_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.COMPLETED,
                    storage_key=mismatch_operation_key,
                    resolved_at=old,
                    document_id=mismatch_doc.id,
                    version_id=mismatch_version.id,
                    sha256="a" * 64,
                ),
                _make_operation(
                    operation_id=referenced_cleaned_id,
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                    storage_key=referenced_cleaned_key,
                    resolved_at=old,
                ),
                _make_operation(
                    operation_id=uuid4(),
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.PREPARED,
                    storage_key=f"knowledge-documents/{uuid4().hex}",
                ),
                _make_operation(
                    operation_id=uuid4(),
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.STORED,
                    storage_key=f"knowledge-documents/{uuid4().hex}",
                    sha256="b" * 64,
                ),
                _make_operation(
                    operation_id=uuid4(),
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING,
                    storage_key=f"knowledge-documents/{uuid4().hex}",
                ),
                _make_operation(
                    operation_id=uuid4(),
                    workspace_id=workspace_id,
                    knowledge_base_id=knowledge_base_id,
                    status=KnowledgeDocumentUploadOperationStatus.MANUAL_REVIEW,
                    storage_key=f"knowledge-documents/{uuid4().hex}",
                ),
            ]

            session.add_all(operations)
            await session.commit()

        preview = await preview_upload_archive_candidates(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
                batch_size=100,
            ),
            now=lambda: now,
        )

        candidate_ids = {item.operation_id for item in preview.items}

        assert preview.enabled is True
        assert preview.returned_count == 2
        assert preview.completed_count == 1
        assert preview.cleaned_count == 1
        assert preview.has_more is False

        assert candidate_ids == {
            eligible_completed_id,
            eligible_cleaned_id,
        }

        assert all(item.age_days >= 30 for item in preview.items)

        # Verify the preview did not modify source operations.
        async with session_factory() as session:
            for operation in operations:
                persisted = await session.get(
                    KnowledgeDocumentUploadOperation,
                    operation.id,
                )
                assert persisted is not None
                assert persisted.status == operation.status
                assert persisted.attempt_count == operation.attempt_count
                assert persisted.recovery_lease_token is None

    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_selection_respects_batch_limit_and_oldest_first(
    test_engine: AsyncEngine,
) -> None:
    """The selector returns only the oldest bounded set and reports more rows."""

    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

    resolved_dates = [
        now - timedelta(days=90),
        now - timedelta(days=80),
        now - timedelta(days=70),
    ]

    operation_ids = [uuid4() for _ in resolved_dates]

    try:
        async with session_factory() as session:
            session.add_all(
                [
                    _make_operation(
                        operation_id=operation_id,
                        workspace_id=workspace_id,
                        knowledge_base_id=knowledge_base_id,
                        status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                        storage_key=f"knowledge-documents/{operation_id.hex}",
                        resolved_at=resolved_at,
                    )
                    for operation_id, resolved_at in zip(
                        operation_ids,
                        resolved_dates,
                        strict=True,
                    )
                ]
            )
            await session.commit()

        preview = await preview_upload_archive_candidates(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
                batch_size=2,
            ),
            now=lambda: now,
        )

        assert preview.returned_count == 2
        assert preview.cleaned_count == 2
        assert preview.completed_count == 0
        assert preview.has_more is True

        assert [item.operation_id for item in preview.items] == operation_ids[:2]

    finally:
        await _cleanup_workspace(session_factory, workspace_id)


@pytest.mark.asyncio
async def test_already_archived_operation_is_not_selected_again(
    test_engine: AsyncEngine,
) -> None:
    """An operation with an existing archive snapshot must not be selected twice."""

    session_factory = async_sessionmaker(
        bind=test_engine,
        expire_on_commit=False,
    )
    suffix = uuid4().hex[:12]

    workspace_id, knowledge_base_id = await _seed_workspace_and_kb(
        session_factory,
        suffix=suffix,
    )

    now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    operation_id = uuid4()
    archive_batch_id = uuid4()

    batch = KnowledgeDocumentUploadArchiveBatch(
        id=archive_batch_id,
        status=KnowledgeDocumentUploadArchiveBatchStatus.PREPARED.value,
        archive_key=f"archive-tests/{uuid4().hex}.jsonl",
        item_count=1,
        completed_item_count=0,
        cleaned_item_count=1,
    )

    try:
        async with session_factory() as session:
            operation = _make_operation(
                operation_id=operation_id,
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                status=KnowledgeDocumentUploadOperationStatus.CLEANED,
                storage_key=f"knowledge-documents/{operation_id.hex}",
                resolved_at=now - timedelta(days=90),
            )

            session.add_all([batch, operation])
            await session.flush()

            session.add(
                KnowledgeDocumentUploadArchiveItem(
                    batch_id=batch.id,
                    operation_id=operation_id,
                    snapshot={
                        "operation_id": str(operation_id),
                        "status": "cleaned",
                    },
                    snapshot_sha256="a" * 64,
                )
            )
            await session.commit()

        preview = await preview_upload_archive_candidates(
            session_factory=session_factory,
            config=UploadArchiveSelectionConfig(
                enabled=True,
                retention_days=30,
                batch_size=10,
            ),
            now=lambda: now,
        )

        assert preview.returned_count == 0
        assert preview.items == ()

    finally:
        async with session_factory() as session:
            await session.execute(
                delete(KnowledgeDocumentUploadArchiveItem).where(
                    KnowledgeDocumentUploadArchiveItem.batch_id == archive_batch_id
                )
            )
            await session.execute(
                delete(KnowledgeDocumentUploadArchiveBatch).where(
                    KnowledgeDocumentUploadArchiveBatch.id == archive_batch_id
                )
            )
            await session.commit()

        await _cleanup_workspace(session_factory, workspace_id)
