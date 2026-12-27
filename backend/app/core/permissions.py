"""SupportFlow RBAC Core Policy Engine.

Defines granular workspace permissions, hierarchical role permission mappings,
and pure evaluation functions for workspace-level authorization.
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType
from typing import Final

from app.models.membership import WorkspaceRole


class WorkspacePermission(StrEnum):
    """Granular workspace-scoped permissions."""

    # Workspace lifecycle & settings
    WORKSPACE_READ = "workspace:read"
    WORKSPACE_UPDATE = "workspace:update"
    WORKSPACE_DELETE = "workspace:delete"

    # Member management
    MEMBER_READ = "member:read"
    MEMBER_INVITE = "member:invite"
    MEMBER_UPDATE_ROLE = "member:update_role"
    MEMBER_REMOVE = "member:remove"

    # Ticket operations
    TICKET_READ = "ticket:read"
    TICKET_CREATE = "ticket:create"
    TICKET_UPDATE = "ticket:update"
    TICKET_DELETE = "ticket:delete"

    # Knowledge Base operations
    KNOWLEDGE_DOCUMENT_CREATE = "knowledge_document:create"
    KNOWLEDGE_DOCUMENT_READ = "knowledge_document:read"
    KNOWLEDGE_DOCUMENT_PUBLISH = "knowledge_document:publish"


# Explicit, immutable role-to-permission mappings
_VIEWER_PERMISSIONS: Final[frozenset[WorkspacePermission]] = frozenset(
    {
        WorkspacePermission.WORKSPACE_READ,
        WorkspacePermission.MEMBER_READ,
        WorkspacePermission.TICKET_READ,
        WorkspacePermission.KNOWLEDGE_DOCUMENT_READ,
    }
)

_AGENT_PERMISSIONS: Final[frozenset[WorkspacePermission]] = frozenset(
    _VIEWER_PERMISSIONS
    | {
        WorkspacePermission.TICKET_CREATE,
        WorkspacePermission.TICKET_UPDATE,
    }
)

_ADMIN_PERMISSIONS: Final[frozenset[WorkspacePermission]] = frozenset(
    _AGENT_PERMISSIONS
    | {
        WorkspacePermission.WORKSPACE_UPDATE,
        WorkspacePermission.MEMBER_INVITE,
        WorkspacePermission.MEMBER_UPDATE_ROLE,
        WorkspacePermission.MEMBER_REMOVE,
        WorkspacePermission.TICKET_DELETE,
        WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE,
        WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH,
    }
)

_OWNER_PERMISSIONS: Final[frozenset[WorkspacePermission]] = frozenset(
    _ADMIN_PERMISSIONS
    | {
        WorkspacePermission.WORKSPACE_DELETE,
    }
)

ROLE_PERMISSIONS: Final[
    MappingProxyType[WorkspaceRole, frozenset[WorkspacePermission]]
] = MappingProxyType(
    {
        WorkspaceRole.OWNER: _OWNER_PERMISSIONS,
        WorkspaceRole.ADMIN: _ADMIN_PERMISSIONS,
        WorkspaceRole.AGENT: _AGENT_PERMISSIONS,
        WorkspaceRole.VIEWER: _VIEWER_PERMISSIONS,
    }
)


def has_workspace_permission(
    role: WorkspaceRole | str,
    permission: WorkspacePermission | str,
) -> bool:
    """Evaluate whether a workspace role possesses a given permission.

    This function is a pure policy evaluator independent of FastAPI dependencies,
    HTTP requests, or database sessions.

    Args:
        role: Canonical WorkspaceRole enum instance or string value.
        permission: WorkspacePermission enum instance or string value.

    Returns:
        True if the role possesses the specified permission; False otherwise.

    Raises:
        ValueError: If role or permission is unknown or invalid.
    """
    if isinstance(role, WorkspaceRole):
        canonical_role = role
    elif isinstance(role, str):
        try:
            canonical_role = WorkspaceRole(role)
        except ValueError as exc:
            raise ValueError(f"Unknown workspace role: {role!r}") from exc
    else:
        # Preserve the documented public API contract.
        raise ValueError(  # noqa: TRY004
            f"Invalid role type: expected WorkspaceRole or str, got {type(role).__name__}"
        )

    if isinstance(permission, WorkspacePermission):
        canonical_perm = permission
    elif isinstance(permission, str):
        try:
            canonical_perm = WorkspacePermission(permission)
        except ValueError as exc:
            raise ValueError(f"Unknown workspace permission: {permission!r}") from exc
    else:
        # Preserve the documented public API contract.
        raise ValueError(  # noqa: TRY004
            f"Invalid permission type: expected WorkspacePermission or str, got {type(permission).__name__}"
        )

    return canonical_perm in ROLE_PERMISSIONS[canonical_role]


__all__ = [
    "ROLE_PERMISSIONS",
    "WorkspacePermission",
    "has_workspace_permission",
]
