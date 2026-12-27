"""Real knowledge document ingestion processor: storage -> extract -> chunk -> embed -> persist."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.knowledge_ingestion import (
    KnowledgeIngestionJob,
    KnowledgeIngestionJobStatus,
)
from app.services.embeddings import EmbeddingProvider, PermanentEmbeddingError
from app.services.knowledge_chunking import (
    ChunkTokenLimitError,
    DocumentChunkData,
    chunk_normalized_text,
)
from app.services.knowledge_extraction import (
    ExtractedDocumentResult,
    extract_document_text,
)
from app.services.knowledge_ingestion_worker import (
    ClaimedKnowledgeIngestionJob,
    IngestionJobHandler,
    IngestionLeaseLostError,
    PermanentIngestionError,
    RetryableIngestionError,
)
from app.services.storage.base import StorageBackend
from app.services.storage.exceptions import (
    InvalidStorageKeyError,
    ObjectNotFoundError,
    StorageError,
)

logger = logging.getLogger("supportflow.knowledge_ingestion_processor")


@dataclass(frozen=True, slots=True)
class _VersionSourceMetadata:
    """Validated source metadata for one claimed document version."""

    workspace_id: UUID
    document_id: UUID
    version_id: UUID
    storage_key: str
    mime_type: str
    expected_sha256: str | None
    expected_size_bytes: int | None


def _validate_aware_now(value: datetime | None) -> datetime:
    if value is None:
        raise RuntimeError("Unable to determine the ingestion processor clock.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Ingestion processor clock must be timezone-aware.")
    return value


async def _load_version_metadata(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedKnowledgeIngestionJob,
) -> _VersionSourceMetadata:
    """Load and validate workspace/document/version ownership in a short read session."""
    async with session_factory() as session:
        stmt = (
            select(KnowledgeDocumentVersion)
            .join(
                KnowledgeDocument,
                (
                    KnowledgeDocument.workspace_id
                    == KnowledgeDocumentVersion.workspace_id
                )
                & (KnowledgeDocument.id == KnowledgeDocumentVersion.document_id),
            )
            .where(
                KnowledgeDocumentVersion.id == claimed.version_id,
                KnowledgeDocumentVersion.document_id == claimed.document_id,
                KnowledgeDocumentVersion.workspace_id == claimed.workspace_id,
                KnowledgeDocument.deleted_at.is_(None),
            )
        )
        version = await session.scalar(stmt)
        if version is None:
            raise PermanentIngestionError(
                "Target document version or active parent document not found.",
                error_code="DocumentVersionNotFound",
            )
        if version.source_type != KnowledgeSourceType.UPLOAD.value:
            raise PermanentIngestionError(
                "Ingestion processor only supports uploaded document versions.",
                error_code="UnsupportedSourceType",
            )
        if not version.storage_key or not version.mime_type:
            raise PermanentIngestionError(
                "Uploaded document version is missing storage_key or mime_type.",
                error_code="MissingVersionStorageMetadata",
            )
        return _VersionSourceMetadata(
            workspace_id=version.workspace_id,
            document_id=version.document_id,
            version_id=version.id,
            storage_key=version.storage_key,
            mime_type=version.mime_type,
            expected_sha256=version.source_file_sha256,
            expected_size_bytes=version.size_bytes,
        )


async def _read_stored_document_bytes(
    *,
    storage: StorageBackend,
    metadata: _VersionSourceMetadata,
) -> bytes:
    """Stream document bytes from private storage and verify size and SHA-256."""
    try:
        exists = await storage.exists(metadata.storage_key)
    except InvalidStorageKeyError as exc:
        raise PermanentIngestionError(
            "Invalid storage key on document version.",
            error_code="InvalidStorageKey",
        ) from exc
    except StorageError as exc:
        raise RetryableIngestionError(
            "Storage availability check failed transiently.",
            error_code="StorageReadError",
        ) from exc

    if not exists:
        raise PermanentIngestionError(
            "Source document object is missing from private storage.",
            error_code="SourceDocumentMissing",
        )

    chunks: list[bytes] = []
    digest = hashlib.sha256()
    total_bytes = 0

    try:
        max_allowed = settings.DOCUMENT_STORAGE_MAX_FILE_BYTES
        async for chunk in storage.open_read(metadata.storage_key):
            total_bytes += len(chunk)
            if total_bytes > max_allowed:
                raise PermanentIngestionError(
                    "Stored document exceeds maximum permitted file size.",
                    error_code="SourceFileTooLarge",
                )
            if (
                metadata.expected_size_bytes is not None
                and total_bytes > metadata.expected_size_bytes
            ):
                raise PermanentIngestionError(
                    "Stored document byte size does not match version metadata.",
                    error_code="SourceFileSizeMismatch",
                )
            chunks.append(chunk)
            digest.update(chunk)
    except ObjectNotFoundError as exc:
        raise PermanentIngestionError(
            "Source document object was not found during read.",
            error_code="SourceDocumentMissing",
        ) from exc
    except InvalidStorageKeyError as exc:
        raise PermanentIngestionError(
            "Invalid storage key during read.",
            error_code="InvalidStorageKey",
        ) from exc
    except StorageError as exc:
        raise RetryableIngestionError(
            "Failed to read source document from private storage.",
            error_code="StorageReadError",
        ) from exc

    if (
        metadata.expected_size_bytes is not None
        and total_bytes != metadata.expected_size_bytes
    ):
        raise PermanentIngestionError(
            "Stored document byte size does not match version metadata.",
            error_code="SourceFileSizeMismatch",
        )

    if (
        metadata.expected_sha256 is not None
        and digest.hexdigest() != metadata.expected_sha256
    ):
        raise PermanentIngestionError(
            "Stored document SHA-256 does not match version metadata.",
            error_code="SourceFileChecksumMismatch",
        )

    return b"".join(chunks)


async def _persist_ingestion_results_atomically(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedKnowledgeIngestionJob,
    extracted: ExtractedDocumentResult,
    chunks: list[DocumentChunkData],
    embeddings: list[list[float]],
    embedding_model: str,
    now: Callable[[], datetime] | None,
) -> None:
    """Lock the leased job, revalidate ownership, replace chunks, and complete atomically."""
    async with session_factory() as session, session.begin():
        # 1. Lock the ingestion job row first (without trusting transaction-start NOW()).
        lock_stmt = (
            select(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.id == claimed.job_id,
                KnowledgeIngestionJob.workspace_id == claimed.workspace_id,
                KnowledgeIngestionJob.document_id == claimed.document_id,
                KnowledgeIngestionJob.version_id == claimed.version_id,
                KnowledgeIngestionJob.status
                == KnowledgeIngestionJobStatus.PROCESSING.value,
                KnowledgeIngestionJob.lease_token == claimed.lease_token,
            )
            .with_for_update()
        )
        locked_job = await session.scalar(lock_stmt)
        if locked_job is None:
            raise IngestionLeaseLostError(
                "Ingestion job lease ownership lost before final persistence."
            )

        # 2. Obtain fresh database time AFTER acquiring the row lock.
        effective_now = _validate_aware_now(
            await session.scalar(select(func.clock_timestamp()))
            if now is None
            else now()
        )
        if (
            locked_job.lease_expires_at is None
            or locked_job.lease_expires_at <= effective_now
        ):
            raise IngestionLeaseLostError(
                "Ingestion job lease expired before final persistence."
            )

        # 3. Lock and revalidate active document and version ownership before deleting chunks.
        locked_doc = await session.scalar(
            select(KnowledgeDocument)
            .where(
                KnowledgeDocument.id == claimed.document_id,
                KnowledgeDocument.workspace_id == claimed.workspace_id,
                KnowledgeDocument.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if locked_doc is None:
            raise PermanentIngestionError(
                "Target document was deleted or is no longer active.",
                error_code="DocumentDeletedOrNotFound",
            )

        locked_ver = await session.scalar(
            select(KnowledgeDocumentVersion)
            .where(
                KnowledgeDocumentVersion.id == claimed.version_id,
                KnowledgeDocumentVersion.document_id == claimed.document_id,
                KnowledgeDocumentVersion.workspace_id == claimed.workspace_id,
            )
            .with_for_update()
        )
        if locked_ver is None:
            raise PermanentIngestionError(
                "Target document version not found for claimed job.",
                error_code="DocumentVersionNotFound",
            )

        # 4. Idempotently replace chunks for this exact workspace + version.
        await session.execute(
            delete(DocumentChunk).where(
                DocumentChunk.workspace_id == claimed.workspace_id,
                DocumentChunk.version_id == claimed.version_id,
            )
        )

        total_tokens = 0
        new_chunks: list[DocumentChunk] = []
        for chunk_data, vector in zip(chunks, embeddings, strict=True):
            total_tokens += chunk_data.token_count
            new_chunks.append(
                DocumentChunk(
                    workspace_id=claimed.workspace_id,
                    document_id=claimed.document_id,
                    version_id=claimed.version_id,
                    chunk_index=chunk_data.chunk_index,
                    content=chunk_data.content,
                    section_number=chunk_data.section_number,
                    heading=chunk_data.heading,
                    token_count=chunk_data.token_count,
                    char_length=chunk_data.char_length,
                    embedding=vector,
                    embedding_model=embedding_model,
                )
            )
        session.add_all(new_chunks)

        # 5. Update version extracted text, counts, and INDEXED status.
        version_update = (
            update(KnowledgeDocumentVersion)
            .where(
                KnowledgeDocumentVersion.id == claimed.version_id,
                KnowledgeDocumentVersion.document_id == claimed.document_id,
                KnowledgeDocumentVersion.workspace_id == claimed.workspace_id,
            )
            .values(
                extracted_text=extracted.normalized_text,
                extracted_text_sha256=extracted.sha256,
                chunk_count=len(new_chunks),
                token_count=total_tokens,
                processing_error=None,
                processing_status=KnowledgeProcessingStatus.INDEXED.value,
                updated_at=effective_now,
            )
            .returning(KnowledgeDocumentVersion.id)
        )
        updated_version_id = await session.scalar(version_update)
        if updated_version_id is None:
            raise PermanentIngestionError(
                "Document version update affected zero rows.",
                error_code="DocumentVersionUpdateFailed",
            )

        # 6. Complete the ingestion job atomically in the same transaction.
        locked_job.status = KnowledgeIngestionJobStatus.COMPLETED.value
        locked_job.completed_at = effective_now
        locked_job.lease_token = None
        locked_job.lease_expires_at = None
        locked_job.next_attempt_at = None
        locked_job.last_error_code = None
        locked_job.updated_at = effective_now
        await session.flush()


async def _transition_version_processing_status(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    claimed: ClaimedKnowledgeIngestionJob,
    target_status: KnowledgeProcessingStatus,
    now: Callable[[], datetime] | None = None,
) -> None:
    """Update version processing_status in a short lease-fenced transaction."""
    async with session_factory() as session, session.begin():
        job_stmt = (
            select(KnowledgeIngestionJob)
            .where(
                KnowledgeIngestionJob.id == claimed.job_id,
                KnowledgeIngestionJob.workspace_id == claimed.workspace_id,
                KnowledgeIngestionJob.document_id == claimed.document_id,
                KnowledgeIngestionJob.version_id == claimed.version_id,
                KnowledgeIngestionJob.status
                == KnowledgeIngestionJobStatus.PROCESSING.value,
                KnowledgeIngestionJob.lease_token == claimed.lease_token,
            )
            .with_for_update()
        )
        job = await session.scalar(job_stmt)
        if job is None:
            raise IngestionLeaseLostError(
                "Ingestion job lease is no longer held by this worker."
            )

        effective_now = _validate_aware_now(
            await session.scalar(select(func.clock_timestamp()))
            if now is None
            else now()
        )
        if job.lease_expires_at is None or job.lease_expires_at <= effective_now:
            raise IngestionLeaseLostError(
                "Ingestion job lease has expired before stage transition."
            )

        await session.execute(
            update(KnowledgeDocumentVersion)
            .where(
                KnowledgeDocumentVersion.id == claimed.version_id,
                KnowledgeDocumentVersion.workspace_id == claimed.workspace_id,
                KnowledgeDocumentVersion.document_id == claimed.document_id,
                KnowledgeDocumentVersion.processing_status
                != KnowledgeProcessingStatus.INDEXED.value,
            )
            .values(
                processing_status=target_status.value,
                updated_at=effective_now,
            )
        )


async def process_knowledge_ingestion_job(
    *,
    claimed: ClaimedKnowledgeIngestionJob,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    embedding_provider: EmbeddingProvider,
    now: Callable[[], datetime] | None = None,
) -> None:
    """Execute the full ingestion pipeline for one claimed job."""
    metadata = await _load_version_metadata(
        session_factory=session_factory,
        claimed=claimed,
    )

    raw_bytes = await _read_stored_document_bytes(
        storage=storage,
        metadata=metadata,
    )

    await _transition_version_processing_status(
        session_factory=session_factory,
        claimed=claimed,
        target_status=KnowledgeProcessingStatus.EXTRACTING,
        now=now,
    )

    extracted = await asyncio.to_thread(
        extract_document_text,
        BytesIO(raw_bytes),
        mime_type=metadata.mime_type,
    )

    await _transition_version_processing_status(
        session_factory=session_factory,
        claimed=claimed,
        target_status=KnowledgeProcessingStatus.CHUNKING,
        now=now,
    )

    try:
        chunks = await asyncio.to_thread(
            chunk_normalized_text,
            extracted.normalized_text,
        )
    except ChunkTokenLimitError as exc:
        raise PermanentIngestionError(
            "Document text could not be chunked within token limits.",
            error_code="ChunkTokenLimitError",
        ) from exc

    if not chunks:
        raise PermanentIngestionError(
            "Document produced zero chunks after normalization.",
            error_code="EmptyChunkSet",
        )

    await _transition_version_processing_status(
        session_factory=session_factory,
        claimed=claimed,
        target_status=KnowledgeProcessingStatus.EMBEDDING,
        now=now,
    )

    embeddings = await embedding_provider.embed_texts(
        [chunk.content for chunk in chunks]
    )
    if len(embeddings) != len(chunks):
        raise PermanentEmbeddingError(
            "Embedding count does not match chunk count.",
            error_code="EmbeddingCountMismatch",
        )

    expected_dim = embedding_provider.dimensions
    validated_embeddings: list[list[float]] = []
    for vec in embeddings:
        if len(vec) != expected_dim:
            raise PermanentEmbeddingError(
                f"Embedding dimension mismatch: expected {expected_dim}, got {len(vec)}.",
                error_code="InvalidEmbeddingDimensions",
            )
        clean_vec: list[float] = []
        for val in vec:
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise PermanentEmbeddingError(
                    "Embedding vector contains non-numeric value.",
                    error_code="InvalidEmbeddingValues",
                )
            fval = float(val)
            if not math.isfinite(fval):
                raise PermanentEmbeddingError(
                    "Embedding vector contains non-finite value.",
                    error_code="InvalidEmbeddingValues",
                )
            clean_vec.append(fval)
        validated_embeddings.append(clean_vec)

    await _persist_ingestion_results_atomically(
        session_factory=session_factory,
        claimed=claimed,
        extracted=extracted,
        chunks=chunks,
        embeddings=validated_embeddings,
        embedding_model=embedding_provider.model,
        now=now,
    )

    logger.info(
        "Knowledge ingestion job persisted and completed.",
        extra={
            "job_id": str(claimed.job_id),
            "workspace_id": str(claimed.workspace_id),
            "document_id": str(claimed.document_id),
            "version_id": str(claimed.version_id),
            "chunk_count": len(chunks),
        },
    )


def build_knowledge_ingestion_handler(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    embedding_provider: EmbeddingProvider,
    now: Callable[[], datetime] | None = None,
) -> IngestionJobHandler:
    """Create an IngestionJobHandler bound to shared session, storage, and provider."""

    async def _handle(claimed: ClaimedKnowledgeIngestionJob) -> None:
        await process_knowledge_ingestion_job(
            claimed=claimed,
            session_factory=session_factory,
            storage=storage,
            embedding_provider=embedding_provider,
            now=now,
        )

    return _handle
