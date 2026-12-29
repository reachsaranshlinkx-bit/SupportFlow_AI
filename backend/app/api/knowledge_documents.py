"""Knowledge Base document upload API endpoints."""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceContext, require_workspace_permission
from app.core.config import settings
from app.core.permissions import WorkspacePermission
from app.db.session import async_session_factory, get_db_session
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
)
from app.schemas.knowledge import (
    KnowledgeAskCitationResponse,
    KnowledgeAskClaimResponse,
    KnowledgeAskRequest,
    KnowledgeAskResponse,
    KnowledgeBaseListResponse,
    KnowledgeBaseResponse,
    KnowledgeDocumentDetailResponse,
    KnowledgeDocumentListResponse,
    KnowledgeDocumentPublishRequest,
    KnowledgeDocumentSummaryResponse,
    KnowledgeDocumentTransitionRequest,
    KnowledgeDocumentTransitionResponse,
    KnowledgeDocumentUploadForm,
    KnowledgeDocumentUploadResponse,
    KnowledgeDocumentVersionResponse,
    KnowledgeSearchCitationResponse,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
)
from app.services.document_validation import (
    DocumentValidationError,
    FileTooLargeValidationError,
)
from app.services.embeddings import (
    OpenAIEmbeddingProvider,
    PermanentEmbeddingError,
    TransientEmbeddingError,
)
from app.services.knowledge_document_upload import (
    DuplicateDocumentSlugError,
    KnowledgeBaseNotFoundError,
    create_uploaded_knowledge_document,
)
from app.services.knowledge_publishing import (
    InvalidPublishingTransitionError,
    PublishingConflictError,
    PublishingTargetNotFoundError,
    PublishingTransitionResult,
    archive_knowledge_document,
    publish_knowledge_document,
    return_knowledge_document_to_draft,
    unpublish_knowledge_document,
)
from app.services.knowledge_rag import (
    RAGResponseValidationError,
    answer_knowledge_base_question,
)
from app.services.knowledge_retrieval import (
    InvalidRetrievalQueryError,
    search_knowledge_base,
)
from app.services.knowledge_retrieval import (
    KnowledgeBaseNotFoundError as RetrievalKBNotFoundError,
)
from app.services.llm_chat import (
    InvalidLLMResponseError,
    OpenAIChatProvider,
    PermanentLLMError,
    TransientLLMError,
)
from app.services.storage import StorageBackend
from app.services.storage.exceptions import (
    StorageError,
    StorageIntegrityError,
    StorageLimitExceededError,
)

logger = logging.getLogger("supportflow.knowledge_documents")

router = APIRouter()


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents",
    response_model=KnowledgeDocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a Knowledge Base document",
    description=(
        "Upload a validated PDF, TXT, Markdown, DOC or DOCX document "
        "to a Knowledge Base belonging to the active workspace."
    ),
)
async def upload_knowledge_document(
    request: Request,
    kb_id: UUID,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE)
        ),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    file: Annotated[
        UploadFile,
        File(description="Document file to upload"),
    ],
    title: Annotated[str, Form(...)],
    slug: Annotated[str, Form(...)],
    category: Annotated[str, Form(...)],
    version_label: Annotated[str, Form(...)],
    summary: Annotated[str | None, Form()] = None,
    tags: Annotated[str | None, Form()] = None,
    change_summary: Annotated[str | None, Form()] = None,
) -> KnowledgeDocumentUploadResponse:
    """Validate, authorize and persist a Knowledge Base document upload."""

    try:
        # Validate multipart metadata.
        try:
            form = KnowledgeDocumentUploadForm(
                title=title,
                slug=slug,
                category=category,
                version_label=version_label,
                summary=summary,
                tags=tags,
                change_summary=change_summary,
            )
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=exc.errors(
                    include_input=False,
                    include_context=False,
                ),
            ) from exc

        # Reuse the storage backend initialized during application startup.
        storage: StorageBackend = request.app.state.storage

        return await create_uploaded_knowledge_document(
            db=db,
            storage=storage,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            actor_user_id=context.user.id,
            upload_stream=file.file,
            original_filename=file.filename,
            form=form,
            max_file_bytes=settings.DOCUMENT_STORAGE_MAX_FILE_BYTES,
        )

    except FileTooLargeValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=exc.detail,
        ) from exc

    except DocumentValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.detail,
        ) from exc

    except KnowledgeBaseNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge Base not found.",
        ) from exc

    except DuplicateDocumentSlugError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active document with this slug already exists.",
        ) from exc

    except StorageLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded document exceeds the permitted file size.",
        ) from exc

    except StorageIntegrityError as exc:
        logger.exception("Stored document integrity verification failed.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to verify stored document integrity.",
        ) from exc

    except StorageError as exc:
        logger.exception("Knowledge Base document storage operation failed.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document storage is temporarily unavailable.",
        ) from exc

    finally:
        await file.close()


