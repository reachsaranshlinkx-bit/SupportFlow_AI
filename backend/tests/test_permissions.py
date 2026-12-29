"""Unit tests for RBAC Core Policy Engine (Milestone 5 Step 1).

Covers:
- All 56 role-permission combinations
- Specific role capabilities and restrictions (Owner, Admin, Agent, Viewer)
- Role inheritance and hierarchy invariants
- Invalid role and permission error handling
- String and enum interoperability
"""

from __future__ import annotations

import pytest

from app.core.permissions import (
    ROLE_PERMISSIONS,
    WorkspacePermission,
    has_workspace_permission,
)
from app.models.membership import WorkspaceRole

# Expected permission matrix for all 56 combinations (4 roles x 14 permissions)
EXPECTED_PERMISSIONS: dict[tuple[WorkspaceRole, WorkspacePermission], bool] = {
    # Owner (all 14 permissions)
    (WorkspaceRole.OWNER, WorkspacePermission.WORKSPACE_READ): True,
    (WorkspaceRole.OWNER, WorkspacePermission.WORKSPACE_UPDATE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.WORKSPACE_DELETE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.MEMBER_READ): True,
    (WorkspaceRole.OWNER, WorkspacePermission.MEMBER_INVITE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.MEMBER_UPDATE_ROLE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.MEMBER_REMOVE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.TICKET_READ): True,
    (WorkspaceRole.OWNER, WorkspacePermission.TICKET_CREATE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.TICKET_UPDATE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.TICKET_DELETE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.KNOWLEDGE_DOCUMENT_READ): True,
    (WorkspaceRole.OWNER, WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE): True,
    (WorkspaceRole.OWNER, WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH): True,
    # Admin (13 permissions, no WORKSPACE_DELETE)
    (WorkspaceRole.ADMIN, WorkspacePermission.WORKSPACE_READ): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.WORKSPACE_UPDATE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.WORKSPACE_DELETE): False,
    (WorkspaceRole.ADMIN, WorkspacePermission.MEMBER_READ): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.MEMBER_INVITE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.MEMBER_UPDATE_ROLE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.MEMBER_REMOVE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.TICKET_READ): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.TICKET_CREATE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.TICKET_UPDATE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.TICKET_DELETE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.KNOWLEDGE_DOCUMENT_READ): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE): True,
    (WorkspaceRole.ADMIN, WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH): True,
    # Agent (6 permissions)
    (WorkspaceRole.AGENT, WorkspacePermission.WORKSPACE_READ): True,
    (WorkspaceRole.AGENT, WorkspacePermission.WORKSPACE_UPDATE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.WORKSPACE_DELETE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.MEMBER_READ): True,
    (WorkspaceRole.AGENT, WorkspacePermission.MEMBER_INVITE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.MEMBER_UPDATE_ROLE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.MEMBER_REMOVE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.TICKET_READ): True,
    (WorkspaceRole.AGENT, WorkspacePermission.TICKET_CREATE): True,
    (WorkspaceRole.AGENT, WorkspacePermission.TICKET_UPDATE): True,
    (WorkspaceRole.AGENT, WorkspacePermission.TICKET_DELETE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.KNOWLEDGE_DOCUMENT_READ): True,
    (WorkspaceRole.AGENT, WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE): False,
    (WorkspaceRole.AGENT, WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH): False,
    # Viewer (4 permissions)
    (WorkspaceRole.VIEWER, WorkspacePermission.WORKSPACE_READ): True,
    (WorkspaceRole.VIEWER, WorkspacePermission.WORKSPACE_UPDATE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.WORKSPACE_DELETE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.MEMBER_READ): True,
    (WorkspaceRole.VIEWER, WorkspacePermission.MEMBER_INVITE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.MEMBER_UPDATE_ROLE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.MEMBER_REMOVE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.TICKET_READ): True,
    (WorkspaceRole.VIEWER, WorkspacePermission.TICKET_CREATE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.TICKET_UPDATE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.TICKET_DELETE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.KNOWLEDGE_DOCUMENT_READ): True,
    (WorkspaceRole.VIEWER, WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE): False,
    (WorkspaceRole.VIEWER, WorkspacePermission.KNOWLEDGE_DOCUMENT_PUBLISH): False,
}

MATRIX_PARAMS = [
    (role, perm, expected) for (role, perm), expected in EXPECTED_PERMISSIONS.items()
]


@pytest.mark.parametrize(
    "role,permission,expected",
    MATRIX_PARAMS,
    ids=[f"{r.value}_{p.value}" for (r, p), _ in EXPECTED_PERMISSIONS.items()],
)
def test_all_56_role_permission_combinations(
    role: WorkspaceRole,
    permission: WorkspacePermission,
    expected: bool,
) -> None:
    """Verify that every single role-permission combination evaluates correctly."""
    assert has_workspace_permission(role, permission) is expected


