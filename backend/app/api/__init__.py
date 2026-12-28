"""Central API router registration."""

from fastapi import APIRouter

from app.api.analytics import router as analytics_router
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.knowledge_documents import router as knowledge_documents_router
from app.api.platform_operators import router as platform_operators_router
from app.api.tickets import router as tickets_router
from app.api.workspaces import invitations_router, workspaces_router

api_router = APIRouter()

# Register endpoint routers.
api_router.include_router(health_router, tags=["Health"])

api_router.include_router(
    auth_router,
    prefix="/auth",
    tags=["Authentication"],
)

api_router.include_router(
    workspaces_router,
    prefix="/workspaces",
    tags=["Workspaces"],
)

api_router.include_router(
    tickets_router,
    prefix="/workspaces",
    tags=["Tickets"],
)

api_router.include_router(
    invitations_router,
    prefix="/invitations",
    tags=["Invitations"],
)

api_router.include_router(
    platform_operators_router,
    prefix="/platform",
    tags=["Platform Operators"],
)

api_router.include_router(
    knowledge_documents_router,
    prefix="/workspaces",
    tags=["Knowledge Base"],
)

api_router.include_router(
    analytics_router,
    prefix="/workspaces",
    tags=["Analytics"],
)

__all__ = ["api_router"]
