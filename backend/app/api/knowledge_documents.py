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
    Request,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceContext, require_workspace_permission
from app.core.config import settings
from app.core.permissions import WorkspacePermission
from app.db.session import get_db_session
from app.schemas.knowledge import (
    KnowledgeDocumentUploadForm,
    KnowledgeDocumentUploadResponse,
)
from app.services.document_validation import (
    DocumentValidationError,
    FileTooLargeValidationError,
)
from app.services.knowledge_document_upload import (
    DuplicateDocumentSlugError,
    KnowledgeBaseNotFoundError,
    create_uploaded_knowledge_document,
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


__all__ = ["router"]