@router.get(
    "/{workspace_id}/knowledge-bases",
    response_model=KnowledgeBaseListResponse,
    summary="List Knowledge Bases in workspace",
)
async def list_knowledge_bases(
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_READ)
        ),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeBaseListResponse:
    """List active Knowledge Bases belonging to the authenticated workspace."""
    rows = (
        await db.scalars(
            select(KnowledgeBase)
            .where(
                KnowledgeBase.workspace_id == context.workspace.id,
                KnowledgeBase.deleted_at.is_(None),
            )
            .order_by(KnowledgeBase.is_default.desc(), KnowledgeBase.created_at.asc())
        )
    ).all()
    return KnowledgeBaseListResponse(
        items=[KnowledgeBaseResponse.model_validate(kb) for kb in rows]
    )


@router.get(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents",
    response_model=KnowledgeDocumentListResponse,
    summary="List documents in a Knowledge Base",
)
async def list_knowledge_documents(
    kb_id: UUID,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_READ)
        ),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> KnowledgeDocumentListResponse:
    """List active documents in a workspace-owned Knowledge Base."""
    kb_id_found = await db.scalar(
        select(KnowledgeBase.id).where(
            KnowledgeBase.id == kb_id,
            KnowledgeBase.workspace_id == context.workspace.id,
            KnowledgeBase.deleted_at.is_(None),
        )
    )
    if kb_id_found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge Base not found.",
        )

    total = (
        await db.scalar(
            select(func.count(KnowledgeDocument.id))
            .join(
                KnowledgeBase,
                (KnowledgeBase.id == KnowledgeDocument.knowledge_base_id)
                & (KnowledgeBase.workspace_id == KnowledgeDocument.workspace_id),
            )
            .where(
                KnowledgeDocument.workspace_id == context.workspace.id,
                KnowledgeDocument.knowledge_base_id == kb_id,
                KnowledgeDocument.deleted_at.is_(None),
                KnowledgeBase.id == kb_id,
                KnowledgeBase.workspace_id == context.workspace.id,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        or 0
    )

    stmt = (
        select(KnowledgeDocument, KnowledgeDocumentVersion.processing_status)
        .join(
            KnowledgeBase,
            (KnowledgeBase.id == KnowledgeDocument.knowledge_base_id)
            & (KnowledgeBase.workspace_id == KnowledgeDocument.workspace_id),
        )
        .outerjoin(
            KnowledgeDocumentVersion,
            (KnowledgeDocumentVersion.workspace_id == KnowledgeDocument.workspace_id)
            & (KnowledgeDocumentVersion.document_id == KnowledgeDocument.id)
            & (KnowledgeDocumentVersion.id == KnowledgeDocument.current_version_id),
        )
        .where(
            KnowledgeDocument.workspace_id == context.workspace.id,
            KnowledgeDocument.knowledge_base_id == kb_id,
            KnowledgeDocument.deleted_at.is_(None),
            KnowledgeBase.id == kb_id,
            KnowledgeBase.workspace_id == context.workspace.id,
            KnowledgeBase.deleted_at.is_(None),
        )
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.execute(stmt)).all()
    items = [
        KnowledgeDocumentSummaryResponse(
            id=doc.id,
            knowledge_base_id=doc.knowledge_base_id,
            workspace_id=doc.workspace_id,
            display_id=doc.display_id,
            title=doc.title,
            slug=doc.slug,
            category=doc.category,
            status=doc.status,
            tags=doc.tags,
            summary=doc.summary,
            current_version_id=doc.current_version_id,
            processing_status=proc_status,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
        )
        for doc, proc_status in rows
    ]
    return KnowledgeDocumentListResponse(items=items, total=total)


@router.get(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents/{document_id}",
    response_model=KnowledgeDocumentDetailResponse,
    summary="Get document details and processing status",
)
async def get_knowledge_document(
    kb_id: UUID,
    document_id: UUID,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_READ)
        ),
    ],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeDocumentDetailResponse:
    """Retrieve a single active document and its current version metadata."""
    doc = await db.scalar(
        select(KnowledgeDocument)
        .join(
            KnowledgeBase,
            (KnowledgeBase.id == KnowledgeDocument.knowledge_base_id)
            & (KnowledgeBase.workspace_id == KnowledgeDocument.workspace_id),
        )
        .where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.knowledge_base_id == kb_id,
            KnowledgeDocument.workspace_id == context.workspace.id,
            KnowledgeDocument.deleted_at.is_(None),
            KnowledgeBase.deleted_at.is_(None),
        )
    )
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge document not found.",
        )

    current_version: KnowledgeDocumentVersionResponse | None = None
    if doc.current_version_id is not None:
        ver = await db.scalar(
            select(KnowledgeDocumentVersion).where(
                KnowledgeDocumentVersion.id == doc.current_version_id,
                KnowledgeDocumentVersion.document_id == doc.id,
                KnowledgeDocumentVersion.workspace_id == context.workspace.id,
            )
        )
        if ver is not None:
            current_version = KnowledgeDocumentVersionResponse.model_validate(ver)

    return KnowledgeDocumentDetailResponse(
        id=doc.id,
        knowledge_base_id=doc.knowledge_base_id,
        workspace_id=doc.workspace_id,
        display_id=doc.display_id,
        title=doc.title,
        slug=doc.slug,
        category=doc.category,
        status=doc.status,
        tags=doc.tags,
        summary=doc.summary,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        revision=doc.revision,
        published_version_id=doc.published_version_id,
        published_at=doc.published_at,
        published_by_user_id=doc.published_by_user_id,
        current_version=current_version,
    )


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/search",
    response_model=KnowledgeSearchResponse,
    summary="Semantic search over published Knowledge Base documents",
)
async def search_knowledge_base_endpoint(
    request: Request,
    kb_id: UUID,
    payload: KnowledgeSearchRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_READ)
        ),
    ],
) -> KnowledgeSearchResponse:
    """Search published, indexed chunks in a workspace-owned Knowledge Base."""
    injected_provider = getattr(request.app.state, "embedding_provider", None)
    owns_provider = injected_provider is None
    provider = (
        injected_provider
        if injected_provider is not None
        else OpenAIEmbeddingProvider.from_settings(settings)
    )
    session_factory = (
        getattr(request.app.state, "session_factory", None) or async_session_factory
    )

    try:
        citations = await search_knowledge_base(
            session_factory=session_factory,
            embedding_provider=provider,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            query=payload.query,
            top_k=payload.top_k,
        )
    except RetrievalKBNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge Base not found.",
        ) from exc
    except InvalidRetrievalQueryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except PermanentEmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search embedding service is not available.",
        ) from exc
    except TransientEmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search is temporarily unavailable.",
        ) from exc
    finally:
        if owns_provider:
            await provider.aclose()

    return KnowledgeSearchResponse(
        knowledge_base_id=kb_id,
        query=payload.query,
        citations=[
            KnowledgeSearchCitationResponse(
                document_id=c.document_id,
                document_title=c.document_title,
                version_id=c.version_id,
                chunk_id=c.chunk_id,
                chunk_index=c.chunk_index,
                heading=c.heading,
                section_number=c.section_number,
                similarity_score=c.similarity_score,
                excerpt=c.excerpt,
            )
            for c in citations
        ],
    )


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/ask",
    response_model=KnowledgeAskResponse,
    summary="Grounded RAG question answering over published Knowledge Base documents",
)
async def ask_knowledge_base_endpoint(
    request: Request,
    kb_id: UUID,
    payload: KnowledgeAskRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_READ)
        ),
    ],
) -> KnowledgeAskResponse:
    """Answer a question using published, indexed Knowledge Base chunks."""
    injected_emb = getattr(request.app.state, "embedding_provider", None)
    owns_emb = injected_emb is None
    injected_llm = getattr(request.app.state, "llm_provider", None)
    owns_llm = injected_llm is None

    embedding_provider = None
    llm_provider = None
    session_factory = (
        getattr(request.app.state, "session_factory", None) or async_session_factory
    )

    try:
        embedding_provider = (
            injected_emb
            if injected_emb is not None
            else OpenAIEmbeddingProvider.from_settings(settings)
        )
        llm_provider = (
            injected_llm
            if injected_llm is not None
            else OpenAIChatProvider.from_settings(settings)
        )

        result = await answer_knowledge_base_question(
            session_factory=session_factory,
            embedding_provider=embedding_provider,
            llm_provider=llm_provider,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            query=payload.query,
            top_k=payload.top_k,
        )
    except RetrievalKBNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge Base not found.",
        ) from exc
    except InvalidRetrievalQueryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except PermanentEmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search embedding service is not available.",
        ) from exc
    except TransientEmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search is temporarily unavailable.",
        ) from exc
    except TransientLLMError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RAG answer generation is temporarily unavailable.",
        ) from exc
    except PermanentLLMError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="RAG answer generation service is not available.",
        ) from exc
    except (InvalidLLMResponseError, RAGResponseValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="RAG answer generation returned an invalid response.",
        ) from exc
    finally:
        try:
            if owns_emb and embedding_provider is not None:
                await embedding_provider.aclose()
        finally:
            if owns_llm and llm_provider is not None:
                await llm_provider.aclose()

    return KnowledgeAskResponse(
        knowledge_base_id=kb_id,
        query=payload.query,
        claims=[
            KnowledgeAskClaimResponse(
                text=claim.text,
                citation_ids=list(claim.citation_ids),
            )
            for claim in result.claims
        ],
        citations=[
            KnowledgeAskCitationResponse(
                citation_id=c.citation_id,
                document_id=c.citation.document_id,
                document_title=c.citation.document_title,
                version_id=c.citation.version_id,
                chunk_id=c.citation.chunk_id,
                chunk_index=c.citation.chunk_index,
                heading=c.citation.heading,
                section_number=c.citation.section_number,
                similarity_score=c.citation.similarity_score,
                excerpt=c.citation.excerpt,
            )
            for c in result.citations
        ],
        insufficient_evidence=result.insufficient_evidence,
        model=result.model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
    )