def test_matrix_covers_all_combinations() -> None:
    """Ensure the matrix param list strictly contains all 56 combinations."""
    all_roles = list(WorkspaceRole)
    all_perms = list(WorkspacePermission)
    assert len(all_roles) == 4
    assert len(all_perms) == 14
    assert len(EXPECTED_PERMISSIONS) == 56


def test_owner_has_all_permissions() -> None:
    """Owner must possess all 14 defined workspace permissions."""
    owner_perms = ROLE_PERMISSIONS[WorkspaceRole.OWNER]
    assert len(owner_perms) == 14
    assert owner_perms == frozenset(WorkspacePermission)
    for perm in WorkspacePermission:
        assert has_workspace_permission(WorkspaceRole.OWNER, perm) is True


def test_admin_does_not_have_workspace_delete() -> None:
    """Admin must possess 13 permissions, strictly excluding workspace:delete."""
    admin_perms = ROLE_PERMISSIONS[WorkspaceRole.ADMIN]
    assert len(admin_perms) == 13
    assert WorkspacePermission.WORKSPACE_DELETE not in admin_perms
    assert (
        has_workspace_permission(
            WorkspaceRole.ADMIN, WorkspacePermission.WORKSPACE_DELETE
        )
        is False
    )
    assert (
        has_workspace_permission(
            WorkspaceRole.ADMIN, WorkspacePermission.WORKSPACE_UPDATE
        )
        is True
    )


def test_agent_cannot_invite_members_or_update_roles() -> None:
    """Agent cannot invite, update, or remove members, or delete workspaces."""
    assert (
        has_workspace_permission(WorkspaceRole.AGENT, WorkspacePermission.MEMBER_INVITE)
        is False
    )
    assert (
        has_workspace_permission(
            WorkspaceRole.AGENT, WorkspacePermission.MEMBER_UPDATE_ROLE
        )
        is False
    )
    assert (
        has_workspace_permission(WorkspaceRole.AGENT, WorkspacePermission.MEMBER_REMOVE)
        is False
    )
    assert (
        has_workspace_permission(
            WorkspaceRole.AGENT, WorkspacePermission.WORKSPACE_UPDATE
        )
        is False
    )
    assert (
        has_workspace_permission(
            WorkspaceRole.AGENT, WorkspacePermission.WORKSPACE_DELETE
        )
        is False
    )
    # Allowed agent operations
    assert (
        has_workspace_permission(
            WorkspaceRole.AGENT, WorkspacePermission.WORKSPACE_READ
        )
        is True
    )
    assert (
        has_workspace_permission(WorkspaceRole.AGENT, WorkspacePermission.MEMBER_READ)
        is True
    )
    assert (
        has_workspace_permission(WorkspaceRole.AGENT, WorkspacePermission.TICKET_READ)
        is True
    )
    assert (
        has_workspace_permission(WorkspaceRole.AGENT, WorkspacePermission.TICKET_CREATE)
        is True
    )
    assert (
        has_workspace_permission(WorkspaceRole.AGENT, WorkspacePermission.TICKET_UPDATE)
        is True
    )


def test_viewer_has_only_four_read_permissions() -> None:
    """Viewer must possess strictly the 4 specified read permissions."""
    viewer_perms = ROLE_PERMISSIONS[WorkspaceRole.VIEWER]
    expected_viewer = frozenset(
        {
            WorkspacePermission.WORKSPACE_READ,
            WorkspacePermission.MEMBER_READ,
            WorkspacePermission.TICKET_READ,
            WorkspacePermission.KNOWLEDGE_DOCUMENT_READ,
        }
    )
    assert viewer_perms == expected_viewer
    assert len(viewer_perms) == 4

    # Confirm all other 10 permissions are False
    for perm in WorkspacePermission:
        if perm in expected_viewer:
            assert has_workspace_permission(WorkspaceRole.VIEWER, perm) is True
        else:
            assert has_workspace_permission(WorkspaceRole.VIEWER, perm) is False


def test_role_hierarchy_containment() -> None:
    """Verify strict hierarchy: Owner > Admin > Agent > Viewer."""
    owner_perms = ROLE_PERMISSIONS[WorkspaceRole.OWNER]
    admin_perms = ROLE_PERMISSIONS[WorkspaceRole.ADMIN]
    agent_perms = ROLE_PERMISSIONS[WorkspaceRole.AGENT]
    viewer_perms = ROLE_PERMISSIONS[WorkspaceRole.VIEWER]

    # Owner strictly contains Admin
    assert admin_perms.issubset(owner_perms)
    assert owner_perms > admin_perms

    # Admin strictly contains Agent
    assert agent_perms.issubset(admin_perms)
    assert admin_perms > agent_perms

    # Agent strictly contains Viewer
    assert viewer_perms.issubset(agent_perms)
    assert agent_perms > viewer_perms


