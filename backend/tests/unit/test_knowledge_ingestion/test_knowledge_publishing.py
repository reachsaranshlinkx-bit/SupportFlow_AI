"""Unit tests for M2 Batch 6C-2 transactional publishing service."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.models.knowledge import (
    KnowledgeDocument,
    KnowledgeDocumentPublicationEvent,
    KnowledgeDocumentPublicationEventType,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.services.knowledge_publishing import (
    InvalidPublishingTransitionError,
    PublishingConflictError,
    PublishingTargetNotFoundError,
    archive_knowledge_document,
    publish_knowledge_document,
    return_knowledge_document_to_draft,
    unpublish_knowledge_document,
)


def _make_doc(
    *,
    status: KnowledgeDocumentStatus = KnowledgeDocumentStatus.DRAFT,
    current_version_id: Any = None,
    published_version_id: Any = None,
    revision: int = 1,
) -> KnowledgeDocument:
    doc = KnowledgeDocument(
        id=uuid4(),
        workspace_id=uuid4(),
        knowledge_base_id=uuid4(),
        display_id="DOC-1",
        title="Doc",
        slug="doc-1",
        category="general",
        status=status,
        current_version_id=current_version_id,
        published_version_id=published_version_id,
        revision=revision,
    )
    return doc


def _make_ver(
    doc: KnowledgeDocument,
    *,
    processing_status: KnowledgeProcessingStatus = KnowledgeProcessingStatus.INDEXED,
) -> KnowledgeDocumentVersion:
    return KnowledgeDocumentVersion(
        id=uuid4(),
        workspace_id=doc.workspace_id,
        document_id=doc.id,
        version_number=1,
        version_label="v1",
        storage_key="k/1",
        original_filename="a.txt",
        mime_type="text/plain",
        size_bytes=10,
        source_file_sha256="a" * 64,
        processing_status=processing_status,
        extracted_text="text",
        extracted_text_sha256="b" * 64,
    )


def _make_session_factory(
    *,
    kb_exists: bool = True,
    doc: KnowledgeDocument | None = None,
    ver: KnowledgeDocumentVersion | None = None,
    now_ts: datetime | None = None,
) -> tuple[Any, AsyncMock]:
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()

    @asynccontextmanager
    async def _begin():
        yield

    session.begin = MagicMock(return_value=_begin())
    scalar_values: list[Any] = [uuid4() if kb_exists else None]
    if kb_exists:
        scalar_values.append(doc)
        if ver is not None:
            scalar_values.append(ver)
        if now_ts is not None:
            scalar_values.append(now_ts)
    session.scalar = AsyncMock(side_effect=scalar_values)

    @asynccontextmanager
    async def _factory():
        yield session

    return _factory, session


@pytest.mark.asyncio
async def test_publish_draft_document_sets_pinned_version_and_audit_event() -> None:
    doc = _make_doc(status=KnowledgeDocumentStatus.DRAFT, revision=1)
    ver = _make_ver(doc, processing_status=KnowledgeProcessingStatus.INDEXED)
    doc.current_version_id = ver.id
    now_ts = datetime.now(UTC)

    sf, session = _make_session_factory(doc=doc, ver=ver, now_ts=now_ts)
    actor_id = uuid4()

    res = await publish_knowledge_document(
        session_factory=sf,
        workspace_id=doc.workspace_id,
        knowledge_base_id=doc.knowledge_base_id,
        document_id=doc.id,
        actor_user_id=actor_id,
        expected_version_id=ver.id,
        expected_revision=1,
    )

    assert res.status == "published"
    assert res.published_version_id == ver.id
    assert res.revision == 2
    assert res.idempotent is False
    assert doc.published_at == now_ts
    assert doc.published_by_user_id == actor_id
    added_event = session.add.call_args.args[0]
    assert isinstance(added_event, KnowledgeDocumentPublicationEvent)
    assert (
        added_event.event_type == KnowledgeDocumentPublicationEventType.PUBLISHED.value
    )
    assert added_event.version_id == ver.id


@pytest.mark.asyncio
async def test_publish_rejects_non_indexed_or_stale_version_or_revision() -> None:
    doc = _make_doc(status=KnowledgeDocumentStatus.DRAFT, revision=2)
    ver = _make_ver(doc, processing_status=KnowledgeProcessingStatus.PENDING)
    doc.current_version_id = ver.id

    # Stale revision
    sf_rev, _ = _make_session_factory(doc=doc)
    with pytest.raises(PublishingConflictError):
        await publish_knowledge_document(
            session_factory=sf_rev,
            workspace_id=doc.workspace_id,
            knowledge_base_id=doc.knowledge_base_id,
            document_id=doc.id,
            actor_user_id=uuid4(),
            expected_version_id=ver.id,
            expected_revision=1,
        )

    # Stale version
    sf_ver, _ = _make_session_factory(doc=doc)
    with pytest.raises(PublishingConflictError):
        await publish_knowledge_document(
            session_factory=sf_ver,
            workspace_id=doc.workspace_id,
            knowledge_base_id=doc.knowledge_base_id,
            document_id=doc.id,
            actor_user_id=uuid4(),
            expected_version_id=uuid4(),
            expected_revision=2,
        )

    # Non-indexed version
    sf_idx, _ = _make_session_factory(doc=doc, ver=ver)
    with pytest.raises(PublishingConflictError):
        await publish_knowledge_document(
            session_factory=sf_idx,
            workspace_id=doc.workspace_id,
            knowledge_base_id=doc.knowledge_base_id,
            document_id=doc.id,
            actor_user_id=uuid4(),
            expected_version_id=ver.id,
            expected_revision=2,
        )


@pytest.mark.asyncio
async def test_publish_idempotent_does_not_create_duplicate_event() -> None:
    ver_id = uuid4()
    doc = _make_doc(
        status=KnowledgeDocumentStatus.PUBLISHED,
        current_version_id=ver_id,
        published_version_id=ver_id,
        revision=3,
    )
    sf, session = _make_session_factory(doc=doc)

    res = await publish_knowledge_document(
        session_factory=sf,
        workspace_id=doc.workspace_id,
        knowledge_base_id=doc.knowledge_base_id,
        document_id=doc.id,
        actor_user_id=uuid4(),
        expected_version_id=ver_id,
        expected_revision=3,
    )

    assert res.idempotent is True
    assert res.revision == 3
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_unpublish_archive_and_return_to_draft_transitions() -> None:
    ver_id = uuid4()
    doc_pub = _make_doc(
        status=KnowledgeDocumentStatus.PUBLISHED,
        current_version_id=ver_id,
        published_version_id=ver_id,
        revision=2,
    )
    sf_unpub, sess_unpub = _make_session_factory(doc=doc_pub)
    res_unpub = await unpublish_knowledge_document(
        session_factory=sf_unpub,
        workspace_id=doc_pub.workspace_id,
        knowledge_base_id=doc_pub.knowledge_base_id,
        document_id=doc_pub.id,
        actor_user_id=uuid4(),
        expected_revision=2,
    )
    assert res_unpub.status == "draft"
    assert res_unpub.published_version_id is None
    assert (
        sess_unpub.add.call_args.args[0].event_type
        == KnowledgeDocumentPublicationEventType.UNPUBLISHED.value
    )

    doc_rev = _make_doc(
        status=KnowledgeDocumentStatus.UNDER_REVIEW,
        current_version_id=ver_id,
        revision=1,
    )
    sf_ret, sess_ret = _make_session_factory(doc=doc_rev)
    res_ret = await return_knowledge_document_to_draft(
        session_factory=sf_ret,
        workspace_id=doc_rev.workspace_id,
        knowledge_base_id=doc_rev.knowledge_base_id,
        document_id=doc_rev.id,
        actor_user_id=uuid4(),
        expected_revision=1,
    )
    assert res_ret.status == "draft"
    assert (
        sess_ret.add.call_args.args[0].event_type
        == KnowledgeDocumentPublicationEventType.RETURNED_TO_DRAFT.value
    )

    doc_arch = _make_doc(status=KnowledgeDocumentStatus.ARCHIVED, revision=4)
    sf_arch, _ = _make_session_factory(doc=doc_arch)
    with pytest.raises(InvalidPublishingTransitionError):
        await publish_knowledge_document(
            session_factory=sf_arch,
            workspace_id=doc_arch.workspace_id,
            knowledge_base_id=doc_arch.knowledge_base_id,
            document_id=doc_arch.id,
            actor_user_id=uuid4(),
            expected_version_id=ver_id,
            expected_revision=4,
        )

    sf_missing, _ = _make_session_factory(kb_exists=False)
    with pytest.raises(PublishingTargetNotFoundError):
        await archive_knowledge_document(
            session_factory=sf_missing,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            document_id=uuid4(),
            actor_user_id=uuid4(),
            expected_revision=1,
        )


@pytest.mark.asyncio
async def test_publish_under_review_to_published() -> None:
    doc = _make_doc(status=KnowledgeDocumentStatus.UNDER_REVIEW, revision=2)
    ver = _make_ver(doc, processing_status=KnowledgeProcessingStatus.INDEXED)
    doc.current_version_id = ver.id
    now_ts = datetime.now(UTC)

    sf, session = _make_session_factory(doc=doc, ver=ver, now_ts=now_ts)
    actor_id = uuid4()

    res = await publish_knowledge_document(
        session_factory=sf,
        workspace_id=doc.workspace_id,
        knowledge_base_id=doc.knowledge_base_id,
        document_id=doc.id,
        actor_user_id=actor_id,
        expected_version_id=ver.id,
        expected_revision=2,
    )

    assert res.status == "published"
    assert res.published_version_id == ver.id
    assert res.revision == 3
    assert doc.published_at == now_ts
    assert doc.published_by_user_id == actor_id
    added_event = session.add.call_args.args[0]
    assert (
        added_event.event_type == KnowledgeDocumentPublicationEventType.PUBLISHED.value
    )
    assert added_event.previous_status == KnowledgeDocumentStatus.UNDER_REVIEW.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "start_status",
    [
        KnowledgeDocumentStatus.DRAFT,
        KnowledgeDocumentStatus.UNDER_REVIEW,
        KnowledgeDocumentStatus.PUBLISHED,
    ],
)
async def test_archive_transitions_clear_publication_metadata(
    start_status: KnowledgeDocumentStatus,
) -> None:
    ver_id = uuid4()
    doc = _make_doc(
        status=start_status,
        current_version_id=ver_id,
        published_version_id=(
            ver_id if start_status == KnowledgeDocumentStatus.PUBLISHED else None
        ),
        revision=1,
    )
    sf, session = _make_session_factory(doc=doc)

    res = await archive_knowledge_document(
        session_factory=sf,
        workspace_id=doc.workspace_id,
        knowledge_base_id=doc.knowledge_base_id,
        document_id=doc.id,
        actor_user_id=uuid4(),
        expected_revision=1,
    )

    assert res.status == "archived"
    assert res.published_version_id is None
    assert doc.published_at is None
    assert doc.published_by_user_id is None
    assert res.revision == 2
    added_event = session.add.call_args.args[0]
    assert (
        added_event.event_type == KnowledgeDocumentPublicationEventType.ARCHIVED.value
    )
    assert added_event.previous_status == start_status.value


@pytest.mark.asyncio
async def test_idempotent_publish_with_stale_revision_raises_conflict() -> None:
    ver_id = uuid4()
    doc = _make_doc(
        status=KnowledgeDocumentStatus.PUBLISHED,
        current_version_id=ver_id,
        published_version_id=ver_id,
        revision=3,
    )
    sf, _ = _make_session_factory(doc=doc)

    with pytest.raises(PublishingConflictError):
        await publish_knowledge_document(
            session_factory=sf,
            workspace_id=doc.workspace_id,
            knowledge_base_id=doc.knowledge_base_id,
            document_id=doc.id,
            actor_user_id=uuid4(),
            expected_version_id=ver_id,
            expected_revision=2,
        )