def _to_transition_response(
    result: PublishingTransitionResult,
) -> KnowledgeDocumentTransitionResponse:
    return KnowledgeDocumentTransitionResponse(
        document_id=result.document_id,
        workspace_id=result.workspace_id,
        knowledge_base_id=result.knowledge_base_id,
        status=result.status,
        current_version_id=result.current_version_id,
        published_version_id=result.published_version_id,
        revision=result.revision,
        idempotent=result.idempotent,
    )


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents/{document_id}/publish",
    response_model=KnowledgeDocumentTransitionResponse,
    summary="Publish a Knowledge Document pinned to its indexed current version",
)
async def publish_knowledge_document_endpoint(
    request: Request,
    kb_id: UUID,
    document_id: UUID,
    payload: KnowledgeDocumentPublishRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH)
        ),
    ],
) -> KnowledgeDocumentTransitionResponse:
    """Publish a DRAFT or UNDER_REVIEW document."""
    session_factory = (
        getattr(request.app.state, "session_factory", None) or async_session_factory
    )
    try:
        result = await publish_knowledge_document(
            session_factory=session_factory,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            document_id=document_id,
            actor_user_id=context.user.id,
            expected_version_id=payload.expected_version_id,
            expected_revision=payload.expected_revision,
        )
    except PublishingTargetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (PublishingConflictError, InvalidPublishingTransitionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return _to_transition_response(result)


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents/{document_id}/unpublish",
    response_model=KnowledgeDocumentTransitionResponse,
    summary="Unpublish a PUBLISHED Knowledge Document back to DRAFT",
)
async def unpublish_knowledge_document_endpoint(
    request: Request,
    kb_id: UUID,
    document_id: UUID,
    payload: KnowledgeDocumentTransitionRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH)
        ),
    ],
) -> KnowledgeDocumentTransitionResponse:
    """Unpublish a PUBLISHED document back to DRAFT."""
    session_factory = (
        getattr(request.app.state, "session_factory", None) or async_session_factory
    )
    try:
        result = await unpublish_knowledge_document(
            session_factory=session_factory,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            document_id=document_id,
            actor_user_id=context.user.id,
            expected_revision=payload.expected_revision,
        )
    except PublishingTargetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (PublishingConflictError, InvalidPublishingTransitionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return _to_transition_response(result)


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents/{document_id}/archive",
    response_model=KnowledgeDocumentTransitionResponse,
    summary="Archive a Knowledge Document",
)
async def archive_knowledge_document_endpoint(
    request: Request,
    kb_id: UUID,
    document_id: UUID,
    payload: KnowledgeDocumentTransitionRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH)
        ),
    ],
) -> KnowledgeDocumentTransitionResponse:
    """Archive a DRAFT, UNDER_REVIEW, or PUBLISHED document."""
    session_factory = (
        getattr(request.app.state, "session_factory", None) or async_session_factory
    )
    try:
        result = await archive_knowledge_document(
            session_factory=session_factory,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            document_id=document_id,
            actor_user_id=context.user.id,
            expected_revision=payload.expected_revision,
        )
    except PublishingTargetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (PublishingConflictError, InvalidPublishingTransitionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return _to_transition_response(result)


@router.post(
    "/{workspace_id}/knowledge-bases/{kb_id}/documents/{document_id}/return-to-draft",
    response_model=KnowledgeDocumentTransitionResponse,
    summary="Return an UNDER_REVIEW Knowledge Document to DRAFT",
)
async def return_knowledge_document_to_draft_endpoint(
    request: Request,
    kb_id: UUID,
    document_id: UUID,
    payload: KnowledgeDocumentTransitionRequest,
    context: Annotated[
        WorkspaceContext,
        Depends(
            require_workspace_permission(WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH)
        ),
    ],
) -> KnowledgeDocumentTransitionResponse:
    """Return an UNDER_REVIEW document to DRAFT."""
    session_factory = (
        getattr(request.app.state, "session_factory", None) or async_session_factory
    )
    try:
        result = await return_knowledge_document_to_draft(
            session_factory=session_factory,
            workspace_id=context.workspace.id,
            knowledge_base_id=kb_id,
            document_id=document_id,
            actor_user_id=context.user.id,
            expected_revision=payload.expected_revision,
        )
    except PublishingTargetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (PublishingConflictError, InvalidPublishingTransitionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return _to_transition_response(result)


__all__ = ["router"]
