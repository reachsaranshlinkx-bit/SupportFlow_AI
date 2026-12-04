"""PostgreSQL API integration tests for Knowledge Base document uploads."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import WorkspaceContext, get_current_workspace_context
from app.db.session import get_db_session
from app.main import app
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeProcessingStatus,
    KnowledgeSourceType,
)
from app.models.membership import (
    MembershipStatus,
    WorkspaceMembership,
    WorkspaceRole,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.services.storage import LocalStorage

pytestmark = pytest.mark.integration

PDF_BYTES = b"%PDF-1.4\nSupportFlow API integration test\n"


async def create_api_test_records(
    db: AsyncSession,
    *,
    role: WorkspaceRole = WorkspaceRole.ADMIN,
) -> tuple[WorkspaceContext, KnowledgeBase]:
    """Create a workspace, admin membership and Knowledge Base."""

    suffix = uuid4().hex[:12]

    workspace = Workspace(
        name="Knowledge API Integration Workspace",
        slug=f"knowledge-api-ws-{suffix}",
    )
    db.add(workspace)
    await db.flush()

    user = User(
        email=f"knowledge-api-{suffix}@example.com",
        full_name="Knowledge API Integration User",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    await db.flush()

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=role,
        status=MembershipStatus.ACTIVE,
    )
    db.add(membership)
    await db.flush()

    knowledge_base = KnowledgeBase(
        workspace_id=workspace.id,
        name="Knowledge API Integration KB",
        slug=f"knowledge-api-kb-{suffix}",
    )
    db.add(knowledge_base)
    await db.flush()

    context = WorkspaceContext(
        workspace=workspace,
        membership=membership,
        user=user,
    )

    return context, knowledge_base


async def post_upload_request(
    *,
    context: WorkspaceContext,
    knowledge_base_id: UUID,
    db: AsyncSession,
    storage: LocalStorage,
    slug: str,
) -> Response:
    """Submit an authenticated multipart upload through the real API."""

    previous_overrides = app.dependency_overrides.copy()
    had_storage = hasattr(app.state, "storage")
    previous_storage = getattr(app.state, "storage", None)

    async def override_context(workspace_id: UUID) -> WorkspaceContext:
        assert workspace_id == context.workspace.id
        return context

    async def override_db():
        yield db

    app.dependency_overrides[get_current_workspace_context] = override_context
    app.dependency_overrides[get_db_session] = override_db
    app.state.storage = storage

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            return await client.post(
                (
                    f"/api/v1/workspaces/{context.workspace.id}"
                    f"/knowledge-bases/{knowledge_base_id}/documents"
                ),
                data={
                    "title": "Returns Policy",
                    "slug": slug,
                    "category": "Returns",
                    "version_label": "v1.0",
                    "summary": "API integration test document",
                    "tags": "returns,shipping",
                    "change_summary": "Initial upload",
                },
                files={
                    "file": (
                        "returns-policy.pdf",
                        PDF_BYTES,
                        "application/pdf",
                    )
                },
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

        if had_storage:
            app.state.storage = previous_storage
        else:
            delattr(app.state, "storage")


@pytest.mark.asyncio
async def test_admin_uploads_document_through_api(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    """Verify HTTP upload, PostgreSQL persistence and private storage."""

    context, knowledge_base = await create_api_test_records(db_session)

    storage = LocalStorage(root=tmp_path / "private-documents")

    previous_overrides = app.dependency_overrides.copy()
    had_storage = hasattr(app.state, "storage")
    previous_storage = getattr(app.state, "storage", None)

    async def override_context(workspace_id: UUID) -> WorkspaceContext:
        assert workspace_id == context.workspace.id
        return context

    async def override_db():
        yield db_session

    app.dependency_overrides[get_current_workspace_context] = override_context
    app.dependency_overrides[get_db_session] = override_db
    app.state.storage = storage

    slug = f"returns-policy-{uuid4().hex[:12]}"

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                (
                    f"/api/v1/workspaces/{context.workspace.id}"
                    f"/knowledge-bases/{knowledge_base.id}/documents"
                ),
                data={
                    "title": "Returns Policy",
                    "slug": slug,
                    "category": "Returns",
                    "version_label": "v1.0",
                    "summary": "API integration test document",
                    "tags": "returns,shipping",
                    "change_summary": "Initial upload",
                },
                files={
                    "file": (
                        "returns-policy.pdf",
                        PDF_BYTES,
                        "application/pdf",
                    )
                },
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

        if had_storage:
            app.state.storage = previous_storage
        else:
            delattr(app.state, "storage")

    assert response.status_code == 201, response.text

    body = response.json()

    assert body["title"] == "Returns Policy"
    assert body["slug"] == slug
    assert body["version"]["version_number"] == 1

    # Internal storage and processing details must remain private.
    assert "storage_key" not in body
    assert "current_version_id" not in body
    assert "storage_key" not in body["version"]
    assert "source_file_sha256" not in body["version"]
    assert "extracted_text" not in body["version"]
    assert "processing_error" not in body["version"]

    # Verify the parent document in PostgreSQL.
    document_result = await db_session.execute(
        select(KnowledgeDocument).where(
            KnowledgeDocument.workspace_id == context.workspace.id,
            KnowledgeDocument.knowledge_base_id == knowledge_base.id,
            KnowledgeDocument.slug == slug,
        )
    )
    document = document_result.scalar_one()

    # Verify its first version in PostgreSQL.
    version_result = await db_session.execute(
        select(KnowledgeDocumentVersion).where(
            KnowledgeDocumentVersion.workspace_id == context.workspace.id,
            KnowledgeDocumentVersion.document_id == document.id,
        )
    )
    version = version_result.scalar_one()

    assert document.current_version_id == version.id
    assert document.title == "Returns Policy"

    assert version.version_number == 1
    assert version.source_type == KnowledgeSourceType.UPLOAD
    assert version.processing_status == KnowledgeProcessingStatus.PENDING
    assert version.size_bytes == len(PDF_BYTES)
    assert version.original_filename == "returns-policy.pdf"

    # Verify the actual private file.
    assert await storage.exists(version.storage_key)

    stored_chunks = [chunk async for chunk in storage.open_read(version.storage_key)]
    assert b"".join(stored_chunks) == PDF_BYTES


@pytest.mark.asyncio
async def test_cross_workspace_upload_returns_404(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    """Verify an Admin cannot upload into another workspace's KB."""

    context_a, _ = await create_api_test_records(db_session)
    context_b, knowledge_base_b = await create_api_test_records(db_session)

    storage_root = tmp_path / "private-documents"
    storage = LocalStorage(root=storage_root)

    response = await post_upload_request(
        context=context_a,
        knowledge_base_id=knowledge_base_b.id,
        db=db_session,
        storage=storage,
        slug=f"foreign-document-{uuid4().hex[:12]}",
    )

    assert response.status_code == 404

    # The upload must never reach private storage.
    assert not (storage_root / "knowledge-documents").exists()

    # No document should have been created in Workspace A.
    result = await db_session.scalars(
        select(KnowledgeDocument).where(
            KnowledgeDocument.workspace_id == context_a.workspace.id,
        )
    )
    assert result.all() == []

    # Ensure the target KB really belongs to Workspace B.
    assert knowledge_base_b.workspace_id == context_b.workspace.id
    assert context_a.workspace.id != context_b.workspace.id


@pytest.mark.asyncio
async def test_agent_upload_returns_403(
    db_session: AsyncSession,
    tmp_path,
) -> None:
    """Verify an Agent cannot upload into their own workspace's KB."""

    agent_context, knowledge_base = await create_api_test_records(
        db_session,
        role=WorkspaceRole.AGENT,
    )

    storage_root = tmp_path / "private-documents"
    storage = LocalStorage(root=storage_root)

    response = await post_upload_request(
        context=agent_context,
        knowledge_base_id=knowledge_base.id,
        db=db_session,
        storage=storage,
        slug=f"agent-document-{uuid4().hex[:12]}",
    )

    assert response.status_code == 403

    # Authorization must reject the request before file storage.
    assert not (storage_root / "knowledge-documents").exists()

    result = await db_session.scalars(
        select(KnowledgeDocument).where(
            KnowledgeDocument.workspace_id == agent_context.workspace.id,
        )
    )
    assert result.all() == []
