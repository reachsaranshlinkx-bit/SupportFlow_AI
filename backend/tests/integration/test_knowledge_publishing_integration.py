"""PostgreSQL integration tests for Batch 6C-2 publishing transactions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentPublicationEvent,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.services.knowledge_publishing import (
    PublishingConflictError,
    publish_knowledge_document,
    unpublish_knowledge_document,
)
from tests.db_utils import get_validated_test_database_url

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    database_url = get_validated_test_database_url(
        "SUPPORTFLOW_MIGRATION_DATABASE_URL",
        expected_db="supportflow_migration_test",
    )
    engine = create_async_engine(database_url, echo=False, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.connect() as conn:
            db_name = await conn.scalar(text("SELECT current_database()"))
            assert db_name == "supportflow_migration_test", (
                f"Expected supportflow_migration_test, got {db_name!r}"
            )
            revisions = (
                (await conn.execute(text("SELECT version_num FROM alembic_version")))
                .scalars()
                .all()
            )
            assert revisions == ["c3e8a1b4d9f2"], (
                f"Expected alembic_version ['c3e8a1b4d9f2'], got {revisions!r}"
            )
        yield factory
    finally:
        await engine.dispose()


async def _seed_draft_doc(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    user_id = uuid4()
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()

    async with pg_session_factory() as session:
        user = User(
            id=user_id,
            email=f"pub-txn-{user_id}@example.com",
            hashed_password="x",
            full_name="Pub Txn User",
            is_active=True,
            is_verified=True,
        )
        ws = Workspace(id=ws_id, name="Pub Txn WS", slug=f"pub-txn-ws-{ws_id}")
        kb = KnowledgeBase(
            id=kb_id, workspace_id=ws_id, name="Pub Txn KB", slug=f"pub-txn-kb-{kb_id}"
        )
        doc = KnowledgeDocument(
            id=doc_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="TXN-1",
            title="Txn Doc",
            slug=f"txn-doc-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        session.add_all([user, ws, kb, doc])
        await session.flush()

        ver = KnowledgeDocumentVersion(
            id=ver_id,
            workspace_id=ws_id,
            document_id=doc_id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{ver_id}",
            original_filename="txn.txt",
            mime_type="text/plain",
            size_bytes=10,
            source_file_sha256="a" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="text",
            extracted_text_sha256="b" * 64,
        )
        session.add(ver)
        await session.flush()
        doc.current_version_id = ver_id
        await session.commit()

    return user_id, ws_id, kb_id, doc_id, ver_id


async def _cleanup_seeded(
    pg_session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: UUID,
    ws_id: UUID,
    kb_id: UUID,
    doc_id: UUID,
    ver_id: UUID,
) -> None:
    """Clean up mutable test records; append-only audit-event snapshots intentionally remain."""
    async with pg_session_factory() as session:
        doc = await session.get(KnowledgeDocument, doc_id)
        if doc is not None:
            doc.published_version_id = None
            doc.current_version_id = None
            doc.published_at = None
            doc.published_by_user_id = None
            doc.status = KnowledgeDocumentStatus.ARCHIVED
            await session.flush()
        await session.execute(
            delete(KnowledgeDocumentVersion).where(
                KnowledgeDocumentVersion.id == ver_id
            )
        )
        await session.execute(
            delete(KnowledgeDocument).where(KnowledgeDocument.id == doc_id)
        )
        await session.execute(delete(KnowledgeBase).where(KnowledgeBase.id == kb_id))
        await session.execute(delete(Workspace).where(Workspace.id == ws_id))
        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()


@pytest.mark.asyncio
async def test_atomic_publish_and_unpublish_persistence(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, ws_id, kb_id, doc_id, ver_id = await _seed_draft_doc(pg_session_factory)
    actor_id = user_id

    try:
        res_pub = await publish_knowledge_document(
            session_factory=pg_session_factory,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            document_id=doc_id,
            actor_user_id=actor_id,
            expected_version_id=ver_id,
            expected_revision=1,
        )
        assert res_pub.status == "published"
        assert res_pub.revision == 2

        res_unpub = await unpublish_knowledge_document(
            session_factory=pg_session_factory,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            document_id=doc_id,
            actor_user_id=actor_id,
            expected_revision=2,
        )
        assert res_unpub.status == "draft"
        assert res_unpub.revision == 3

        async with pg_session_factory() as session:
            events = (
                await session.scalars(
                    select(KnowledgeDocumentPublicationEvent)
                    .where(KnowledgeDocumentPublicationEvent.document_id == doc_id)
                    .order_by(KnowledgeDocumentPublicationEvent.created_at.asc())
                )
            ).all()

            assert [e.event_type for e in events] == ["published", "unpublished"]

            doc = await session.get(KnowledgeDocument, doc_id)

            assert doc is not None
            assert doc.status == KnowledgeDocumentStatus.DRAFT
            assert doc.current_version_id == ver_id
            assert doc.published_version_id is None
            assert doc.published_at is None
            assert doc.published_by_user_id is None
            assert doc.revision == 3
    finally:
        await _cleanup_seeded(
            pg_session_factory,
            user_id=user_id,
            ws_id=ws_id,
            kb_id=kb_id,
            doc_id=doc_id,
            ver_id=ver_id,
        )


@pytest.mark.asyncio
async def test_audit_insert_failure_rolls_back_document_state(
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.knowledge_publishing as kp

    user_id, ws_id, kb_id, doc_id, ver_id = await _seed_draft_doc(pg_session_factory)

    class _FailingEvent(KnowledgeDocumentPublicationEvent):
        def __init__(self, **kwargs: object) -> None:
            kwargs["event_type"] = "invalid_event_type"
            super().__init__(**kwargs)

    monkeypatch.setattr(kp, "KnowledgeDocumentPublicationEvent", _FailingEvent)

    try:
        with pytest.raises(IntegrityError) as exc_info:
            await publish_knowledge_document(
                session_factory=pg_session_factory,
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                document_id=doc_id,
                actor_user_id=user_id,
                expected_version_id=ver_id,
                expected_revision=1,
            )
        error_text = str(exc_info.value)
        assert "violates check constraint" in error_text
        assert "invalid_event_type" in error_text

        async with pg_session_factory() as session:
            doc = await session.get(KnowledgeDocument, doc_id)
            assert doc is not None
            assert doc.status == KnowledgeDocumentStatus.DRAFT
            assert doc.published_version_id is None
            assert doc.published_at is None
            assert doc.published_by_user_id is None
            assert doc.revision == 1
            events = (
                await session.scalars(
                    select(KnowledgeDocumentPublicationEvent).where(
                        KnowledgeDocumentPublicationEvent.document_id == doc_id
                    )
                )
            ).all()
            assert events == []
    finally:
        await _cleanup_seeded(
            pg_session_factory,
            user_id=user_id,
            ws_id=ws_id,
            kb_id=kb_id,
            doc_id=doc_id,
            ver_id=ver_id,
        )


@pytest.mark.asyncio
async def test_concurrent_publish_allows_only_one_transition(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, ws_id, kb_id, doc_id, ver_id = await _seed_draft_doc(pg_session_factory)

    try:
        results = await asyncio.gather(
            publish_knowledge_document(
                session_factory=pg_session_factory,
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                document_id=doc_id,
                actor_user_id=user_id,
                expected_version_id=ver_id,
                expected_revision=1,
            ),
            publish_knowledge_document(
                session_factory=pg_session_factory,
                workspace_id=ws_id,
                knowledge_base_id=kb_id,
                document_id=doc_id,
                actor_user_id=user_id,
                expected_version_id=ver_id,
                expected_revision=1,
            ),
            return_exceptions=True,
        )

        successes = [r for r in results if not isinstance(r, BaseException)]

        conflicts = [r for r in results if isinstance(r, PublishingConflictError)]

        unexpected_errors = [
            r
            for r in results
            if isinstance(r, BaseException)
            and not isinstance(r, PublishingConflictError)
        ]

        assert not unexpected_errors, f"Unexpected errors: {unexpected_errors!r}"
        assert len(successes) == 1
        assert successes[0].status == "published"
        assert successes[0].revision == 2
        assert len(conflicts) == 1

        async with pg_session_factory() as session:
            doc = await session.get(KnowledgeDocument, doc_id)

            assert doc is not None
            assert doc.status == KnowledgeDocumentStatus.PUBLISHED
            assert doc.current_version_id == ver_id
            assert doc.published_version_id == ver_id
            assert doc.published_at is not None
            assert doc.published_by_user_id == user_id
            assert doc.revision == 2

            events = (
                await session.scalars(
                    select(KnowledgeDocumentPublicationEvent).where(
                        KnowledgeDocumentPublicationEvent.document_id == doc_id
                    )
                )
            ).all()

            assert len(events) == 1
            assert events[0].event_type == "published"
    finally:
        await _cleanup_seeded(
            pg_session_factory,
            user_id=user_id,
            ws_id=ws_id,
            kb_id=kb_id,
            doc_id=doc_id,
            ver_id=ver_id,
        )
