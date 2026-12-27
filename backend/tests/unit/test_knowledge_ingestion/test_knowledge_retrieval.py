"""Unit tests for Batch 6A permissions and semantic retrieval service."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.core.permissions import (
    WorkspacePermission,
    WorkspaceRole,
    has_workspace_permission,
)
from app.schemas.knowledge import KnowledgeSearchRequest
from app.services.embeddings import (
    PermanentEmbeddingError,
    TransientEmbeddingError,
)
from app.services.knowledge_retrieval import (
    InvalidRetrievalQueryError,
    KnowledgeBaseNotFoundError,
    RetrievedChunkCitation,
    search_knowledge_base,
)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (WorkspaceRole.VIEWER, True),
        (WorkspaceRole.AGENT, True),
        (WorkspaceRole.ADMIN, True),
        (WorkspaceRole.OWNER, True),
    ],
)
def test_knowledge_document_read_permission_for_all_roles(
    role: WorkspaceRole,
    expected: bool,
) -> None:
    assert (
        has_workspace_permission(role, WorkspacePermission.KNOWLEDGE_DOCUMENT_READ)
        is expected
    )


@dataclass
class _FakeEmbeddingProvider:
    model: str = "text-embedding-3-small"
    dimensions: int = 1536
    vectors: list[list[float]] | None = None
    error: BaseException | None = None
    calls: list[list[str]] | None = None

    def __post_init__(self) -> None:
        if self.calls is None:
            self.calls = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        assert self.calls is not None
        self.calls.append(list(texts))
        if self.error is not None:
            raise self.error
        if self.vectors is not None:
            return self.vectors
        return [[0.1] * self.dimensions for _ in texts]


def _make_fake_session_factory(
    *,
    kb_exists: bool = True,
    rows: list[Any] | None = None,
) -> tuple[Any, AsyncMock]:
    session = AsyncMock()
    session.execute = AsyncMock()

    session.scalar = AsyncMock(return_value=uuid4() if kb_exists else None)

    @asynccontextmanager
    async def _begin():
        yield

    session.begin = MagicMock(return_value=_begin())

    set_local_result = MagicMock()

    search_result = MagicMock()
    search_result.all.return_value = rows or []

    session.execute.side_effect = [set_local_result, search_result]

    @asynccontextmanager
    async def _factory():
        yield session

    return _factory, session


@pytest.mark.asyncio
async def test_search_knowledge_base_returns_ranked_citations() -> None:
    workspace_id = uuid4()
    kb_id = uuid4()
    doc_id = uuid4()
    version_id = uuid4()
    chunk_id = uuid4()

    row = MagicMock()
    row.chunk_id = chunk_id
    row.document_id = doc_id
    row.version_id = version_id
    row.document_title = "Support Policy"
    row.chunk_index = 0
    row.content = "Refunds are processed within 5 business days."
    row.similarity_score = 0.8
    row.heading = None
    row.section_number = None

    session_factory, session = _make_fake_session_factory(kb_exists=True, rows=[row])
    provider = _FakeEmbeddingProvider()

    results = await search_knowledge_base(
        session_factory=session_factory,
        embedding_provider=provider,
        workspace_id=workspace_id,
        knowledge_base_id=kb_id,
        query="  refund policy  ",
        top_k=5,
        min_similarity=0.5,
    )

    assert provider.calls == [["refund policy"]]
    assert session.scalar.await_count == 1
    assert session.execute.await_count == 2
    assert results == [
        RetrievedChunkCitation(
            document_id=doc_id,
            document_title="Support Policy",
            version_id=version_id,
            chunk_id=chunk_id,
            chunk_index=0,
            heading=None,
            section_number=None,
            similarity_score=0.8,
            excerpt="Refunds are processed within 5 business days.",
        )
    ]


@pytest.mark.asyncio
async def test_search_knowledge_base_rejects_blank_query() -> None:
    session_factory, session = _make_fake_session_factory()
    provider = _FakeEmbeddingProvider()

    with pytest.raises(InvalidRetrievalQueryError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="   \n\t  ",
        )

    assert provider.calls == []
    assert session.execute.await_count == 0


@pytest.mark.asyncio
async def test_search_knowledge_base_rejects_invalid_top_k_or_min_similarity() -> None:
    session_factory, _ = _make_fake_session_factory()
    provider = _FakeEmbeddingProvider()

    with pytest.raises(InvalidRetrievalQueryError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="valid query",
            top_k=0,
        )

    with pytest.raises(InvalidRetrievalQueryError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="valid query",
            min_similarity=1.5,
        )


@pytest.mark.asyncio
async def test_search_knowledge_base_raises_when_kb_missing() -> None:
    session_factory, session = _make_fake_session_factory(kb_exists=False)
    provider = _FakeEmbeddingProvider()

    with pytest.raises(KnowledgeBaseNotFoundError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="refunds",
        )

    assert provider.calls == []
    assert session.scalar.await_count == 1
    assert session.execute.await_count == 0


@pytest.mark.asyncio
async def test_search_knowledge_base_propagates_embedding_errors_and_cancellation() -> (
    None
):
    for err in (
        PermanentEmbeddingError("bad request"),
        TransientEmbeddingError("rate limited"),
        asyncio.CancelledError(),
    ):
        session_factory, _ = _make_fake_session_factory(kb_exists=True)
        provider = _FakeEmbeddingProvider(error=err)

        with pytest.raises(type(err)):
            await search_knowledge_base(
                session_factory=session_factory,
                embedding_provider=provider,
                workspace_id=uuid4(),
                knowledge_base_id=uuid4(),
                query="refunds",
            )


@pytest.mark.asyncio
async def test_search_knowledge_base_rejects_mismatched_embedding_dimensions() -> None:
    session_factory, _ = _make_fake_session_factory(kb_exists=True)
    provider = _FakeEmbeddingProvider(dimensions=3, vectors=[[0.1, 0.2, 0.3]])

    with pytest.raises(PermanentEmbeddingError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="refunds",
        )


@pytest.mark.asyncio
async def test_search_knowledge_base_rejects_empty_and_multiple_vectors() -> None:
    for vectors in ([], [[0.1] * 1536, [0.2] * 1536]):
        session_factory, _ = _make_fake_session_factory(kb_exists=True)
        provider = _FakeEmbeddingProvider(vectors=vectors)

        with pytest.raises(PermanentEmbeddingError):
            await search_knowledge_base(
                session_factory=session_factory,
                embedding_provider=provider,
                workspace_id=uuid4(),
                knowledge_base_id=uuid4(),
                query="refunds",
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf"), True])
async def test_search_knowledge_base_rejects_non_finite_or_bool_vector_values(
    bad_value: Any,
) -> None:
    session_factory, _ = _make_fake_session_factory(kb_exists=True)
    vec: list[Any] = [0.1] * 1535 + [bad_value]
    provider = _FakeEmbeddingProvider(vectors=[vec])

    with pytest.raises(PermanentEmbeddingError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="refunds",
        )


@pytest.mark.asyncio
async def test_search_knowledge_base_rejects_model_mismatch() -> None:
    session_factory, _ = _make_fake_session_factory(kb_exists=True)
    provider = _FakeEmbeddingProvider(model="text-embedding-3-large")

    with pytest.raises(PermanentEmbeddingError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="refunds",
        )

    assert provider.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_top_k",
    [0, -1, settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K + 1, True],
)
async def test_search_knowledge_base_rejects_invalid_top_k_values(
    bad_top_k: Any,
) -> None:
    session_factory, _ = _make_fake_session_factory(kb_exists=True)
    provider = _FakeEmbeddingProvider()

    with pytest.raises(InvalidRetrievalQueryError):
        await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=uuid4(),
            knowledge_base_id=uuid4(),
            query="refunds",
            top_k=bad_top_k,
        )


def test_knowledge_search_request_top_k_aligned_with_config() -> None:
    req = KnowledgeSearchRequest(
        query="refunds",
        top_k=settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K,
    )
    assert req.top_k == settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K

    with pytest.raises(ValidationError):
        KnowledgeSearchRequest(
            query="refunds",
            top_k=settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K + 1,
        )

    with pytest.raises(ValidationError):
        KnowledgeSearchRequest(query="refunds", top_k=True)
