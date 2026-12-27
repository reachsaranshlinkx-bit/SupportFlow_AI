"""Workspace-authorized semantic retrieval over indexed Knowledge Base chunks."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)
from app.services.embeddings import EmbeddingProvider, PermanentEmbeddingError

logger = logging.getLogger("supportflow.knowledge_retrieval")

MAX_EXCERPT_CHARS = 500


class KnowledgeBaseNotFoundError(Exception):
    """The requested active Knowledge Base does not belong to this workspace."""


class InvalidRetrievalQueryError(ValueError):
    """The semantic search query or parameters are invalid."""


@dataclass(frozen=True, slots=True)
class RetrievedChunkCitation:
    """Structured source citation returned by semantic retrieval."""

    document_id: UUID
    document_title: str
    version_id: UUID
    chunk_id: UUID
    chunk_index: int
    heading: str | None
    section_number: str | None
    similarity_score: float
    excerpt: str


def _bound_excerpt(content: str, *, max_chars: int = MAX_EXCERPT_CHARS) -> str:
    if len(content) <= max_chars:
        return content
    return content[: max_chars - 3].rstrip() + "..."


async def search_knowledge_base(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    embedding_provider: EmbeddingProvider,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    query: str,
    top_k: int | None = None,
    min_similarity: float | None = None,
) -> list[RetrievedChunkCitation]:
    """Embed a query outside any DB transaction, then run fenced pgvector search."""
    if not isinstance(query, str) or not query.strip():
        raise InvalidRetrievalQueryError("Search query must be a non-empty string.")

    resolved_top_k = settings.KNOWLEDGE_RETRIEVAL_TOP_K if top_k is None else top_k
    if (
        isinstance(resolved_top_k, bool)
        or not isinstance(resolved_top_k, int)
        or resolved_top_k < 1
        or resolved_top_k > settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K
    ):
        raise InvalidRetrievalQueryError(
            f"top_k must be between 1 and {settings.KNOWLEDGE_RETRIEVAL_MAX_TOP_K}."
        )

    resolved_min_sim = (
        settings.KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY
        if min_similarity is None
        else min_similarity
    )
    if (
        isinstance(resolved_min_sim, bool)
        or not isinstance(resolved_min_sim, (int, float))
        or not (0.0 <= float(resolved_min_sim) <= 1.0)
    ):
        raise InvalidRetrievalQueryError("min_similarity must be between 0.0 and 1.0.")

    # 1. Verify active Knowledge Base ownership before calling the remote embedding API.
    async with session_factory() as session:
        kb_exists = await session.scalar(
            select(KnowledgeBase.id).where(
                KnowledgeBase.id == knowledge_base_id,
                KnowledgeBase.workspace_id == workspace_id,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        if kb_exists is None:
            raise KnowledgeBaseNotFoundError("Knowledge Base not found.")

    # 2. Generate query embedding outside any open database transaction.
    expected_model = settings.OPENAI_EMBEDDING_MODEL
    if embedding_provider.model != expected_model:
        raise PermanentEmbeddingError(
            f"Embedding model mismatch: expected {expected_model!r}, "
            f"got {embedding_provider.model!r}."
        )

    vectors = await embedding_provider.embed_texts([query.strip()])
    if len(vectors) != 1:
        raise PermanentEmbeddingError(
            f"Expected exactly 1 query embedding vector, got {len(vectors)}."
        )

    raw_vector = vectors[0]
    if len(raw_vector) != settings.OPENAI_EMBEDDING_DIMENSIONS:
        raise PermanentEmbeddingError(
            f"Query embedding dimension mismatch: expected "
            f"{settings.OPENAI_EMBEDDING_DIMENSIONS}, got {len(raw_vector)}."
        )

    query_vector: list[float] = []
    for value in raw_vector:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PermanentEmbeddingError(
                "Query embedding vector contains non-numeric element."
            )
        try:
            numeric = float(value)
        except OverflowError as exc:
            raise PermanentEmbeddingError(
                "Query embedding vector element overflows float."
            ) from exc
        if not math.isfinite(numeric):
            raise PermanentEmbeddingError(
                "Query embedding vector contains non-finite element."
            )
        query_vector.append(numeric)

    # 3. Run pgvector cosine-distance retrieval with iterative_scan for filtered HNSW.
    distance_expr = DocumentChunk.embedding.cosine_distance(query_vector)
    similarity_expr = (1.0 - distance_expr).label("similarity_score")

    stmt = (
        select(
            DocumentChunk.document_id,
            KnowledgeDocument.title.label("document_title"),
            DocumentChunk.version_id,
            DocumentChunk.id.label("chunk_id"),
            DocumentChunk.chunk_index,
            DocumentChunk.heading,
            DocumentChunk.section_number,
            similarity_expr,
            DocumentChunk.content,
        )
        .join(
            KnowledgeDocumentVersion,
            (KnowledgeDocumentVersion.workspace_id == DocumentChunk.workspace_id)
            & (KnowledgeDocumentVersion.document_id == DocumentChunk.document_id)
            & (KnowledgeDocumentVersion.id == DocumentChunk.version_id),
        )
        .join(
            KnowledgeDocument,
            (KnowledgeDocument.workspace_id == DocumentChunk.workspace_id)
            & (KnowledgeDocument.id == DocumentChunk.document_id)
            & (KnowledgeDocument.published_version_id == KnowledgeDocumentVersion.id),
        )
        .join(
            KnowledgeBase,
            (KnowledgeBase.workspace_id == DocumentChunk.workspace_id)
            & (KnowledgeBase.id == KnowledgeDocument.knowledge_base_id),
        )
        .where(
            DocumentChunk.workspace_id == workspace_id,
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.workspace_id == workspace_id,
            KnowledgeBase.deleted_at.is_(None),
            KnowledgeDocument.knowledge_base_id == knowledge_base_id,
            KnowledgeDocument.deleted_at.is_(None),
            KnowledgeDocument.status == KnowledgeDocumentStatus.PUBLISHED.value,
            KnowledgeDocument.published_version_id.is_not(None),
            KnowledgeDocumentVersion.processing_status
            == KnowledgeProcessingStatus.INDEXED.value,
            DocumentChunk.embedding.is_not(None),
            DocumentChunk.embedding_model == expected_model,
            (1.0 - distance_expr) >= float(resolved_min_sim),
        )
        .order_by(
            distance_expr.asc(),
            DocumentChunk.document_id.asc(),
            DocumentChunk.chunk_index.asc(),
            DocumentChunk.id.asc(),
        )
        .limit(resolved_top_k)
    )

    async with session_factory() as session, session.begin():
        await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        rows = (await session.execute(stmt)).all()

    return [
        RetrievedChunkCitation(
            document_id=row.document_id,
            document_title=row.document_title,
            version_id=row.version_id,
            chunk_id=row.chunk_id,
            chunk_index=row.chunk_index,
            heading=row.heading,
            section_number=row.section_number,
            similarity_score=float(row.similarity_score),
            excerpt=_bound_excerpt(row.content),
        )
        for row in rows
    ]