@pytest.mark.parametrize(
    "invalid_role",
    [
        "superadmin",
        "guest",
        "root",
        "OWNER",  # Case sensitivity check
        "",
        " ",
        "admin ",
    ],
)
def test_unknown_roles_raise_value_error(invalid_role: str) -> None:
    """Unknown or malformed role strings must raise ValueError."""
    with pytest.raises(ValueError, match="Unknown workspace role"):
        has_workspace_permission(invalid_role, WorkspacePermission.WORKSPACE_READ)


def test_invalid_role_type_raises_value_error() -> None:
    """Non-string and non-WorkspaceRole types must raise ValueError."""
    with pytest.raises(ValueError, match="Invalid role type"):
        has_workspace_permission(123, WorkspacePermission.WORKSPACE_READ)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "invalid_permission",
    [
        "workspace:all",
        "ticket:destroy",
        "member:add",
        "WORKSPACE:READ",  # Case sensitivity check
        "",
        " ",
        "workspace:read ",
    ],
)
def test_unknown_permissions_raise_value_error(invalid_permission: str) -> None:
    """Unknown or malformed permission strings must raise ValueError."""
    with pytest.raises(ValueError, match="Unknown workspace permission"):
        has_workspace_permission(WorkspaceRole.OWNER, invalid_permission)


def test_invalid_permission_type_raises_value_error() -> None:
    """Non-string and non-WorkspacePermission types must raise ValueError."""
    with pytest.raises(ValueError, match="Invalid permission type"):
        has_workspace_permission(WorkspaceRole.OWNER, None)  # type: ignore[arg-type]


def test_string_and_enum_interoperability() -> None:
    """Verify that string values and enum members evaluate identically."""
    # Enum + Enum
    assert (
        has_workspace_permission(
            WorkspaceRole.OWNER, WorkspacePermission.WORKSPACE_DELETE
        )
        is True
    )
    # Str + Enum
    assert (
        has_workspace_permission("owner", WorkspacePermission.WORKSPACE_DELETE) is True
    )
    # Enum + Str
    assert has_workspace_permission(WorkspaceRole.OWNER, "workspace:delete") is True
    # Str + Str
    assert has_workspace_permission("owner", "workspace:delete") is True

    # Denied permission: Str + Str
    assert has_workspace_permission("admin", "workspace:delete") is False
    # Denied permission: Str + Enum
    assert has_workspace_permission("agent", WorkspacePermission.MEMBER_INVITE) is False


def test_knowledge_document_create_permission_role_outcomes() -> None:
    """KNOWLEDGE_DOCUMENT_CREATE must be granted to Owner and Admin only."""
    perm = WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE
    # Granted
    assert has_workspace_permission(WorkspaceRole.OWNER, perm) is True
    assert has_workspace_permission(WorkspaceRole.ADMIN, perm) is True
    # Denied
    assert has_workspace_permission(WorkspaceRole.AGENT, perm) is False
    assert has_workspace_permission(WorkspaceRole.VIEWER, perm) is False


@pytest.mark.parametrize(
    "role,expected",
    [
        (WorkspaceRole.OWNER, True),
        (WorkspaceRole.ADMIN, True),
        (WorkspaceRole.AGENT, False),
        (WorkspaceRole.VIEWER, False),
    ],
    ids=["owner", "admin", "agent", "viewer"],
)
def test_knowledge_document_create_all_roles(
    role: WorkspaceRole, expected: bool
) -> None:
    """Parametrized check for all 4 roles against KNOWLEDGE_DOCUMENT_CREATE."""
    assert (
        has_workspace_permission(role, WorkspacePermission.KNOWLEDGE_DOCUMENT_CREATE)
        is expected
    )


def test_role_permissions_is_immutable_mapping() -> None:
    """Verify that ROLE_PERMISSIONS is genuinely immutable at runtime via MappingProxyType."""
    from types import MappingProxyType

    assert isinstance(ROLE_PERMISSIONS, MappingProxyType)

    # Attempting item assignment must raise TypeError
    with pytest.raises(TypeError):
        ROLE_PERMISSIONS[WorkspaceRole.VIEWER] = frozenset()  # type: ignore[index]

    # Attempting to assign a new key must raise TypeError
    with pytest.raises(TypeError):
        ROLE_PERMISSIONS["guest"] = frozenset()  # type: ignore[index]

    # Attempting item deletion must raise TypeError
    with pytest.raises(TypeError):
        del ROLE_PERMISSIONS[WorkspaceRole.VIEWER]  # type: ignore[attr-defined]
