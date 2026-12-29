"""Offline API tests for Knowledge Base document uploads."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import Update
from sqlalchemy.sql.elements import BindParameter, Null
from sqlalchemy.sql.functions import FunctionElement

import app.api.knowledge_documents as route_module
import app.services.knowledge_document_upload as upload_service
from app.api.deps import WorkspaceContext, get_current_workspace_context
from app.db.session import get_db_session
from app.main import app
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
)
from app.models.knowledge_upload import (
    KnowledgeDocumentUploadOperation,
    KnowledgeDocumentUploadOperationStatus,
)
from app.models.membership import (
    MembershipStatus,
    WorkspaceMembership,
    WorkspaceRole,
)
from app.models.user import User
from app.models.workspace import Workspace
from app.services.knowledge_document_upload import DuplicateDocumentSlugError
from app.services.storage import StorageBackend, StoredObjectMetadata
from app.services.storage.exceptions import (
    StorageIntegrityError,
    StorageOperationError,
)

pytestmark = pytest.mark.unit

PDF_BYTES = b"%PDF-1.4\nKnowledge Base upload test\n"
STORAGE_KEY = "knowledge-documents/0123456789abcdef"


def make_context(role: WorkspaceRole) -> WorkspaceContext:
    """Create an authenticated workspace context without database access."""

    suffix = uuid4().hex[:12]

    workspace = Workspace(
        name="Upload API Test Workspace",
        slug=f"upload-api-{suffix}",
    )

    user = User(
        email=f"upload-{suffix}@example.com",
        full_name="Upload API Test User",
        is_active=True,
        is_verified=True,
    )

    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=role,
        status=MembershipStatus.ACTIVE,
    )

    return WorkspaceContext(
        workspace=workspace,
        membership=membership,
        user=user,
    )


@pytest.fixture
def admin_context() -> WorkspaceContext:
    return make_context(WorkspaceRole.ADMIN)


@pytest.fixture
def knowledge_base(admin_context: WorkspaceContext) -> KnowledgeBase:
    suffix = uuid4().hex[:12]

    return KnowledgeBase(
        workspace_id=admin_context.workspace.id,
        name="Upload API Knowledge Base",
        slug=f"upload-kb-{suffix}",
    )


def _eval_sql_value(expr: object, *, db_now: datetime) -> object:
    if isinstance(expr, Null):
        return None
    if isinstance(expr, BindParameter):
        return expr.value
    if isinstance(expr, FunctionElement):
        return db_now
    if hasattr(expr, "left") and isinstance(
        getattr(expr, "left", None), FunctionElement
    ):
        return db_now + expr.right.value
    return expr


def _apply_conditional_op_update(
    stmt: Update,
    operations: dict[UUID, KnowledgeDocumentUploadOperation],
    *,
    db_now: datetime,
) -> UUID | None:
    """Evaluate conditional operation UPDATE ... WHERE ... RETURNING id in tests."""

    params = stmt.compile(dialect=postgresql.dialect()).params
    op_id = params["id_1"]
    ws_id = params["workspace_id_1"]
    raw_status = params["status_1"]
    allowed_statuses = (
        tuple(raw_status)
        if isinstance(raw_status, (list, tuple, set))
        else (raw_status,)
    )
    expected_token = params["upload_lease_token_1"]

    op = operations.get(op_id)
    if op is None:
        return None
    if (
        op.workspace_id != ws_id
        or op.status not in allowed_statuses
        or op.upload_lease_token != expected_token
        or op.recovery_lease_token is not None
    ):
        return None

    for col, expr in stmt._values.items():
        setattr(op, col.key, _eval_sql_value(expr, db_now=db_now))
    return op.id


@pytest.fixture
def mock_db(
    knowledge_base: KnowledgeBase,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncMock:
    """Mock the database session and evaluate operation queries/updates accurately."""

    operations: dict[UUID, KnowledgeDocumentUploadOperation] = {}
    db = AsyncMock(spec=AsyncSession)
    db.operations = operations  # type: ignore[attr-defined]

    def _track_add(obj: object) -> None:
        if isinstance(obj, KnowledgeDocumentUploadOperation):
            operations[obj.id] = obj

    db.add = MagicMock(side_effect=_track_add)
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()

    async def _execute(stmt: object) -> MagicMock:
        result = MagicMock()
        db_now = datetime.now(UTC)
        if isinstance(stmt, Update):
            result.scalar_one_or_none.return_value = _apply_conditional_op_update(
                stmt,
                operations,
                db_now=db_now,
            )
            return result

        col_desc = stmt.column_descriptions[0]  # type: ignore[attr-defined]
        entity = col_desc["entity"]
        if entity is KnowledgeBase:
            result.scalar_one_or_none.return_value = knowledge_base
            return result
        if entity is KnowledgeDocumentUploadOperation and col_desc["name"] == "id":
            params = stmt.compile(dialect=postgresql.dialect()).params  # type: ignore[attr-defined]
            op = operations.get(params["id_1"])
            if (
                op is not None
                and op.workspace_id == params["workspace_id_1"]
                and op.status == params["status_1"]
                and op.upload_lease_token == params["upload_lease_token_1"]
                and op.recovery_lease_token is None
            ):
                result.scalar_one_or_none.return_value = op.id
            else:
                result.scalar_one_or_none.return_value = None
            return result

        result.scalar_one_or_none.return_value = None
        return result

    db.execute = AsyncMock(side_effect=_execute)

    fresh_session = AsyncMock(spec=AsyncSession)
    fresh_session.execute = AsyncMock(side_effect=_execute)
    fresh_session.commit = AsyncMock()
    fresh_session.rollback = AsyncMock()
    fresh_cm = MagicMock()
    fresh_cm.__aenter__ = AsyncMock(return_value=fresh_session)
    fresh_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(
        upload_service,
        "async_session_factory",
        MagicMock(return_value=fresh_cm),
    )

    return db


@pytest.fixture
def mock_storage() -> AsyncMock:
    """Mock the private storage backend."""

    storage = AsyncMock(spec=StorageBackend)

    async def fake_put(
        chunks,
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        return StoredObjectMetadata(
            storage_key=storage_key or STORAGE_KEY,
            size_bytes=len(PDF_BYTES),
            sha256="a" * 64,
        )

    storage.put = AsyncMock(side_effect=fake_put)
    storage.delete = AsyncMock()

    return storage


@pytest.fixture
def client(mock_storage: AsyncMock):
    """Create a TestClient without starting external services."""

    previous_overrides = app.dependency_overrides.copy()
    had_storage = hasattr(app.state, "storage")
    previous_storage = getattr(app.state, "storage", None)

    app.dependency_overrides.clear()
    app.state.storage = mock_storage

    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

        if had_storage:
            app.state.storage = previous_storage
        else:
            delattr(app.state, "storage")


def install_context(
    context: WorkspaceContext,
    db: AsyncSession,
) -> None:
    """Override workspace authentication and database dependencies."""

    async def override_context(workspace_id: UUID) -> WorkspaceContext:
        assert workspace_id == context.workspace.id
        return context

    async def override_db():
        yield db

    app.dependency_overrides[get_current_workspace_context] = override_context
    app.dependency_overrides[get_db_session] = override_db


def install_db_only(db: AsyncSession) -> None:
    """Override only the database dependency."""

    async def override_db():
        yield db

    app.dependency_overrides[get_db_session] = override_db


def upload_document(
    client: TestClient,
    context: WorkspaceContext,
    knowledge_base: KnowledgeBase,
    db: AsyncSession,
    *,
    content: bytes = PDF_BYTES,
    filename: str = "policy.pdf",
    data: dict[str, str] | None = None,
):
    """Submit a multipart upload request."""

    install_context(context, db)

    form_data = (
        data
        if data is not None
        else {
            "title": "Returns Policy",
            "slug": "returns-policy",
            "category": "Returns",
            "version_label": "v1.0",
            "summary": "Returns information",
            "tags": "returns,shipping",
            "change_summary": "Initial upload",
        }
    )

    return client.post(
        (
            f"/api/v1/workspaces/{context.workspace.id}"
            f"/knowledge-bases/{knowledge_base.id}/documents"
        ),
        data=form_data,
        files={
            "file": (
                filename,
                content,
                "application/pdf",
            )
        },
    )


class TestKnowledgeDocumentUploadAPI:
    """Verify upload API behavior without external services."""

    def test_admin_can_upload_document(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
    ) -> None:
        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 201

        body = response.json()
        assert body["title"] == "Returns Policy"
        assert body["slug"] == "returns-policy"
        assert body["version"]["version_number"] == 1

        # Internal storage and processing information must not be exposed.
        assert "storage_key" not in body
        assert "current_version_id" not in body
        assert "created_by_user_id" not in body

        assert "storage_key" not in body["version"]
        assert "source_file_sha256" not in body["version"]
        assert "extracted_text" not in body["version"]
        assert "processing_error" not in body["version"]

        mock_storage.put.assert_awaited_once()
        assert mock_db.commit.await_count == 3

    def test_agent_without_upload_permission_is_forbidden(
        self,
        client: TestClient,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
    ) -> None:
        agent_context = make_context(WorkspaceRole.AGENT)

        response = upload_document(
            client,
            agent_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 403
        mock_storage.put.assert_not_awaited()
        mock_db.add.assert_not_called()

    def test_unauthenticated_request_is_rejected(
        self,
        client: TestClient,
        mock_db: AsyncMock,
    ) -> None:
        install_db_only(mock_db)

        response = client.post(
            (f"/api/v1/workspaces/{uuid4()}/knowledge-bases/{uuid4()}/documents"),
            data={
                "title": "Returns Policy",
                "slug": "returns-policy",
                "category": "Returns",
                "version_label": "v1.0",
            },
            files={"file": ("policy.pdf", PDF_BYTES, "application/pdf")},
        )

        assert response.status_code == 401

    def test_invalid_document_returns_422(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
    ) -> None:
        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
            content=b"not a valid PDF",
        )

        assert response.status_code == 422
        mock_storage.put.assert_not_awaited()

    def test_oversized_document_returns_413(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            route_module,
            "settings",
            SimpleNamespace(DOCUMENT_STORAGE_MAX_FILE_BYTES=64),
        )

        oversized_pdf = b"%PDF-1.4\n" + b"x" * 100

        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
            content=oversized_pdf,
        )

        assert response.status_code == 413
        mock_storage.put.assert_not_awaited()

    def test_missing_knowledge_base_returns_404(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
    ) -> None:
        query_result = MagicMock()
        query_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=query_result)

        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 404
        mock_storage.put.assert_not_awaited()

    def test_storage_unavailable_returns_503(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        mock_storage.put.side_effect = StorageOperationError("Storage unavailable")

        fresh_session = AsyncMock(spec=AsyncSession)

        async def _fresh_execute(stmt: object) -> MagicMock:
            result = MagicMock()
            assert isinstance(stmt, Update)
            result.scalar_one_or_none.return_value = _apply_conditional_op_update(
                stmt,
                mock_db.operations,  # type: ignore[attr-defined]
                db_now=datetime.now(UTC),
            )
            return result

        fresh_session.execute = AsyncMock(side_effect=_fresh_execute)
        fresh_session.commit = AsyncMock()
        fresh_session.rollback = AsyncMock()
        fresh_cm = MagicMock()
        fresh_cm.__aenter__ = AsyncMock(return_value=fresh_session)
        fresh_cm.__aexit__ = AsyncMock(return_value=False)
        monkeypatch.setattr(
            upload_service,
            "async_session_factory",
            MagicMock(return_value=fresh_cm),
        )

        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 503
        added_objects = [call.args[0] for call in mock_db.add.call_args_list]
        assert len(added_objects) == 1
        assert isinstance(added_objects[0], KnowledgeDocumentUploadOperation)
        added_op = added_objects[0]
        assert not any(isinstance(obj, KnowledgeDocument) for obj in added_objects)
        assert not any(
            isinstance(obj, KnowledgeDocumentVersion) for obj in added_objects
        )
        assert added_op.status == KnowledgeDocumentUploadOperationStatus.CLEANUP_PENDING
        assert added_op.last_error_code == "StorageOperationError"
        assert added_op.upload_lease_token is None
        assert added_op.upload_lease_expires_at is None
        fresh_session.commit.assert_awaited_once()

    def test_viewer_without_upload_permission_is_forbidden(
        self,
        client: TestClient,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
    ) -> None:
        viewer_context = make_context(WorkspaceRole.VIEWER)

        response = upload_document(
            client,
            viewer_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 403
        mock_storage.put.assert_not_awaited()
        mock_db.add.assert_not_called()

    def test_missing_required_metadata_returns_422(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        mock_storage: AsyncMock,
    ) -> None:
        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
            data={
                "title": "Returns Policy",
                "slug": "returns-policy",
                "category": "Returns",
            },
        )

        assert response.status_code == 422
        mock_storage.put.assert_not_awaited()
        mock_db.add.assert_not_called()

    def test_duplicate_document_slug_returns_409(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        service_mock = AsyncMock(
            side_effect=DuplicateDocumentSlugError("Duplicate document slug")
        )

        monkeypatch.setattr(
            route_module,
            "create_uploaded_knowledge_document",
            service_mock,
        )

        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 409
        service_mock.assert_awaited_once()

    def test_storage_integrity_failure_returns_500(
        self,
        client: TestClient,
        admin_context: WorkspaceContext,
        knowledge_base: KnowledgeBase,
        mock_db: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        service_mock = AsyncMock(
            side_effect=StorageIntegrityError(
                "Stored object integrity verification failed"
            )
        )

        monkeypatch.setattr(
            route_module,
            "create_uploaded_knowledge_document",
            service_mock,
        )

        response = upload_document(
            client,
            admin_context,
            knowledge_base,
            mock_db,
        )

        assert response.status_code == 500
        service_mock.assert_awaited_once()
