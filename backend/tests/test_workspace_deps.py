"""Offline Unit Tests for Workspace Authorization Dependencies (Milestone 5 Step 3).

Covers:
- WorkspaceContext dataclass properties
- get_current_workspace_context dependency:
  - Verified active member resolves WorkspaceContext
  - Unverified user rejected with HTTP 403 ("Email verification required")
  - Inactive user rejected with HTTP 403 ("Inactive user account")
  - Nonexistent workspace returns HTTP 404 ("Workspace not found")
  - Non-member accessing foreign workspace returns HTTP 404 ("Workspace not found")
  - Soft-deleted workspace returns HTTP 404 ("Workspace not found")
  - Invited membership returns HTTP 403 ("Invitation must be accepted before accessing workspace")
  - Suspended membership returns HTTP 403 ("Workspace membership is suspended")
- require_workspace_permission dependency factory:
  - Active member with permission allowed
  - Active member without permission rejected with HTTP 403 ("Insufficient workspace permissions")
  - Role hierarchy evaluation for Owner, Admin, Agent, and Viewer
- FastAPI TestClient integration over HTTP pipeline verifying:
  - Missing and malformed tokens return HTTP 401 with WWW-Authenticate: Bearer
  - Status codes and error details conform to M4 and M5 specifications
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    WorkspaceContext,
    get_current_active_user,
    get_current_user,
    get_current_verified_user,
    get_current_workspace_context,
    require_workspace_permission,
)
from app.api.workspaces import (
    PG_UNIQUE_VIOLATION_CODE,
    is_pg_unique_violation,
    update_member_role,
)
from app.core.config import settings
from app.core.permissions import WorkspacePermission
from app.core.token import create_access_token, get_jwt_signing_key
from app.db.session import get_db_session
from app.models.membership import MembershipStatus, WorkspaceMembership, WorkspaceRole
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.workspace import MemberUpdateRoleRequest

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _mock_db_with_workspace_membership(
    membership: WorkspaceMembership | None,
    workspace: Workspace | None,
) -> AsyncMock:
    """Create a mock AsyncSession returning the specified (membership, workspace) row."""
    mock_db = AsyncMock(spec=AsyncSession)
    mock_result = MagicMock()
    if membership is not None and workspace is not None:
        mock_result.first.return_value = (membership, workspace)
    else:
        mock_result.first.return_value = None
    mock_db.execute.return_value = mock_result
    return mock_db


@pytest.fixture
def verified_user() -> User:
    """Fixture providing an active and verified user in memory."""
    return User(
        id=uuid.uuid4(),
        email="verified@example.com",
        full_name="Verified User",
        is_active=True,
        is_verified=True,
    )


@pytest.fixture
def unverified_user() -> User:
    """Fixture providing an active but unverified user in memory."""
    return User(
        id=uuid.uuid4(),
        email="unverified@example.com",
        full_name="Unverified User",
        is_active=True,
        is_verified=False,
    )


@pytest.fixture
def inactive_user() -> User:
    """Fixture providing an inactive user in memory."""
    return User(
        id=uuid.uuid4(),
        email="inactive@example.com",
        full_name="Inactive User",
        is_active=False,
        is_verified=True,
    )


@pytest.fixture
def live_workspace() -> Workspace:
    """Fixture providing an active workspace model in memory."""
    return Workspace(
        id=uuid.uuid4(),
        name="Acme Support",
        slug="acme-support",
        deleted_at=None,
    )


@pytest.fixture
def soft_deleted_workspace() -> Workspace:
    """Fixture providing a soft-deleted workspace in memory."""
    return Workspace(
        id=uuid.uuid4(),
        name="Deleted Workspace",
        slug="deleted-workspace",
        deleted_at=datetime.now(timezone.utc),
    )


def _create_membership(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: WorkspaceRole = WorkspaceRole.OWNER,
    status: MembershipStatus = MembershipStatus.ACTIVE,
) -> WorkspaceMembership:
    """Helper to construct in-memory WorkspaceMembership."""
    return WorkspaceMembership(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        status=status,
        joined_at=datetime.now(timezone.utc) if status == MembershipStatus.ACTIVE else None,
    )


# ---------------------------------------------------------------------------
# Direct Async Unit Tests for get_current_workspace_context
# ---------------------------------------------------------------------------


class TestGetCurrentWorkspaceContext:
    """Unit tests for get_current_workspace_context dependency."""

    @pytest.mark.asyncio
    async def test_verified_active_member_resolves_context(
        self,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Active member with verified account resolves valid WorkspaceContext."""
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        mock_db = _mock_db_with_workspace_membership(membership, live_workspace)

        context = await get_current_workspace_context(
            workspace_id=live_workspace.id,
            current_user=verified_user,
            db=mock_db,
        )

        assert isinstance(context, WorkspaceContext)
        assert context.workspace == live_workspace
        assert context.membership == membership
        assert context.user == verified_user

    @pytest.mark.asyncio
    async def test_nonexistent_workspace_returns_404(
        self,
        verified_user: User,
    ) -> None:
        """Query returning no rows raises 404 with 'Workspace not found'."""
        target_ws_id = uuid.uuid4()
        mock_db = _mock_db_with_workspace_membership(None, None)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_workspace_context(
                workspace_id=target_ws_id,
                current_user=verified_user,
                db=mock_db,
            )

        exc = exc_info.value
        assert exc.status_code == status.HTTP_404_NOT_FOUND
        assert exc.detail == "Workspace not found"

    @pytest.mark.asyncio
    async def test_foreign_workspace_non_member_returns_404(
        self,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """User accessing a workspace they are not a member of receives 404 (anti-IDOR)."""
        mock_db = _mock_db_with_workspace_membership(None, None)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_workspace_context(
                workspace_id=live_workspace.id,
                current_user=verified_user,
                db=mock_db,
            )

        exc = exc_info.value
        assert exc.status_code == status.HTTP_404_NOT_FOUND
        assert exc.detail == "Workspace not found"

    @pytest.mark.asyncio
    async def test_soft_deleted_workspace_returns_404(
        self,
        verified_user: User,
        soft_deleted_workspace: Workspace,
    ) -> None:
        """Soft-deleted workspace returns 404 even if membership exists."""
        membership = _create_membership(
            workspace_id=soft_deleted_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        mock_db = _mock_db_with_workspace_membership(membership, soft_deleted_workspace)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_workspace_context(
                workspace_id=soft_deleted_workspace.id,
                current_user=verified_user,
                db=mock_db,
            )

        exc = exc_info.value
        assert exc.status_code == status.HTTP_404_NOT_FOUND
        assert exc.detail == "Workspace not found"

    @pytest.mark.asyncio
    async def test_invited_membership_returns_403(
        self,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Invited membership returns 403 Forbidden with exact instruction."""
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.INVITED,
        )
        mock_db = _mock_db_with_workspace_membership(membership, live_workspace)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_workspace_context(
                workspace_id=live_workspace.id,
                current_user=verified_user,
                db=mock_db,
            )

        exc = exc_info.value
        assert exc.status_code == status.HTTP_403_FORBIDDEN
        assert exc.detail == "Invitation must be accepted before accessing workspace"

    @pytest.mark.asyncio
    async def test_suspended_membership_returns_403(
        self,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Suspended membership returns 403 Forbidden immediately."""
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.SUSPENDED,
        )
        mock_db = _mock_db_with_workspace_membership(membership, live_workspace)

        with pytest.raises(HTTPException) as exc_info:
            await get_current_workspace_context(
                workspace_id=live_workspace.id,
                current_user=verified_user,
                db=mock_db,
            )

        exc = exc_info.value
        assert exc.status_code == status.HTTP_403_FORBIDDEN
        assert exc.detail == "Workspace membership is suspended"

    @pytest.mark.asyncio
    async def test_unverified_user_rejected_by_dependency(
        self,
        unverified_user: User,
    ) -> None:
        """Unverified user is rejected with 403 Forbidden before workspace lookup."""
        with pytest.raises(HTTPException) as exc_info:
            await get_current_verified_user(current_user=unverified_user)

        exc = exc_info.value
        assert exc.status_code == status.HTTP_403_FORBIDDEN
        assert exc.detail == "Email verification required"


# ---------------------------------------------------------------------------
# Direct Unit Tests for require_workspace_permission
# ---------------------------------------------------------------------------


class TestRequireWorkspacePermission:
    """Unit tests for require_workspace_permission dependency factory."""

    @pytest.fixture
    def active_context_factory(
        self,
        verified_user: User,
        live_workspace: Workspace,
    ):
        """Factory creating WorkspaceContext with a designated role."""
        def _build(role: WorkspaceRole) -> WorkspaceContext:
            membership = _create_membership(
                workspace_id=live_workspace.id,
                user_id=verified_user.id,
                role=role,
                status=MembershipStatus.ACTIVE,
            )
            return WorkspaceContext(
                workspace=live_workspace,
                membership=membership,
                user=verified_user,
            )

        return _build

    def test_owner_granted_workspace_delete(
        self,
        active_context_factory,
    ) -> None:
        """Owner possesses WORKSPACE_DELETE permission."""
        context = active_context_factory(WorkspaceRole.OWNER)
        checker = require_workspace_permission(WorkspacePermission.WORKSPACE_DELETE)
        resolved = checker(context=context)
        assert resolved == context

    def test_admin_denied_workspace_delete(
        self,
        active_context_factory,
    ) -> None:
        """Admin is denied WORKSPACE_DELETE permission with 403."""
        context = active_context_factory(WorkspaceRole.ADMIN)
        checker = require_workspace_permission(WorkspacePermission.WORKSPACE_DELETE)
        with pytest.raises(HTTPException) as exc_info:
            checker(context=context)
        exc = exc_info.value
        assert exc.status_code == status.HTTP_403_FORBIDDEN
        assert exc.detail == "Insufficient workspace permissions"

    def test_admin_granted_workspace_update(
        self,
        active_context_factory,
    ) -> None:
        """Admin possesses WORKSPACE_UPDATE permission."""
        context = active_context_factory(WorkspaceRole.ADMIN)
        checker = require_workspace_permission(WorkspacePermission.WORKSPACE_UPDATE)
        resolved = checker(context=context)
        assert resolved == context

    def test_agent_denied_workspace_update(
        self,
        active_context_factory,
    ) -> None:
        """Agent is denied WORKSPACE_UPDATE permission with 403."""
        context = active_context_factory(WorkspaceRole.AGENT)
        checker = require_workspace_permission(WorkspacePermission.WORKSPACE_UPDATE)
        with pytest.raises(HTTPException) as exc_info:
            checker(context=context)
        assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN

    def test_agent_granted_ticket_create(
        self,
        active_context_factory,
    ) -> None:
        """Agent possesses TICKET_CREATE permission."""
        context = active_context_factory(WorkspaceRole.AGENT)
        checker = require_workspace_permission(WorkspacePermission.TICKET_CREATE)
        assert checker(context=context) == context

    def test_viewer_denied_ticket_create(
        self,
        active_context_factory,
    ) -> None:
        """Viewer is denied TICKET_CREATE permission with 403."""
        context = active_context_factory(WorkspaceRole.VIEWER)
        checker = require_workspace_permission(WorkspacePermission.TICKET_CREATE)
        with pytest.raises(HTTPException) as exc_info:
            checker(context=context)
        assert exc_info.value.status_code == status.HTTP_403_FORBIDDEN

    def test_viewer_granted_workspace_read(
        self,
        active_context_factory,
    ) -> None:
        """Viewer possesses WORKSPACE_READ permission."""
        context = active_context_factory(WorkspaceRole.VIEWER)
        checker = require_workspace_permission(WorkspacePermission.WORKSPACE_READ)
        assert checker(context=context) == context


# ---------------------------------------------------------------------------
# FastAPI Route Pipeline Integration Tests via TestClient
# ---------------------------------------------------------------------------


class TestFastAPIWorkspacePipelineIntegration:
    """FastAPI HTTP pipeline integration tests validating status codes, headers, and anti-IDOR."""

    @pytest.fixture
    def workspace_app(self) -> FastAPI:
        """Construct an ephemeral FastAPI app configured with workspace authorization routes."""
        app = FastAPI(title="WorkspaceDependencyTestApp")

        @app.get("/api/v1/workspaces/{workspace_id}/read")
        async def read_workspace(
            context: WorkspaceContext = Depends(
                require_workspace_permission(WorkspacePermission.WORKSPACE_READ)
            ),
        ) -> dict:
            return {
                "workspace_id": str(context.workspace.id),
                "role": context.membership.role,
                "status": context.membership.status,
            }

        @app.patch("/api/v1/workspaces/{workspace_id}/update")
        async def update_workspace(
            context: WorkspaceContext = Depends(
                require_workspace_permission(WorkspacePermission.WORKSPACE_UPDATE)
            ),
        ) -> dict:
            return {"status": "updated", "workspace_id": str(context.workspace.id)}

        @app.delete("/api/v1/workspaces/{workspace_id}")
        async def delete_workspace(
            context: WorkspaceContext = Depends(
                require_workspace_permission(WorkspacePermission.WORKSPACE_DELETE)
            ),
        ) -> dict:
            return {"status": "deleted", "workspace_id": str(context.workspace.id)}

        return app

    def test_pipeline_missing_auth_header(self, workspace_app: FastAPI) -> None:
        """Request without Authorization header returns 401 with WWW-Authenticate: Bearer."""
        client = TestClient(workspace_app)
        res = client.get(f"/api/v1/workspaces/{uuid.uuid4()}/read")
        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json() == {"detail": "Not authenticated"}

    def test_pipeline_expired_token(self, workspace_app: FastAPI) -> None:
        """Expired JWT returns 401 with WWW-Authenticate: Bearer."""
        client = TestClient(workspace_app)
        now = datetime.now(timezone.utc)
        payload = {
            "sub": str(uuid.uuid4()),
            "jti": str(uuid.uuid4()),
            "iat": now - timedelta(minutes=30),
            "exp": now - timedelta(minutes=15),
            "iss": settings.JWT_ISSUER,
            "aud": settings.JWT_AUDIENCE,
            "type": "access",
        }
        expired_token = jwt.encode(payload, get_jwt_signing_key(), algorithm=settings.JWT_ALGORITHM)
        res = client.get(
            f"/api/v1/workspaces/{uuid.uuid4()}/read",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        assert res.status_code == status.HTTP_401_UNAUTHORIZED
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json() == {"detail": "Token has expired"}

    def test_pipeline_inactive_user_rejected_with_403(
        self,
        workspace_app: FastAPI,
        inactive_user: User,
    ) -> None:
        """Inactive user token returns 403 Forbidden ('Inactive user account')."""
        token = create_access_token(inactive_user.id)
        mock_db = AsyncMock(spec=AsyncSession)
        mock_user_res = MagicMock()
        mock_user_res.scalar_one_or_none.return_value = inactive_user
        mock_db.execute.return_value = mock_user_res

        workspace_app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(workspace_app)
        try:
            res = client.get(
                f"/api/v1/workspaces/{uuid.uuid4()}/read",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == status.HTTP_403_FORBIDDEN
            assert res.json() == {"detail": "Inactive user account"}
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_unverified_user_rejected_with_403(
        self,
        workspace_app: FastAPI,
        unverified_user: User,
    ) -> None:
        """Unverified user token returns 403 Forbidden ('Email verification required')."""
        token = create_access_token(unverified_user.id)
        mock_db = AsyncMock(spec=AsyncSession)
        mock_user_res = MagicMock()
        mock_user_res.scalar_one_or_none.return_value = unverified_user
        mock_db.execute.return_value = mock_user_res

        workspace_app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(workspace_app)
        try:
            res = client.get(
                f"/api/v1/workspaces/{uuid.uuid4()}/read",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == status.HTTP_403_FORBIDDEN
            assert res.json() == {"detail": "Email verification required"}
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_nonexistent_or_foreign_workspace_returns_404(
        self,
        workspace_app: FastAPI,
        verified_user: User,
    ) -> None:
        """Non-member or nonexistent workspace query returns 404 ('Workspace not found')."""
        token = create_access_token(verified_user.id)
        mock_db = AsyncMock(spec=AsyncSession)
        # First call resolves user, second call resolves workspace membership (None)
        user_res = MagicMock()
        user_res.scalar_one_or_none.return_value = verified_user
        ws_res = MagicMock()
        ws_res.first.return_value = None
        mock_db.execute.side_effect = [user_res, ws_res]

        workspace_app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(workspace_app)
        try:
            res = client.get(
                f"/api/v1/workspaces/{uuid.uuid4()}/read",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == status.HTTP_404_NOT_FOUND
            assert res.json() == {"detail": "Workspace not found"}
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_invited_member_returns_403(
        self,
        workspace_app: FastAPI,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Invited member receives 403 with invitation message."""
        token = create_access_token(verified_user.id)
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.INVITED,
        )
        mock_db = AsyncMock(spec=AsyncSession)
        user_res = MagicMock()
        user_res.scalar_one_or_none.return_value = verified_user
        ws_res = MagicMock()
        ws_res.first.return_value = (membership, live_workspace)
        mock_db.execute.side_effect = [user_res, ws_res]

        workspace_app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(workspace_app)
        try:
            res = client.get(
                f"/api/v1/workspaces/{live_workspace.id}/read",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == status.HTTP_403_FORBIDDEN
            assert res.json() == {
                "detail": "Invitation must be accepted before accessing workspace"
            }
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_suspended_member_returns_403(
        self,
        workspace_app: FastAPI,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Suspended member receives 403 immediately."""
        token = create_access_token(verified_user.id)
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.AGENT,
            status=MembershipStatus.SUSPENDED,
        )
        mock_db = AsyncMock(spec=AsyncSession)
        user_res = MagicMock()
        user_res.scalar_one_or_none.return_value = verified_user
        ws_res = MagicMock()
        ws_res.first.return_value = (membership, live_workspace)
        mock_db.execute.side_effect = [user_res, ws_res]

        workspace_app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(workspace_app)
        try:
            res = client.get(
                f"/api/v1/workspaces/{live_workspace.id}/read",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == status.HTTP_403_FORBIDDEN
            assert res.json() == {"detail": "Workspace membership is suspended"}
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_viewer_allowed_read_but_denied_delete(
        self,
        workspace_app: FastAPI,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Viewer can access read endpoint (200) but is denied delete endpoint (403)."""
        token = create_access_token(verified_user.id)
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.VIEWER,
            status=MembershipStatus.ACTIVE,
        )

        def _make_mock_db() -> AsyncMock:
            db = AsyncMock(spec=AsyncSession)
            u_res = MagicMock()
            u_res.scalar_one_or_none.return_value = verified_user
            w_res = MagicMock()
            w_res.first.return_value = (membership, live_workspace)
            db.execute.side_effect = [u_res, w_res]
            return db

        client = TestClient(workspace_app)

        # 1. Read endpoint: allowed
        workspace_app.dependency_overrides[get_db_session] = _make_mock_db
        try:
            res_read = client.get(
                f"/api/v1/workspaces/{live_workspace.id}/read",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res_read.status_code == status.HTTP_200_OK
            assert res_read.json() == {
                "workspace_id": str(live_workspace.id),
                "role": "viewer",
                "status": "active",
            }
        finally:
            workspace_app.dependency_overrides.clear()

        # 2. Delete endpoint: denied
        workspace_app.dependency_overrides[get_db_session] = _make_mock_db
        try:
            res_delete = client.delete(
                f"/api/v1/workspaces/{live_workspace.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res_delete.status_code == status.HTTP_403_FORBIDDEN
            assert res_delete.json() == {
                "detail": "Insufficient workspace permissions"
            }
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_admin_allowed_update_but_denied_delete(
        self,
        workspace_app: FastAPI,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Admin can access update endpoint (200) but is denied delete endpoint (403)."""
        token = create_access_token(verified_user.id)
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )

        def _make_mock_db() -> AsyncMock:
            db = AsyncMock(spec=AsyncSession)
            u_res = MagicMock()
            u_res.scalar_one_or_none.return_value = verified_user
            w_res = MagicMock()
            w_res.first.return_value = (membership, live_workspace)
            db.execute.side_effect = [u_res, w_res]
            return db

        client = TestClient(workspace_app)

        # 1. Update endpoint: allowed
        workspace_app.dependency_overrides[get_db_session] = _make_mock_db
        try:
            res_update = client.patch(
                f"/api/v1/workspaces/{live_workspace.id}/update",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res_update.status_code == status.HTTP_200_OK
            assert res_update.json() == {
                "status": "updated",
                "workspace_id": str(live_workspace.id),
            }
        finally:
            workspace_app.dependency_overrides.clear()

        # 2. Delete endpoint: denied
        workspace_app.dependency_overrides[get_db_session] = _make_mock_db
        try:
            res_del = client.delete(
                f"/api/v1/workspaces/{live_workspace.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res_del.status_code == status.HTTP_403_FORBIDDEN
            assert res_del.json() == {
                "detail": "Insufficient workspace permissions"
            }
        finally:
            workspace_app.dependency_overrides.clear()

    def test_pipeline_owner_allowed_delete(
        self,
        workspace_app: FastAPI,
        verified_user: User,
        live_workspace: Workspace,
    ) -> None:
        """Owner can access delete endpoint (200)."""
        token = create_access_token(verified_user.id)
        membership = _create_membership(
            workspace_id=live_workspace.id,
            user_id=verified_user.id,
            role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )

        mock_db = AsyncMock(spec=AsyncSession)
        u_res = MagicMock()
        u_res.scalar_one_or_none.return_value = verified_user
        w_res = MagicMock()
        w_res.first.return_value = (membership, live_workspace)
        mock_db.execute.side_effect = [u_res, w_res]

        workspace_app.dependency_overrides[get_db_session] = lambda: mock_db
        client = TestClient(workspace_app)
        try:
            res_del = client.delete(
                f"/api/v1/workspaces/{live_workspace.id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res_del.status_code == status.HTTP_200_OK
            assert res_del.json() == {
                "status": "deleted",
                "workspace_id": str(live_workspace.id),
            }
        finally:
            workspace_app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Unit Tests for is_pg_unique_violation Helper
# ---------------------------------------------------------------------------


class TestPostgresUniqueViolationDiagnostics:
    """Unit tests for structured PostgreSQL unique constraint diagnostics."""

    def _make_integrity_error(
        self,
        sqlstate: str | None = None,
        constraint_name: str | None = None,
        use_diag: bool = False,
        no_orig: bool = False,
    ) -> IntegrityError:
        """Construct an IntegrityError with mock driver diagnostics."""
        exc = IntegrityError(
            statement="INSERT INTO workspaces ...",
            params={},
            orig=None,
        )
        if no_orig:
            exc.orig = None
            return exc

        orig = MagicMock()
        if use_diag:
            orig.sqlstate = None
            orig.pgcode = None
            orig.constraint_name = None
            orig.diag = MagicMock()
            orig.diag.sqlstate = sqlstate
            orig.diag.constraint_name = constraint_name
        else:
            orig.diag = None
            orig.sqlstate = sqlstate
            orig.constraint_name = constraint_name

        exc.orig = orig
        return exc

    def test_correct_unique_violation_diagnostics_asyncpg(self) -> None:
        """Matching SQLSTATE 23505 and constraint_name returns True."""
        exc = self._make_integrity_error(
            sqlstate="23505",
            constraint_name="uq_workspaces_lower_slug",
        )
        assert is_pg_unique_violation(exc, "uq_workspaces_lower_slug") is True

    def test_correct_unique_violation_diagnostics_psycopg_diag(self) -> None:
        """Matching diagnostics via orig.diag returns True."""
        exc = self._make_integrity_error(
            sqlstate="23505",
            constraint_name="uq_workspace_memberships_workspace_id_user_id",
            use_diag=True,
        )
        assert (
            is_pg_unique_violation(
                exc, "uq_workspace_memberships_workspace_id_user_id"
            )
            is True
        )

    def test_wrong_sqlstate_returns_false(self) -> None:
        """Non-23505 SQLSTATE (e.g. 23503 foreign key violation) returns False."""
        exc = self._make_integrity_error(
            sqlstate="23503",
            constraint_name="uq_workspaces_lower_slug",
        )
        assert is_pg_unique_violation(exc, "uq_workspaces_lower_slug") is False

    def test_wrong_constraint_name_returns_false(self) -> None:
        """Different constraint name returns False."""
        exc = self._make_integrity_error(
            sqlstate="23505",
            constraint_name="uq_users_lower_email",
        )
        assert is_pg_unique_violation(exc, "uq_workspaces_lower_slug") is False

    def test_missing_sqlstate_returns_false(self) -> None:
        """Missing SQLSTATE returns False."""
        exc = self._make_integrity_error(
            sqlstate=None,
            constraint_name="uq_workspaces_lower_slug",
        )
        assert is_pg_unique_violation(exc, "uq_workspaces_lower_slug") is False

    def test_missing_constraint_name_returns_false(self) -> None:
        """Missing constraint name returns False."""
        exc = self._make_integrity_error(
            sqlstate="23505",
            constraint_name=None,
        )
        assert is_pg_unique_violation(exc, "uq_workspaces_lower_slug") is False

    def test_missing_orig_returns_false(self) -> None:
        """IntegrityError with no orig attribute returns False."""
        exc = self._make_integrity_error(no_orig=True)
        assert is_pg_unique_violation(exc, "uq_workspaces_lower_slug") is False


class TestMemberRoleUpdatePolicy:
    """Focused unit tests validating role-escalation and ownership transfer policy ordering."""

    def _make_user(self, email: str) -> User:
        return User(
            id=uuid.uuid4(),
            email=email,
            full_name="Test User",
            is_active=True,
            is_verified=True,
        )

    def _make_workspace(self) -> Workspace:
        return Workspace(
            id=uuid.uuid4(),
            name="Test Corp",
            slug="test-corp",
            deleted_at=None,
        )

    @pytest.mark.asyncio
    async def test_admin_cannot_promote_agent_to_owner(self) -> None:
        """Admin attempting to promote Agent to Owner raises 403 'Admins can only assign agent or viewer roles'."""
        admin_user = self._make_user("admin@sf.io")
        agent_user = self._make_user("agent@sf.io")
        ws = self._make_workspace()
        admin_mem = _create_membership(ws.id, admin_user.id, role=WorkspaceRole.ADMIN)
        agent_mem = _create_membership(ws.id, agent_user.id, role=WorkspaceRole.AGENT)

        context = WorkspaceContext(workspace=ws, membership=admin_mem, user=admin_user)
        payload = MemberUpdateRoleRequest(role=WorkspaceRole.OWNER)

        mock_db = AsyncMock(spec=AsyncSession)
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = agent_mem
        mock_db.execute.return_value = mock_res

        with pytest.raises(HTTPException) as exc_info:
            await update_member_role(
                user_id=agent_user.id,
                payload=payload,
                context=context,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Admins can only assign agent or viewer roles"

    @pytest.mark.asyncio
    async def test_admin_cannot_promote_agent_to_admin(self) -> None:
        """Admin attempting to promote Agent to Admin raises 403 'Admins can only assign agent or viewer roles'."""
        admin_user = self._make_user("admin@sf.io")
        agent_user = self._make_user("agent@sf.io")
        ws = self._make_workspace()
        admin_mem = _create_membership(ws.id, admin_user.id, role=WorkspaceRole.ADMIN)
        agent_mem = _create_membership(ws.id, agent_user.id, role=WorkspaceRole.AGENT)

        context = WorkspaceContext(workspace=ws, membership=admin_mem, user=admin_user)
        payload = MemberUpdateRoleRequest(role=WorkspaceRole.ADMIN)

        mock_db = AsyncMock(spec=AsyncSession)
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = agent_mem
        mock_db.execute.return_value = mock_res

        with pytest.raises(HTTPException) as exc_info:
            await update_member_role(
                user_id=agent_user.id,
                payload=payload,
                context=context,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Admins can only assign agent or viewer roles"

    @pytest.mark.asyncio
    async def test_admin_cannot_modify_existing_owner(self) -> None:
        """Admin attempting to modify an existing Owner raises 403 'Admins cannot modify administrators or the workspace owner'."""
        admin_user = self._make_user("admin@sf.io")
        owner_user = self._make_user("owner@sf.io")
        ws = self._make_workspace()
        admin_mem = _create_membership(ws.id, admin_user.id, role=WorkspaceRole.ADMIN)
        owner_mem = _create_membership(ws.id, owner_user.id, role=WorkspaceRole.OWNER)

        context = WorkspaceContext(workspace=ws, membership=admin_mem, user=admin_user)
        payload = MemberUpdateRoleRequest(role=WorkspaceRole.AGENT)

        mock_db = AsyncMock(spec=AsyncSession)
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = owner_mem
        mock_db.execute.return_value = mock_res

        with pytest.raises(HTTPException) as exc_info:
            await update_member_role(
                user_id=owner_user.id,
                payload=payload,
                context=context,
                db=mock_db,
            )
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Admins cannot modify administrators or the workspace owner"

    @pytest.mark.asyncio
    async def test_owner_performing_valid_ownership_transfer(self) -> None:
        """Owner transferring ownership to an active member executes atomic swap."""
        owner_user = self._make_user("owner@sf.io")
        successor_user = self._make_user("successor@sf.io")
        ws = self._make_workspace()
        owner_mem = _create_membership(ws.id, owner_user.id, role=WorkspaceRole.OWNER)
        successor_mem = _create_membership(ws.id, successor_user.id, role=WorkspaceRole.ADMIN)

        context = WorkspaceContext(workspace=ws, membership=owner_mem, user=owner_user)
        payload = MemberUpdateRoleRequest(role=WorkspaceRole.OWNER)

        mock_db = AsyncMock(spec=AsyncSession)
        res_lookup = MagicMock()
        res_lookup.scalar_one_or_none.return_value = successor_mem

        res_ws = MagicMock()
        res_ws.scalar_one_or_none.return_value = ws

        res_owner = MagicMock()
        res_owner.scalar_one_or_none.return_value = owner_mem

        res_target = MagicMock()
        res_target.scalar_one_or_none.return_value = successor_mem

        mock_db.execute.side_effect = [res_lookup, res_ws, res_owner, res_target]

        resp = await update_member_role(
            user_id=successor_user.id,
            payload=payload,
            context=context,
            db=mock_db,
        )
        assert resp.role == WorkspaceRole.OWNER
        assert owner_mem.role == WorkspaceRole.ADMIN
        assert successor_mem.role == WorkspaceRole.OWNER
        mock_db.flush.assert_awaited_once()
        mock_db.commit.assert_awaited_once()

