"""PostgreSQL integration tests for Batch 6A semantic retrieval and read APIs."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_user
from app.api.knowledge_documents import router as knowledge_documents_router
from app.core.permissions import WorkspaceRole
from app.db.session import get_db_session
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.models.membership import MembershipStatus, WorkspaceMembership
from app.models.user import User
from app.models.workspace import Workspace
from app.services.knowledge_retrieval import search_knowledge_base
from tests.db_utils import get_validated_test_database_url

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    database_url = get_validated_test_database_url(
        "SUPPORTFLOW_MIGRATION_DATABASE_URL",
        expected_db="supportflow_migration_test",
    )

    engine = create_async_engine(
        database_url,
        echo=False,
        poolclass=NullPool,
    )

    try:
        async with engine.connect() as connection:
            db_name = await connection.scalar(text("SELECT current_database()"))
            assert db_name == "supportflow_migration_test", (
                f"Expected supportflow_migration_test, got {db_name!r}"
            )

            revisions = (
                (
                    await connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    )
                )
                .scalars()
                .all()
            )

            assert revisions == ["c3e8a1b4d9f2"], (
                f"Expected Alembic revision ['c3e8a1b4d9f2'], got {revisions!r}"
            )

            await connection.rollback()
            outer_transaction = await connection.begin()

            factory = async_sessionmaker(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )

            try:
                yield factory
            finally:
                if outer_transaction.is_active:
                    await outer_transaction.rollback()

    finally:
        await engine.dispose()


@dataclass
class _DeterministicEmbeddingProvider:
    model: str = "text-embedding-3-small"
    dimensions: int = 1536

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vec = [0.0] * self.dimensions
        vec[0] = 1.0
        return [vec for _ in texts]


def _unit_vec(v0: float, v1: float, dims: int = 1536) -> list[float]:
    vec = [0.0] * dims
    vec[0] = v0
    vec[1] = v1
    return vec


@pytest.mark.asyncio
async def test_search_knowledge_base_postgres_filtering_and_ranking(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = uuid4()
    ws_a_id = uuid4()
    ws_b_id = uuid4()
    kb_a_id = uuid4()
    kb_other_id = uuid4()

    async with pg_session_factory() as session:
        user = User(
            id=user_id,
            email=f"rag-test-{user_id}@example.com",
            hashed_password="hashed-password",
            full_name="RAG Tester",
            is_active=True,
        )
        ws_a = Workspace(id=ws_a_id, name="Workspace A", slug=f"ws-a-{ws_a_id}")
        ws_b = Workspace(id=ws_b_id, name="Workspace B", slug=f"ws-b-{ws_b_id}")
        kb_a = KnowledgeBase(
            id=kb_a_id, workspace_id=ws_a_id, name="KB A", slug=f"kb-a-{kb_a_id}"
        )
        kb_other = KnowledgeBase(
            id=kb_other_id,
            workspace_id=ws_a_id,
            name="KB Other",
            slug=f"kb-other-{kb_other_id}",
        )
        session.add_all([user, ws_a, ws_b, kb_a, kb_other])
        await session.flush()

        # Published + indexed + current version -> high similarity
        doc_high = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="DOC-1",
            title="High Match",
            slug=f"high-match-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        # Published + indexed + current version -> lower similarity
        doc_low = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="DOC-2",
            title="Low Match",
            slug=f"low-match-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        # Draft document -> must be excluded
        doc_draft = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="DOC-3",
            title="Draft Doc",
            slug=f"draft-doc-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        # Wrong KB -> must be excluded
        doc_wrong_kb = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_other_id,
            display_id="DOC-4",
            title="Wrong KB Doc",
            slug=f"wrong-kb-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        session.add_all([doc_high, doc_low, doc_draft, doc_wrong_kb])
        await session.flush()

        ver_high = KnowledgeDocumentVersion(
            id=uuid4(),
            workspace_id=ws_a_id,
            document_id=doc_high.id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{uuid4()}",
            original_filename="high.txt",
            mime_type="text/plain",
            size_bytes=10,
            source_file_sha256="a" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="sample text",
            extracted_text_sha256="e" * 64,
        )
        ver_low = KnowledgeDocumentVersion(
            id=uuid4(),
            workspace_id=ws_a_id,
            document_id=doc_low.id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{uuid4()}",
            original_filename="low.txt",
            mime_type="text/plain",
            size_bytes=10,
            source_file_sha256="b" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="sample text",
            extracted_text_sha256="e" * 64,
        )
        ver_draft = KnowledgeDocumentVersion(
            id=uuid4(),
            workspace_id=ws_a_id,
            document_id=doc_draft.id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{uuid4()}",
            original_filename="draft.txt",
            mime_type="text/plain",
            size_bytes=10,
            source_file_sha256="c" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="sample text",
            extracted_text_sha256="e" * 64,
        )
        ver_wrong_kb = KnowledgeDocumentVersion(
            id=uuid4(),
            workspace_id=ws_a_id,
            document_id=doc_wrong_kb.id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{uuid4()}",
            original_filename="wrong.txt",
            mime_type="text/plain",
            size_bytes=10,
            source_file_sha256="d" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="sample text",
            extracted_text_sha256="e" * 64,
        )
        session.add_all([ver_high, ver_low, ver_draft, ver_wrong_kb])
        await session.flush()

        doc_high.current_version_id = ver_high.id
        doc_high.published_version_id = ver_high.id
        doc_high.status = KnowledgeDocumentStatus.PUBLISHED
        doc_low.current_version_id = ver_low.id
        doc_low.published_version_id = ver_low.id
        doc_low.status = KnowledgeDocumentStatus.PUBLISHED
        doc_draft.current_version_id = ver_draft.id
        doc_wrong_kb.current_version_id = ver_wrong_kb.id
        doc_wrong_kb.published_version_id = ver_wrong_kb.id
        doc_wrong_kb.status = KnowledgeDocumentStatus.PUBLISHED

        session.add_all(
            [
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_high.id,
                    version_id=ver_high.id,
                    chunk_index=0,
                    content="Exact match content",
                    token_count=3,
                    char_length=19,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_low.id,
                    version_id=ver_low.id,
                    chunk_index=0,
                    content="Partial match content",
                    token_count=3,
                    char_length=21,
                    embedding=_unit_vec(0.6, 0.8),
                    embedding_model="text-embedding-3-small",
                ),
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_draft.id,
                    version_id=ver_draft.id,
                    chunk_index=0,
                    content="Draft content",
                    token_count=2,
                    char_length=13,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_wrong_kb.id,
                    version_id=ver_wrong_kb.id,
                    chunk_index=0,
                    content="Wrong KB content",
                    token_count=3,
                    char_length=16,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
            ]
        )
        await session.commit()

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    results = await search_knowledge_base(
        session_factory=_session_factory,
        embedding_provider=_DeterministicEmbeddingProvider(),
        workspace_id=ws_a_id,
        knowledge_base_id=kb_a_id,
        query="exact match",
        top_k=5,
        min_similarity=0.5,
    )

    assert [r.document_title for r in results] == ["High Match", "Low Match"]
    assert results[0].similarity_score == pytest.approx(1.0, abs=1e-6)
    assert results[1].similarity_score == pytest.approx(0.6, abs=1e-6)


@pytest.mark.asyncio
async def test_knowledge_read_and_search_api_authorization(
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.api.knowledge_documents as kd_api

    monkeypatch.setattr(kd_api, "async_session_factory", pg_session_factory)
    viewer_id = uuid4()
    outsider_id = uuid4()
    ws_id = uuid4()
    kb_id = uuid4()

    async with pg_session_factory() as session:
        viewer = User(
            id=viewer_id,
            email=f"viewer-{viewer_id}@example.com",
            hashed_password="x",
            full_name="Viewer",
            is_active=True,
            is_verified=True,
        )
        outsider = User(
            id=outsider_id,
            email=f"outsider-{outsider_id}@example.com",
            hashed_password="x",
            full_name="Outsider",
            is_active=True,
            is_verified=True,
        )
        ws = Workspace(id=ws_id, name="Auth WS", slug=f"auth-ws-{ws_id}")
        kb = KnowledgeBase(
            id=kb_id, workspace_id=ws_id, name="Auth KB", slug=f"auth-kb-{kb_id}"
        )
        session.add_all([viewer, outsider, ws, kb])
        await session.flush()

        session.add(
            WorkspaceMembership(
                workspace_id=ws_id,
                user_id=viewer_id,
                role=WorkspaceRole.VIEWER,
                status=MembershipStatus.ACTIVE,
            )
        )
        await session.commit()

    app = FastAPI()
    app.state.embedding_provider = _DeterministicEmbeddingProvider()
    app.include_router(knowledge_documents_router, prefix="/api/v1/workspaces")

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    active_user = viewer

    def _override_current_user() -> User:
        return active_user

    app.dependency_overrides[get_db_session] = _override_get_db
    app.dependency_overrides[get_current_user] = _override_current_user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res_kbs = await client.get(f"/api/v1/workspaces/{ws_id}/knowledge-bases")
        assert res_kbs.status_code == 200, res_kbs.text
        assert any(item["id"] == str(kb_id) for item in res_kbs.json()["items"])

        res_search = await client.post(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/search",
            json={"query": "hello"},
        )
        assert res_search.status_code == 200
        assert res_search.json()["citations"] == []

        active_user = outsider
        res_forbidden = await client.get(f"/api/v1/workspaces/{ws_id}/knowledge-bases")
        assert res_forbidden.status_code == 404


@pytest.mark.asyncio
async def test_search_knowledge_base_postgres_exclusions_and_isolation(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = uuid4()
    ws_a_id = uuid4()
    ws_b_id = uuid4()
    kb_a_id = uuid4()
    kb_b_id = uuid4()

    async with pg_session_factory() as session:
        user = User(
            id=user_id,
            email=f"excl-{user_id}@example.com",
            hashed_password="x",
            full_name="Excl Tester",
            is_active=True,
        )
        ws_a = Workspace(id=ws_a_id, name="Excl WS A", slug=f"excl-ws-a-{ws_a_id}")
        ws_b = Workspace(id=ws_b_id, name="Excl WS B", slug=f"excl-ws-b-{ws_b_id}")
        kb_a = KnowledgeBase(
            id=kb_a_id,
            workspace_id=ws_a_id,
            name="Excl KB A",
            slug=f"excl-kb-a-{kb_a_id}",
        )
        kb_b = KnowledgeBase(
            id=kb_b_id,
            workspace_id=ws_b_id,
            name="Excl KB B",
            slug=f"excl-kb-b-{kb_b_id}",
        )
        session.add_all([user, ws_a, ws_b, kb_a, kb_b])
        await session.flush()

        # 1. Valid published + indexed + current version
        doc_valid = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="EX-1",
            title="Valid Doc",
            slug=f"valid-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        # 2. Cross-workspace document in WS B
        doc_other_ws = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_b_id,
            knowledge_base_id=kb_b_id,
            display_id="EX-2",
            title="Other WS Doc",
            slug=f"other-ws-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        # 3. Archived document
        doc_archived = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="EX-3",
            title="Archived Doc",
            slug=f"archived-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.ARCHIVED,
        )
        # 4. Soft-deleted document
        doc_deleted = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="EX-4",
            title="Deleted Doc",
            slug=f"deleted-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
            deleted_at=datetime.now(UTC),
        )
        # 5. Non-indexed version
        doc_pending = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="EX-5",
            title="Pending Doc",
            slug=f"pending-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        # 6. NULL embedding / wrong model
        doc_bad_emb = KnowledgeDocument(
            id=uuid4(),
            workspace_id=ws_a_id,
            knowledge_base_id=kb_a_id,
            display_id="EX-6",
            title="Bad Embedding Doc",
            slug=f"bad-emb-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        session.add_all(
            [
                doc_valid,
                doc_other_ws,
                doc_archived,
                doc_deleted,
                doc_pending,
                doc_bad_emb,
            ]
        )
        await session.flush()

        def _ver(
            ws: Any,
            doc: Any,
            num: int,
            status: KnowledgeProcessingStatus,
        ) -> KnowledgeDocumentVersion:
            return KnowledgeDocumentVersion(
                id=uuid4(),
                workspace_id=ws,
                document_id=doc.id,
                version_number=num,
                version_label=f"v{num}",
                storage_key=f"k/{uuid4()}",
                original_filename=f"f{num}.txt",
                mime_type="text/plain",
                size_bytes=10,
                source_file_sha256="a" * 64,
                processing_status=status,
                extracted_text="text",
                extracted_text_sha256="b" * 64,
            )

        ver_valid_old = _ver(ws_a_id, doc_valid, 1, KnowledgeProcessingStatus.INDEXED)
        ver_valid_cur = _ver(ws_a_id, doc_valid, 2, KnowledgeProcessingStatus.INDEXED)
        ver_other_ws = _ver(ws_b_id, doc_other_ws, 1, KnowledgeProcessingStatus.INDEXED)
        ver_archived = _ver(ws_a_id, doc_archived, 1, KnowledgeProcessingStatus.INDEXED)
        ver_deleted = _ver(ws_a_id, doc_deleted, 1, KnowledgeProcessingStatus.INDEXED)
        ver_pending = _ver(ws_a_id, doc_pending, 1, KnowledgeProcessingStatus.PENDING)
        ver_bad_emb = _ver(ws_a_id, doc_bad_emb, 1, KnowledgeProcessingStatus.INDEXED)

        session.add_all(
            [
                ver_valid_old,
                ver_valid_cur,
                ver_other_ws,
                ver_archived,
                ver_deleted,
                ver_pending,
                ver_bad_emb,
            ]
        )
        await session.flush()

        doc_valid.current_version_id = ver_valid_cur.id
        doc_valid.published_version_id = ver_valid_cur.id
        doc_valid.status = KnowledgeDocumentStatus.PUBLISHED
        doc_other_ws.current_version_id = ver_other_ws.id
        doc_other_ws.published_version_id = ver_other_ws.id
        doc_other_ws.status = KnowledgeDocumentStatus.PUBLISHED
        doc_archived.current_version_id = ver_archived.id
        doc_deleted.current_version_id = ver_deleted.id
        doc_deleted.published_version_id = ver_deleted.id
        doc_deleted.status = KnowledgeDocumentStatus.PUBLISHED
        doc_pending.current_version_id = ver_pending.id
        doc_pending.published_version_id = ver_pending.id
        doc_pending.status = KnowledgeDocumentStatus.PUBLISHED
        doc_bad_emb.current_version_id = ver_bad_emb.id
        doc_bad_emb.published_version_id = ver_bad_emb.id
        doc_bad_emb.status = KnowledgeDocumentStatus.PUBLISHED

        session.add_all(
            [
                # Non-current version chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_valid.id,
                    version_id=ver_valid_old.id,
                    chunk_index=0,
                    content="Old version",
                    token_count=2,
                    char_length=11,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                # Current valid chunk (must be returned)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_valid.id,
                    version_id=ver_valid_cur.id,
                    chunk_index=0,
                    content="Current version",
                    token_count=2,
                    char_length=15,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                # Other workspace chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_b_id,
                    document_id=doc_other_ws.id,
                    version_id=ver_other_ws.id,
                    chunk_index=0,
                    content="Other WS",
                    token_count=2,
                    char_length=8,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                # Archived doc chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_archived.id,
                    version_id=ver_archived.id,
                    chunk_index=0,
                    content="Archived",
                    token_count=1,
                    char_length=8,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                # Soft-deleted doc chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_deleted.id,
                    version_id=ver_deleted.id,
                    chunk_index=0,
                    content="Deleted",
                    token_count=1,
                    char_length=7,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                # Non-indexed version chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_pending.id,
                    version_id=ver_pending.id,
                    chunk_index=0,
                    content="Pending",
                    token_count=1,
                    char_length=7,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-small",
                ),
                # NULL embedding chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_bad_emb.id,
                    version_id=ver_bad_emb.id,
                    chunk_index=0,
                    content="Null emb",
                    token_count=2,
                    char_length=8,
                    embedding=None,
                    embedding_model=None,
                ),
                # Wrong embedding model chunk (must be excluded)
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=ws_a_id,
                    document_id=doc_bad_emb.id,
                    version_id=ver_bad_emb.id,
                    chunk_index=1,
                    content="Wrong model",
                    token_count=2,
                    char_length=11,
                    embedding=_unit_vec(1.0, 0.0),
                    embedding_model="text-embedding-3-large",
                ),
            ]
        )
        await session.commit()

    @asynccontextmanager
    async def _session_factory() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    results = await search_knowledge_base(
        session_factory=_session_factory,
        embedding_provider=_DeterministicEmbeddingProvider(),
        workspace_id=ws_a_id,
        knowledge_base_id=kb_a_id,
        query="current version",
        top_k=10,
        min_similarity=0.5,
    )

    assert len(results) == 1
    assert results[0].document_id == doc_valid.id
    assert results[0].version_id == ver_valid_cur.id
    assert results[0].excerpt == "Current version"


@pytest.mark.asyncio
async def test_knowledge_document_list_and_detail_endpoints(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    viewer_id = uuid4()
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()

    async with pg_session_factory() as session:
        viewer = User(
            id=viewer_id,
            email=f"doc-api-{viewer_id}@example.com",
            hashed_password="x",
            full_name="Doc Viewer",
            is_active=True,
            is_verified=True,
        )
        ws = Workspace(id=ws_id, name="Doc API WS", slug=f"doc-api-ws-{ws_id}")
        kb = KnowledgeBase(
            id=kb_id, workspace_id=ws_id, name="Doc API KB", slug=f"doc-api-kb-{kb_id}"
        )
        doc = KnowledgeDocument(
            id=doc_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="DOC-API-1",
            title="API Doc",
            slug=f"api-doc-{uuid4().hex[:8]}",
            category="general",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        session.add_all([viewer, ws, kb, doc])
        await session.flush()

        session.add(
            WorkspaceMembership(
                workspace_id=ws_id,
                user_id=viewer_id,
                role=WorkspaceRole.VIEWER,
                status=MembershipStatus.ACTIVE,
            )
        )
        await session.commit()

    app = FastAPI()
    app.include_router(knowledge_documents_router, prefix="/api/v1/workspaces")

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: viewer

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res_list = await client.get(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents"
        )
        assert res_list.status_code == 200
        assert res_list.json()["total"] == 1
        assert res_list.json()["items"][0]["id"] == str(doc_id)

        res_detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{doc_id}"
        )
        assert res_detail.status_code == 200
        assert res_detail.json()["id"] == str(doc_id)
        assert res_detail.json()["title"] == "API Doc"

        # Outsider user cannot list or retrieve documents (returns 404)
        outsider_id = uuid4()
        async with pg_session_factory() as session:
            outsider = User(
                id=outsider_id,
                email=f"outsider-doc-{outsider_id}@example.com",
                hashed_password="x",
                full_name="Outsider",
                is_active=True,
                is_verified=True,
            )
            session.add(outsider)
            await session.commit()

        app.dependency_overrides[get_current_user] = lambda: outsider
        res_unauth_list = await client.get(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents"
        )
        assert res_unauth_list.status_code == 404

        res_unauth_detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{doc_id}"
        )
        assert res_unauth_detail.status_code == 404

        # Soft-deleting the Knowledge Base hides document detail (404)
        app.dependency_overrides[get_current_user] = lambda: viewer
        async with pg_session_factory() as session:
            kb_row = await session.get(KnowledgeBase, kb_id)
            assert kb_row is not None
            kb_row.deleted_at = datetime.now(UTC)
            await session.commit()

        res_deleted_kb_detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents/{doc_id}"
        )
        assert res_deleted_kb_detail.status_code == 404

        res_deleted_kb_list = await client.get(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/documents"
        )
        assert res_deleted_kb_list.status_code == 404
