"""Transactional version-pinned publishing service with durable audit events."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentPublicationEvent,
    KnowledgeDocumentPublicationEventType,
    KnowledgeDocumentStatus,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
)

logger = logging.getLogger("supportflow.knowledge_publishing")


class KnowledgePublishingError(Exception):
    """Base error for Knowledge Document publishing operations."""

    def __init__(self, message: str, *, error_code: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class PublishingTargetNotFoundError(KnowledgePublishingError):
    """Raised when the Knowledge Base or document does not exist or is deleted."""

    def __init__(self, message: str = "Knowledge document not found.") -> None:
        super().__init__(message, error_code="PublishingTargetNotFound")


class PublishingConflictError(KnowledgePublishingError):
    """Raised on stale revision, stale version, or non-indexed version."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "PublishingConflict",
    ) -> None:
        super().__init__(message, error_code=error_code)


class InvalidPublishingTransitionError(KnowledgePublishingError):
    """Raised when a document status transition is not permitted."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code="InvalidPublishingTransition")


@dataclass(frozen=True, slots=True)
class PublishingTransitionResult:
    """Result of a Knowledge Document publishing state transition."""

    document_id: UUID
    workspace_id: UUID
    knowledge_base_id: UUID
    status: str
    current_version_id: UUID | None
    published_version_id: UUID | None
    revision: int
    idempotent: bool


async def _lock_kb_and_document(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    knowledge_base_id: UUID,
    document_id: UUID,
) -> KnowledgeDocument:
    """Lock KnowledgeBase -> KnowledgeDocument in strict parent-to-child order."""
    kb_id = await session.scalar(
        select(KnowledgeBase.id)
        .where(
            KnowledgeBase.id == knowledge_base_id,
            KnowledgeBase.workspace_id == workspace_id,
            KnowledgeBase.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if kb_id is None:
        raise PublishingTargetNotFoundError("Knowledge Base not found.")

    doc = await session.scalar(
        select(KnowledgeDocument)
        .where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.knowledge_base_id == knowledge_base_id,
            KnowledgeDocument.workspace_id == workspace_id,
            KnowledgeDocument.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if doc is None:
        raise PublishingTargetNotFoundError("Knowledge document not found.")
    return doc


def _to_result(
    doc: KnowledgeDocument, *, idempotent: bool
) -> PublishingTransitionResult:
    return PublishingTransitionResult(
        document_id=doc.id,
        workspace_id=doc.workspace_id,
        knowledge_base_id=doc.knowledge_base_id,
        status=str(doc.status),
        current_version_id=doc.current_version_id,
        published_version_id=doc.published_version_id,
        revision=doc.revision,
        idempotent=idempotent,
    )


async def publish_knowledge_document(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    knowledge_base_id: UUID,
    document_id: UUID,
    actor_user_id: UUID,
    expected_version_id: UUID,
    expected_revision: int,
) -> PublishingTransitionResult:
    """Publish a DRAFT or UNDER_REVIEW document pinned to its INDEXED current version."""
    async with session_factory() as session, session.begin():
        doc = await _lock_kb_and_document(
            session,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
        )

        if doc.revision != expected_revision:
            raise PublishingConflictError(
                "Document revision does not match expected_revision.",
                error_code="RevisionConflict",
            )

        if (
            doc.status == KnowledgeDocumentStatus.PUBLISHED.value
            and doc.published_version_id == expected_version_id
        ):
            return _to_result(doc, idempotent=True)

        if doc.status not in (
            KnowledgeDocumentStatus.DRAFT.value,
            KnowledgeDocumentStatus.UNDER_REVIEW.value,
            KnowledgeDocumentStatus.PUBLISHED.value,
        ):
            raise InvalidPublishingTransitionError(
                f"Cannot publish document from status {doc.status!r}."
            )

        if (
            doc.current_version_id is None
            or doc.current_version_id != expected_version_id
        ):
            raise PublishingConflictError(
                "expected_version_id does not match the document's current_version_id.",
                error_code="VersionConflict",
            )

        ver = await session.scalar(
            select(KnowledgeDocumentVersion)
            .where(
                KnowledgeDocumentVersion.id == expected_version_id,
                KnowledgeDocumentVersion.document_id == doc.id,
                KnowledgeDocumentVersion.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        if ver is None:
            raise PublishingConflictError(
                "Target document version not found.",
                error_code="VersionNotFound",
            )
        if ver.processing_status != KnowledgeProcessingStatus.INDEXED.value:
            raise PublishingConflictError(
                "Target document version is not INDEXED.",
                error_code="VersionNotIndexed",
            )

        previous_status = str(doc.status)
        now_ts = await session.scalar(select(func.now()))

        doc.status = KnowledgeDocumentStatus.PUBLISHED
        doc.published_version_id = ver.id
        doc.published_at = now_ts
        doc.published_by_user_id = actor_user_id
        doc.revision += 1

        session.add(
            KnowledgeDocumentPublicationEvent(
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                document_id=doc.id,
                version_id=ver.id,
                actor_user_id=actor_user_id,
                event_type=KnowledgeDocumentPublicationEventType.PUBLISHED.value,
                previous_status=previous_status,
                new_status=KnowledgeDocumentStatus.PUBLISHED.value,
            )
        )
        await session.flush()

        logger.info(
            "Knowledge document published",
            extra={
                "workspace_id": str(workspace_id),
                "knowledge_base_id": str(knowledge_base_id),
                "document_id": str(doc.id),
                "version_id": str(ver.id),
                "revision": doc.revision,
            },
        )
        return _to_result(doc, idempotent=False)


async def unpublish_knowledge_document(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    knowledge_base_id: UUID,
    document_id: UUID,
    actor_user_id: UUID,
    expected_revision: int,
) -> PublishingTransitionResult:
    """Unpublish a PUBLISHED document back to DRAFT, clearing published_version_id."""
    async with session_factory() as session, session.begin():
        doc = await _lock_kb_and_document(
            session,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
        )

        if doc.revision != expected_revision:
            raise PublishingConflictError(
                "Document revision does not match expected_revision.",
                error_code="RevisionConflict",
            )

        if doc.status == KnowledgeDocumentStatus.DRAFT.value:
            return _to_result(doc, idempotent=True)

        if doc.status != KnowledgeDocumentStatus.PUBLISHED.value:
            raise InvalidPublishingTransitionError(
                f"Cannot unpublish document from status {doc.status!r}."
            )

        previous_version_id = doc.published_version_id
        doc.status = KnowledgeDocumentStatus.DRAFT
        doc.published_version_id = None
        doc.published_at = None
        doc.published_by_user_id = None
        doc.revision += 1

        session.add(
            KnowledgeDocumentPublicationEvent(
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                document_id=doc.id,
                version_id=previous_version_id,
                actor_user_id=actor_user_id,
                event_type=KnowledgeDocumentPublicationEventType.UNPUBLISHED.value,
                previous_status=KnowledgeDocumentStatus.PUBLISHED.value,
                new_status=KnowledgeDocumentStatus.DRAFT.value,
            )
        )
        await session.flush()
        return _to_result(doc, idempotent=False)


async def archive_knowledge_document(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    knowledge_base_id: UUID,
    document_id: UUID,
    actor_user_id: UUID,
    expected_revision: int,
) -> PublishingTransitionResult:
    """Archive a DRAFT, UNDER_REVIEW, or PUBLISHED document."""
    async with session_factory() as session, session.begin():
        doc = await _lock_kb_and_document(
            session,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
        )

        if doc.revision != expected_revision:
            raise PublishingConflictError(
                "Document revision does not match expected_revision.",
                error_code="RevisionConflict",
            )

        if doc.status == KnowledgeDocumentStatus.ARCHIVED.value:
            return _to_result(doc, idempotent=True)

        previous_status = str(doc.status)
        previous_version_id = doc.published_version_id
        doc.status = KnowledgeDocumentStatus.ARCHIVED
        doc.published_version_id = None
        doc.published_at = None
        doc.published_by_user_id = None
        doc.revision += 1

        session.add(
            KnowledgeDocumentPublicationEvent(
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                document_id=doc.id,
                version_id=previous_version_id,
                actor_user_id=actor_user_id,
                event_type=KnowledgeDocumentPublicationEventType.ARCHIVED.value,
                previous_status=previous_status,
                new_status=KnowledgeDocumentStatus.ARCHIVED.value,
            )
        )
        await session.flush()
        return _to_result(doc, idempotent=False)


async def return_knowledge_document_to_draft(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    knowledge_base_id: UUID,
    document_id: UUID,
    actor_user_id: UUID,
    expected_revision: int,
) -> PublishingTransitionResult:
    """Return an UNDER_REVIEW document to DRAFT without recording an unpublished event."""
    async with session_factory() as session, session.begin():
        doc = await _lock_kb_and_document(
            session,
            workspace_id=workspace_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
        )

        if doc.revision != expected_revision:
            raise PublishingConflictError(
                "Document revision does not match expected_revision.",
                error_code="RevisionConflict",
            )

        if doc.status == KnowledgeDocumentStatus.DRAFT.value:
            return _to_result(doc, idempotent=True)

        if doc.status != KnowledgeDocumentStatus.UNDER_REVIEW.value:
            raise InvalidPublishingTransitionError(
                f"Cannot return document to draft from status {doc.status!r}."
            )

        doc.status = KnowledgeDocumentStatus.DRAFT
        doc.revision += 1

        session.add(
            KnowledgeDocumentPublicationEvent(
                workspace_id=workspace_id,
                knowledge_base_id=knowledge_base_id,
                document_id=doc.id,
                version_id=doc.current_version_id,
                actor_user_id=actor_user_id,
                event_type=KnowledgeDocumentPublicationEventType.RETURNED_TO_DRAFT.value,
                previous_status=KnowledgeDocumentStatus.UNDER_REVIEW.value,
                new_status=KnowledgeDocumentStatus.DRAFT.value,
            )
        )
        await session.flush()
        return _to_result(doc, idempotent=False)
