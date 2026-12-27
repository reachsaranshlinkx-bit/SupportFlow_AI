"""PostgreSQL integration tests for DocumentChunk pgvector embeddings and constraints."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeSourceType,
)
from app.models.workspace import Workspace

pytestmark = pytest.mark.integration


async def _seed_version(
    db_session: AsyncSession,
) -> tuple[Workspace, KnowledgeDocument, KnowledgeDocumentVersion]:
    suffix = uuid4().hex[:12]
    ws = Workspace(name=f"Vec WS {suffix}", slug=f"vec-ws-{suffix}")
    db_session.add(ws)
    await db_session.flush()

    kb = KnowledgeBase(
        workspace_id=ws.id,
        name=f"Vec KB {suffix}",
        slug=f"vec-kb-{suffix}",
    )
    db_session.add(kb)
    await db_session.flush()

    doc = KnowledgeDocument(
        workspace_id=ws.id,
        knowledge_base_id=kb.id,
        display_id=f"VEC-{uuid4().hex[:6].upper()}",
        title="Vector Test Doc",
        slug=f"vec-doc-{suffix}",
        category="General",
    )
    db_session.add(doc)
    await db_session.flush()

    ver = KnowledgeDocumentVersion(
        workspace_id=ws.id,
        document_id=doc.id,
        version_number=1,
        version_label="v1.0",
        source_type=KnowledgeSourceType.EDITOR,
        extracted_text="Sample content",
        extracted_text_sha256="a" * 64,
    )
    db_session.add(ver)
    await db_session.flush()
    return ws, doc, ver


@pytest.mark.asyncio
async def test_document_chunk_vector_index_and_constraint_exist(
    db_session: AsyncSession,
) -> None:
    """Verify the partial HNSW cosine index and pairing check constraint exist."""
    index_def = await db_session.scalar(
        text(
            "SELECT indexdef FROM pg_indexes "
            "WHERE schemaname = 'public' "
            "AND tablename = 'document_chunks' "
            "AND indexname = 'ix_document_chunks_embedding_hnsw'"
        )
    )
    assert index_def is not None
    assert "USING hnsw" in index_def
    assert "vector_cosine_ops" in index_def
    assert "WHERE (embedding IS NOT NULL)" in index_def

    constraint_def = await db_session.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'public.document_chunks'::regclass "
            "AND conname = 'ck_document_chunks_embedding_metadata_paired'"
        )
    )
    assert constraint_def is not None
    assert "embedding IS NULL" in constraint_def
    assert "embedding_model IS NULL" in constraint_def


@pytest.mark.asyncio
async def test_document_chunk_embedding_pairing_and_dimension_constraints(
    db_session: AsyncSession,
) -> None:
    """Verify NULL pairing, non-NULL pairing, pairing violations, and dimension checks."""
    ws, doc, ver = await _seed_version(db_session)

    # 1. Both NULL accepted
    null_chunk = DocumentChunk(
        workspace_id=ws.id,
        document_id=doc.id,
        version_id=ver.id,
        chunk_index=0,
        content="Chunk without embedding",
        token_count=4,
        char_length=len("Chunk without embedding"),
        embedding=None,
        embedding_model=None,
    )
    db_session.add(null_chunk)
    await db_session.flush()

    # 2. Both populated (1536-dim) accepted
    valid_vec = [0.01] * 1536
    pop_chunk = DocumentChunk(
        workspace_id=ws.id,
        document_id=doc.id,
        version_id=ver.id,
        chunk_index=1,
        content="Chunk with embedding",
        token_count=4,
        char_length=len("Chunk with embedding"),
        embedding=valid_vec,
        embedding_model="text-embedding-3-small",
    )
    db_session.add(pop_chunk)
    await db_session.flush()

    # 3. Embedding populated while embedding_model is NULL -> rejected
    async with db_session.begin_nested():
        bad_emb_only = DocumentChunk(
            workspace_id=ws.id,
            document_id=doc.id,
            version_id=ver.id,
            chunk_index=2,
            content="Missing model",
            token_count=2,
            char_length=len("Missing model"),
            embedding=valid_vec,
            embedding_model=None,
        )
        db_session.add(bad_emb_only)
        with pytest.raises(IntegrityError):
            await db_session.flush()

    # 4. embedding_model populated while embedding is NULL -> rejected
    async with db_session.begin_nested():
        bad_model_only = DocumentChunk(
            workspace_id=ws.id,
            document_id=doc.id,
            version_id=ver.id,
            chunk_index=3,
            content="Missing vector",
            token_count=2,
            char_length=len("Missing vector"),
            embedding=None,
            embedding_model="text-embedding-3-small",
        )
        db_session.add(bad_model_only)
        with pytest.raises(IntegrityError):
            await db_session.flush()

    # 5. Invalid embedding dimensions (e.g. 3 dims instead of 1536) -> rejected
    async with db_session.begin_nested():
        bad_dims = DocumentChunk(
            workspace_id=ws.id,
            document_id=doc.id,
            version_id=ver.id,
            chunk_index=4,
            content="Wrong dims",
            token_count=2,
            char_length=len("Wrong dims"),
            embedding=[0.1, 0.2, 0.3],
            embedding_model="text-embedding-3-small",
        )
        db_session.add(bad_dims)
        with pytest.raises(DBAPIError):
            await db_session.flush()
