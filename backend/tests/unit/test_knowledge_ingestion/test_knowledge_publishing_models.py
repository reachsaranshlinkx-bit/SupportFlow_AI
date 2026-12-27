"""Unit tests for Batch 6C-1 publishing permissions and SQLAlchemy models."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.permissions import (
    WorkspacePermission,
    WorkspaceRole,
    has_workspace_permission,
)
from app.models.knowledge import (
    KnowledgeDocument,
    KnowledgeDocumentPublicationEvent,
    KnowledgeDocumentPublicationEventType,
    KnowledgeDocumentStatus,
)


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (WorkspaceRole.VIEWER, False),
        (WorkspaceRole.AGENT, False),
        (WorkspaceRole.ADMIN, True),
        (WorkspaceRole.OWNER, True),
    ],
)
def test_knowledge_document_publish_permission_for_admin_and_owner_only(
    role: WorkspaceRole,
    expected: bool,
) -> None:
    assert (
        has_workspace_permission(role, WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH)
        is expected
    )


def test_knowledge_document_revision_defaults_to_one() -> None:
    doc = KnowledgeDocument(
        workspace_id=uuid4(),
        knowledge_base_id=uuid4(),
        display_id="DOC-1",
        title="Test Doc",
        slug="test-doc",
        category="general",
    )
    assert doc.revision == 1
    assert doc.status == KnowledgeDocumentStatus.DRAFT
    assert doc.published_version_id is None
    assert doc.published_at is None
    assert doc.published_by_user_id is None


def test_publication_event_model_and_constraints() -> None:
    event = KnowledgeDocumentPublicationEvent(
        workspace_id=uuid4(),
        knowledge_base_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
        actor_user_id=uuid4(),
        event_type=KnowledgeDocumentPublicationEventType.PUBLISHED.value,
        previous_status=KnowledgeDocumentStatus.DRAFT.value,
        new_status=KnowledgeDocumentStatus.PUBLISHED.value,
    )
    assert event.event_type == "published"

    constraint_names = {
        c.name
        for c in KnowledgeDocument.__table__.constraints
        if getattr(c, "name", None)
    }
    assert "fk_knowledge_documents_published_version" in constraint_names
    assert "ck_knowledge_documents_published_version_consistency" in constraint_names
    assert "ck_knowledge_documents_revision_positive" in constraint_names
