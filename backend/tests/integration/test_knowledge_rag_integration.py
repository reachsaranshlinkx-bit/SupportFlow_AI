"""PostgreSQL integration tests for RAG and version-pinned knowledge publishing."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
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
from app.core.config import settings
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
from app.services.embeddings import PermanentEmbeddingError
from app.services.knowledge_publishing import (
    publish_knowledge_document,
    unpublish_knowledge_document,
)
from app.services.knowledge_retrieval import search_knowledge_base
from app.services.llm_chat import (
    InvalidLLMResponseError,
    LLMChatResult,
    PermanentLLMError,
    TransientLLMError,
)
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

        factory = async_sessionmaker(engine, expire_on_commit=False)
        cleanup_ws_ids: list[Any] = []
        cleanup_user_ids: list[Any] = []
        factory._cleanup_ws_ids = cleanup_ws_ids  # type: ignore[attr-defined]
        factory._cleanup_user_ids = cleanup_user_ids  # type: ignore[attr-defined]

        try:
            yield factory
        finally:
            async with factory() as cleanup_session:
                cleanup_db_name = await cleanup_session.scalar(
                    text("SELECT current_database()")
                )
                if cleanup_db_name != "supportflow_migration_test":
                    raise RuntimeError(
                        f"CRITICAL SAFETY VIOLATION: Refusing cleanup on '{cleanup_db_name}' "
                        "instead of 'supportflow_migration_test'."
                    )

                for ws_id in cleanup_ws_ids:
                    await cleanup_session.execute(
                        text(
                            "UPDATE knowledge_documents "
                            "SET status = 'archived', published_version_id = NULL, "
                            "current_version_id = NULL, published_at = NULL, "
                            "published_by_user_id = NULL "
                            "WHERE workspace_id = :ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await cleanup_session.execute(
                        text("DELETE FROM document_chunks WHERE workspace_id = :ws_id"),
                        {"ws_id": ws_id},
                    )
                    await cleanup_session.execute(
                        text(
                            "DELETE FROM knowledge_document_versions "
                            "WHERE workspace_id = :ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await cleanup_session.execute(
                        text(
                            "DELETE FROM knowledge_documents WHERE workspace_id = :ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await cleanup_session.execute(
                        text("DELETE FROM knowledge_bases WHERE workspace_id = :ws_id"),
                        {"ws_id": ws_id},
                    )
                    await cleanup_session.execute(
                        text(
                            "DELETE FROM workspace_memberships "
                            "WHERE workspace_id = :ws_id"
                        ),
                        {"ws_id": ws_id},
                    )
                    await cleanup_session.execute(
                        text("DELETE FROM workspaces WHERE id = :ws_id"),
                        {"ws_id": ws_id},
                    )
                for uid in cleanup_user_ids:
                    await cleanup_session.execute(
                        text("DELETE FROM users WHERE id = :uid"),
                        {"uid": uid},
                    )
                await cleanup_session.commit()

    finally:
        await engine.dispose()


@dataclass
class _DeterministicEmbeddingProvider:
    model: str = "text-embedding-3-small"
    dimensions: int = 1536
    error: BaseException | None = None

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self.error is not None:
            raise self.error
        vec = [0.0] * self.dimensions
        vec[0] = 1.0
        return [vec for _ in texts]

    async def aclose(self) -> None:
        pass


@dataclass
class _FakeLLMProvider:
    model: str = "gpt-6-luna"
    content: str = '{"claims": [{"text": "Refunds take 5 days.", "citation_ids": ["C1"]}], "insufficient_evidence": false}'
    error: BaseException | None = None
    on_generate: Callable[[], Any] | None = None
    calls: int = 0

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
    ) -> LLMChatResult:
        self.calls += 1
        if self.on_generate is not None:
            res = self.on_generate()
            if hasattr(res, "__await__"):
                await res
        if self.error is not None:
            raise self.error
        return LLMChatResult(
            content=self.content,
            model=self.model,
            prompt_tokens=80,
            completion_tokens=20,
            total_tokens=100,
        )

    async def aclose(self) -> None:
        pass


def _unit_vec(v0: float, v1: float, dims: int = 1536) -> list[float]:
    vec = [0.0] * dims
    vec[0] = v0
    vec[1] = v1
    return vec


async def _seed_published_kb(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    viewer_id = uuid4()
    publisher_id = uuid4()
    outsider_id = uuid4()
    ws_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    ver_id = uuid4()
    chunk_id = uuid4()

    if hasattr(pg_session_factory, "_cleanup_ws_ids"):
        pg_session_factory._cleanup_ws_ids.append(ws_id)  # type: ignore[attr-defined]
    if hasattr(pg_session_factory, "_cleanup_user_ids"):
        pg_session_factory._cleanup_user_ids.extend(
            [viewer_id, publisher_id, outsider_id]
        )  # type: ignore[attr-defined]

    async with pg_session_factory() as session:
        viewer = User(
            id=viewer_id,
            email=f"rag-viewer-{viewer_id}@example.com",
            hashed_password="x",
            full_name="RAG Viewer",
            is_active=True,
            is_verified=True,
        )
        publisher = User(
            id=publisher_id,
            email=f"rag-publisher-{publisher_id}@example.com",
            hashed_password="x",
            full_name="RAG Publisher",
            is_active=True,
            is_verified=True,
        )
        outsider = User(
            id=outsider_id,
            email=f"rag-outsider-{outsider_id}@example.com",
            hashed_password="x",
            full_name="RAG Outsider",
            is_active=True,
            is_verified=True,
        )
        ws = Workspace(id=ws_id, name="RAG WS", slug=f"rag-ws-{ws_id}")
        kb = KnowledgeBase(
            id=kb_id, workspace_id=ws_id, name="RAG KB", slug=f"rag-kb-{kb_id}"
        )
        doc = KnowledgeDocument(
            id=doc_id,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            display_id="RAG-1",
            title="Refund Policy",
            slug=f"refund-policy-{uuid4().hex[:8]}",
            category="billing",
            status=KnowledgeDocumentStatus.DRAFT,
        )
        session.add_all([viewer, publisher, outsider, ws, kb, doc])
        await session.flush()

        ver = KnowledgeDocumentVersion(
            id=ver_id,
            workspace_id=ws_id,
            document_id=doc_id,
            version_number=1,
            version_label="v1",
            storage_key=f"k/{uuid4()}",
            original_filename="refund.txt",
            mime_type="text/plain",
            size_bytes=42,
            source_file_sha256="a" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="Refunds are processed within 5 business days.",
            extracted_text_sha256="b" * 64,
        )
        session.add(ver)
        await session.flush()

        doc.current_version_id = ver_id
        session.add(
            DocumentChunk(
                id=chunk_id,
                workspace_id=ws_id,
                document_id=doc_id,
                version_id=ver_id,
                chunk_index=0,
                content="Refunds are processed within 5 business days.",
                token_count=8,
                char_length=45,
                embedding=_unit_vec(1.0, 0.0),
                embedding_model="text-embedding-3-small",
            )
        )
        session.add_all(
            [
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=viewer_id,
                    role=WorkspaceRole.VIEWER,
                    status=MembershipStatus.ACTIVE,
                ),
                WorkspaceMembership(
                    workspace_id=ws_id,
                    user_id=publisher_id,
                    role=WorkspaceRole.OWNER,
                    status=MembershipStatus.ACTIVE,
                ),
            ]
        )
        await session.commit()

    await publish_knowledge_document(
        session_factory=pg_session_factory,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        document_id=doc_id,
        actor_user_id=publisher_id,
        expected_version_id=ver_id,
        expected_revision=1,
    )

    return {
        "viewer": viewer,
        "publisher": publisher,
        "outsider": outsider,
        "ws_id": ws_id,
        "kb_id": kb_id,
        "doc_id": doc_id,
        "ver_id": ver_id,
        "chunk_id": chunk_id,
    }


def _build_app(
    pg_session_factory: async_sessionmaker[AsyncSession],
    *,
    emb_provider: Any,
    llm_provider: Any,
    user: User | None,
) -> FastAPI:
    app = FastAPI()
    app.state.session_factory = pg_session_factory
    app.state.embedding_provider = emb_provider
    app.state.llm_provider = llm_provider
    app.include_router(knowledge_documents_router, prefix="/api/v1/workspaces")

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_get_db
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return app


@pytest.mark.asyncio
async def test_ask_endpoint_success_and_insufficient_evidence(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_published_kb(pg_session_factory)
    llm = _FakeLLMProvider()
    app = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=llm,
        user=seeded["viewer"],
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{seeded['kb_id']}/ask",
            json={"query": "How long do refunds take?"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["insufficient_evidence"] is False
        assert body["claims"] == [
            {"text": "Refunds take 5 days.", "citation_ids": ["C1"]}
        ]
        assert len(body["citations"]) == 1
        assert body["citations"][0]["citation_id"] == "C1"
        assert body["citations"][0]["document_id"] == str(seeded["doc_id"])
        assert body["citations"][0]["version_id"] == str(seeded["ver_id"])
        assert body["citations"][0]["chunk_id"] == str(seeded["chunk_id"])
        assert body["total_tokens"] == 100

        # Empty retrieval (different KB) -> no LLM call, insufficient_evidence=True
        empty_kb_id = uuid4()
        async with pg_session_factory() as session:
            session.add(
                KnowledgeBase(
                    id=empty_kb_id,
                    workspace_id=seeded["ws_id"],
                    name="Empty KB",
                    slug=f"empty-kb-{empty_kb_id}",
                )
            )
            await session.commit()

        calls_before = llm.calls
        res_empty = await client.post(
            f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{empty_kb_id}/ask",
            json={"query": "Anything?"},
        )
        assert res_empty.status_code == 200
        assert llm.calls == calls_before
        assert res_empty.json()["insufficient_evidence"] is True
        assert res_empty.json()["claims"] == []
        assert res_empty.json()["citations"] == []


@pytest.mark.asyncio
async def test_ask_endpoint_authorization_and_validation(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_published_kb(pg_session_factory)
    llm = _FakeLLMProvider()

    # Unauthenticated -> 401
    app_unauth = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=llm,
        user=None,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_unauth), base_url="http://test"
    ) as client:
        res_unauth = await client.post(
            f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{seeded['kb_id']}/ask",
            json={"query": "hello"},
        )
        assert res_unauth.status_code == 401

    # Outsider -> 404
    app_outsider = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=llm,
        user=seeded["outsider"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_outsider), base_url="http://test"
    ) as client:
        res_outsider = await client.post(
            f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{seeded['kb_id']}/ask",
            json={"query": "hello"},
        )
        assert res_outsider.status_code == 404

    # Validation -> 422
    app_viewer = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=llm,
        user=seeded["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_viewer), base_url="http://test"
    ) as client:
        for bad_payload in (
            {"query": ""},
            {"query": "   "},
            {"query": "a" * 2001},
            {"query": "ok", "top_k": True},
            {"query": "ok", "top_k": 0},
            {"query": "ok", "top_k": settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K + 1},
            {"query": "ok", "extra_field": 1},
        ):
            res_bad = await client.post(
                f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{seeded['kb_id']}/ask",
                json=bad_payload,
            )
            assert res_bad.status_code == 422


@pytest.mark.asyncio
async def test_ask_endpoint_error_mappings_are_sanitized(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_published_kb(pg_session_factory)
    url = f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{seeded['kb_id']}/ask"

    cases: list[tuple[Any, Any, int]] = [
        (
            _DeterministicEmbeddingProvider(
                error=PermanentEmbeddingError("sk-secret-key leaked")
            ),
            _FakeLLMProvider(),
            503,
        ),
        (
            _DeterministicEmbeddingProvider(),
            _FakeLLMProvider(error=TransientLLMError("SECRET_PROMPT")),
            503,
        ),
        (
            _DeterministicEmbeddingProvider(),
            _FakeLLMProvider(error=PermanentLLMError("sk-secret-key")),
            503,
        ),
        (
            _DeterministicEmbeddingProvider(),
            _FakeLLMProvider(error=InvalidLLMResponseError("RAW_DOC_CONTENT")),
            502,
        ),
        (
            _DeterministicEmbeddingProvider(),
            _FakeLLMProvider(content="not json"),
            502,
        ),
    ]

    for emb, llm, expected_status in cases:
        app = _build_app(
            pg_session_factory,
            emb_provider=emb,
            llm_provider=llm,
            user=seeded["viewer"],
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            res = await client.post(url, json={"query": "refunds?"})
            assert res.status_code == expected_status
            assert "sk-secret-key" not in res.text
            assert "SECRET_PROMPT" not in res.text
            assert "RAW_DOC_CONTENT" not in res.text


@pytest.mark.asyncio
async def test_ask_endpoint_post_llm_revalidation_in_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # 1. Document unpublished during LLM generation -> insufficient_evidence=True
    seeded_unpub = await _seed_published_kb(pg_session_factory)

    async def _unpublish_doc() -> None:
        await unpublish_knowledge_document(
            session_factory=pg_session_factory,
            workspace_id=seeded_unpub["ws_id"],
            knowledge_base_id=seeded_unpub["kb_id"],
            document_id=seeded_unpub["doc_id"],
            actor_user_id=seeded_unpub["publisher"].id,
            expected_revision=2,
        )

    app_unpub = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=_FakeLLMProvider(on_generate=_unpublish_doc),
        user=seeded_unpub["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_unpub), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded_unpub['ws_id']}/knowledge-bases/{seeded_unpub['kb_id']}/ask",
            json={"query": "refunds?"},
        )
        assert res.status_code == 200
        assert res.json()["insufficient_evidence"] is True
        assert res.json()["claims"] == []
        assert res.json()["citations"] == []

    # 2. Knowledge Base soft-deleted during LLM generation -> 404
    seeded_del = await _seed_published_kb(pg_session_factory)

    async def _delete_kb() -> None:
        async with pg_session_factory() as session:
            kb = await session.get(KnowledgeBase, seeded_del["kb_id"])
            assert kb is not None
            kb.deleted_at = datetime.now(UTC)
            await session.commit()

    app_del = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=_FakeLLMProvider(on_generate=_delete_kb),
        user=seeded_del["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_del), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded_del['ws_id']}/knowledge-bases/{seeded_del['kb_id']}/ask",
            json={"query": "refunds?"},
        )
        assert res.status_code == 404

    # 3. Document soft-deleted during LLM generation -> insufficient_evidence=True
    seeded_doc_del = await _seed_published_kb(pg_session_factory)

    async def _soft_delete_doc() -> None:
        async with pg_session_factory() as session:
            doc = await session.get(KnowledgeDocument, seeded_doc_del["doc_id"])
            assert doc is not None
            doc.deleted_at = datetime.now(UTC)
            await session.commit()

    app_doc_del = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=_FakeLLMProvider(on_generate=_soft_delete_doc),
        user=seeded_doc_del["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_doc_del), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded_doc_del['ws_id']}/knowledge-bases/{seeded_doc_del['kb_id']}/ask",
            json={"query": "refunds?"},
        )
        assert res.status_code == 200
        assert res.json()["insufficient_evidence"] is True
        assert res.json()["claims"] == []
        assert res.json()["citations"] == []

    # 4. Published version changed during LLM generation -> insufficient_evidence=True
    seeded_ver_rep = await _seed_published_kb(pg_session_factory)

    async def _replace_current_version() -> None:
        async with pg_session_factory() as session:
            new_ver = KnowledgeDocumentVersion(
                id=uuid4(),
                workspace_id=seeded_ver_rep["ws_id"],
                document_id=seeded_ver_rep["doc_id"],
                version_number=2,
                version_label="v2",
                storage_key=f"k/{uuid4()}",
                original_filename="refund-v2.txt",
                mime_type="text/plain",
                size_bytes=45,
                source_file_sha256="c" * 64,
                processing_status=KnowledgeProcessingStatus.INDEXED,
                extracted_text="Updated refund policy.",
                extracted_text_sha256="d" * 64,
            )
            session.add(new_ver)
            await session.flush()
            doc = await session.get(KnowledgeDocument, seeded_ver_rep["doc_id"])
            assert doc is not None
            doc.current_version_id = new_ver.id
            await session.commit()

        await publish_knowledge_document(
            session_factory=pg_session_factory,
            workspace_id=seeded_ver_rep["ws_id"],
            knowledge_base_id=seeded_ver_rep["kb_id"],
            document_id=seeded_ver_rep["doc_id"],
            actor_user_id=seeded_ver_rep["publisher"].id,
            expected_version_id=new_ver.id,
            expected_revision=2,
        )

    app_ver_rep = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=_FakeLLMProvider(on_generate=_replace_current_version),
        user=seeded_ver_rep["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_ver_rep), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded_ver_rep['ws_id']}/knowledge-bases/{seeded_ver_rep['kb_id']}/ask",
            json={"query": "refunds?"},
        )
        assert res.status_code == 200
        assert res.json()["insufficient_evidence"] is True
        assert res.json()["claims"] == []
        assert res.json()["citations"] == []

    # 5. Current version becomes non-indexed during LLM generation -> insufficient_evidence=True
    seeded_non_idx = await _seed_published_kb(pg_session_factory)

    async def _unindex_version() -> None:
        async with pg_session_factory() as session:
            ver = await session.get(KnowledgeDocumentVersion, seeded_non_idx["ver_id"])
            assert ver is not None
            ver.processing_status = KnowledgeProcessingStatus.PENDING
            await session.commit()

    app_non_idx = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=_FakeLLMProvider(on_generate=_unindex_version),
        user=seeded_non_idx["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_non_idx), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{seeded_non_idx['ws_id']}/knowledge-bases/{seeded_non_idx['kb_id']}/ask",
            json={"query": "refunds?"},
        )
        assert res.status_code == 200
        assert res.json()["insufficient_evidence"] is True
        assert res.json()["claims"] == []
        assert res.json()["citations"] == []


@pytest.mark.asyncio
async def test_ask_endpoint_provider_cleanup_lifecycle(
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.api.knowledge_documents as kd_api

    seeded = await _seed_published_kb(pg_session_factory)
    url = f"/api/v1/workspaces/{seeded['ws_id']}/knowledge-bases/{seeded['kb_id']}/ask"

    # 1. Both injected -> neither closed
    injected_emb = _DeterministicEmbeddingProvider()
    injected_llm = _FakeLLMProvider()
    emb_closed = False
    llm_closed = False

    async def _emb_close() -> None:
        nonlocal emb_closed
        emb_closed = True

    async def _llm_close() -> None:
        nonlocal llm_closed
        llm_closed = True

    injected_emb.aclose = _emb_close  # type: ignore[method-assign]
    injected_llm.aclose = _llm_close  # type: ignore[method-assign]

    app_inj = _build_app(
        pg_session_factory,
        emb_provider=injected_emb,
        llm_provider=injected_llm,
        user=seeded["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_inj), base_url="http://test"
    ) as client:
        res = await client.post(url, json={"query": "refunds?"})
        assert res.status_code == 200
    assert emb_closed is False
    assert llm_closed is False

    # 2. Both owned -> both closed on success, on error, and even if emb.aclose raises
    for raise_on_emb_close, llm_err, expected_status in (
        (False, None, 200),
        (False, TransientLLMError("fail"), 503),
        (True, None, 200),
    ):
        owned_emb = _DeterministicEmbeddingProvider()
        owned_llm = _FakeLLMProvider(error=llm_err)
        closed_flags = {"emb": False, "llm": False}

        async def _owned_emb_close(
            flags: dict[str, bool] = closed_flags,
            should_raise: bool = raise_on_emb_close,
        ) -> None:
            flags["emb"] = True
            if should_raise:
                raise RuntimeError("close failure")

        async def _owned_llm_close(flags: dict[str, bool] = closed_flags) -> None:
            flags["llm"] = True

        owned_emb.aclose = _owned_emb_close  # type: ignore[method-assign]
        owned_llm.aclose = _owned_llm_close  # type: ignore[method-assign]

        monkeypatch.setattr(
            kd_api.OpenAIEmbeddingProvider,
            "from_settings",
            classmethod(lambda cls, _s, p=owned_emb: p),
        )
        monkeypatch.setattr(
            kd_api.OpenAIChatProvider,
            "from_settings",
            classmethod(lambda cls, _s, p=owned_llm: p),
        )

        app_owned = _build_app(
            pg_session_factory,
            emb_provider=None,
            llm_provider=None,
            user=seeded["viewer"],
        )
        app_owned.state.embedding_provider = None
        app_owned.state.llm_provider = None

        async with AsyncClient(
            transport=ASGITransport(app=app_owned), base_url="http://test"
        ) as client:
            if raise_on_emb_close:
                with pytest.raises(RuntimeError, match="close failure"):
                    await client.post(url, json={"query": "refunds?"})
            else:
                res = await client.post(url, json={"query": "refunds?"})
                assert res.status_code == expected_status

        assert closed_flags["emb"] is True
        assert closed_flags["llm"] is True


@pytest.mark.asyncio
async def test_version_pinned_publishing_and_rag_revalidation_in_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_published_kb(pg_session_factory)
    ws_id = seeded["ws_id"]
    kb_id = seeded["kb_id"]
    doc_id = seeded["doc_id"]
    v1_id = seeded["ver_id"]
    actor_id = seeded["publisher"].id

    # 1. V1 is published -> retrieval returns V1
    hits_v1 = await search_knowledge_base(
        session_factory=pg_session_factory,
        embedding_provider=_DeterministicEmbeddingProvider(),
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        query="refunds",
    )
    assert [h.version_id for h in hits_v1] == [v1_id]

    # 2. Add V2 (INDEXED) as current_version_id without publishing -> retrieval still returns V1
    v2_id = uuid4()
    async with pg_session_factory() as session:
        v2 = KnowledgeDocumentVersion(
            id=v2_id,
            workspace_id=ws_id,
            document_id=doc_id,
            version_number=2,
            version_label="v2",
            storage_key=f"k/{v2_id}",
            original_filename="refund-v2.txt",
            mime_type="text/plain",
            size_bytes=45,
            source_file_sha256="c" * 64,
            processing_status=KnowledgeProcessingStatus.INDEXED,
            extracted_text="V2 refund policy.",
            extracted_text_sha256="d" * 64,
        )
        session.add(v2)
        await session.flush()
        session.add(
            DocumentChunk(
                id=uuid4(),
                workspace_id=ws_id,
                document_id=doc_id,
                version_id=v2_id,
                chunk_index=0,
                content="V2 refund policy.",
                token_count=4,
                char_length=17,
                embedding=_unit_vec(1.0, 0.0),
                embedding_model="text-embedding-3-small",
            )
        )
        doc_row = await session.get(KnowledgeDocument, doc_id)
        assert doc_row is not None
        doc_row.current_version_id = v2_id
        await session.commit()

    hits_still_v1 = await search_knowledge_base(
        session_factory=pg_session_factory,
        embedding_provider=_DeterministicEmbeddingProvider(),
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        query="refunds",
    )
    assert [h.version_id for h in hits_still_v1] == [v1_id]

    # 3. During LLM call using V1, publish V2 -> post-LLM revalidation rejects V1 answer
    async def _publish_v2_during_llm() -> None:
        await publish_knowledge_document(
            session_factory=pg_session_factory,
            workspace_id=ws_id,
            knowledge_base_id=kb_id,
            document_id=doc_id,
            actor_user_id=actor_id,
            expected_version_id=v2_id,
            expected_revision=2,
        )

    app = _build_app(
        pg_session_factory,
        emb_provider=_DeterministicEmbeddingProvider(),
        llm_provider=_FakeLLMProvider(on_generate=_publish_v2_during_llm),
        user=seeded["viewer"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        res = await client.post(
            f"/api/v1/workspaces/{ws_id}/knowledge-bases/{kb_id}/ask",
            json={"query": "refunds?"},
        )
        assert res.status_code == 200
        assert res.json()["insufficient_evidence"] is True

    # 4. Retrieval now returns V2 and never V1
    hits_v2 = await search_knowledge_base(
        session_factory=pg_session_factory,
        embedding_provider=_DeterministicEmbeddingProvider(),
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        query="refunds",
    )
    assert [h.version_id for h in hits_v2] == [v2_id]

    # 5. Unpublishing removes document from retrieval
    await unpublish_knowledge_document(
        session_factory=pg_session_factory,
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        document_id=doc_id,
        actor_user_id=actor_id,
        expected_revision=3,
    )
    hits_after_unpub = await search_knowledge_base(
        session_factory=pg_session_factory,
        embedding_provider=_DeterministicEmbeddingProvider(),
        workspace_id=ws_id,
        knowledge_base_id=kb_id,
        query="refunds",
    )
    assert hits_after_unpub == []
