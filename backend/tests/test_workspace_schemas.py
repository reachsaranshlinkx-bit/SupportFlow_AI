"""Unit tests for Workspace & Membership Pydantic Schemas (Milestone 5 Step 2).

Covers:
- Valid workspace names and slugs
- Name trimming and whitespace handling
- Empty and whitespace-only name rejection
- Name length limits (MAX_NAME_LENGTH = 255)
- Valid URL-safe slug formats
- Uppercase slug rejection
- Spaces in slug rejection
- Consecutive hyphen rejection
- Leading/trailing hyphen rejection
- Slug length limits (1 to 63 chars)
- WorkspaceUpdateRequest: empty update rejection, partial updates, extra field rejection
- MemberInviteRequest: email validation, normalization, role validation, invalid roles
- MemberUpdateRoleRequest: valid and invalid roles
- WorkspaceResponse: serialization from dict and ORM model
- WorkspaceMemberResponse: serialization, ORM user attribute extraction, sensitive-field exclusion
- WorkspaceMemberListResponse: list and total count serialization
"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from pydantic import ValidationError
import pytest

from app.models.membership import MembershipStatus, WorkspaceRole
from app.schemas.workspace import (
    MAX_NAME_LENGTH,
    MAX_SLUG_LENGTH,
    MemberInviteRequest,
    MemberUpdateRoleRequest,
    WorkspaceCreateRequest,
    WorkspaceMemberListResponse,
    WorkspaceMemberResponse,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)


# ---------------------------------------------------------------------------
# Workspace Name Validation Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Acme Support", "Acme Support"),
        ("  Leading and trailing whitespace  ", "Leading and trailing whitespace"),
        ("A", "A"),
        ("SupportFlow AI Operations", "SupportFlow AI Operations"),
        ("Engineering & QA Team", "Engineering & QA Team"),
        ("a" * MAX_NAME_LENGTH, "a" * MAX_NAME_LENGTH),
    ],
)
def test_valid_workspace_names(name: str, expected: str) -> None:
    """Valid workspace names are accepted and trimmed."""
    req = WorkspaceCreateRequest(name=name, slug="acme-support")
    assert req.name == expected


@pytest.mark.parametrize(
    "empty_name",
    [
        "",
        "   ",
        "\t\n  \r",
    ],
)
def test_empty_workspace_name_rejected(empty_name: str) -> None:
    """Empty or whitespace-only workspace names must raise ValidationError."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name=empty_name, slug="acme-support")
    assert "Workspace name cannot be empty or whitespace" in str(exc_info.value)


def test_workspace_name_exceeds_maximum_length() -> None:
    """Workspace names exceeding 255 characters must be rejected."""
    long_name = "a" * (MAX_NAME_LENGTH + 1)
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name=long_name, slug="acme-support")
    assert "cannot exceed 255 characters" in str(exc_info.value)


def test_workspace_name_non_string_type_rejected() -> None:
    """Non-string workspace names must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name=12345, slug="acme-support")  # type: ignore[arg-type]
    assert "Workspace name must be a string" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Workspace Slug Validation Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "valid_slug",
    [
        "acme",
        "acme-support",
        "supportflow-ai-ops",
        "workspace-1",
        "123-abc",
        "a",
        "0",
        "a" * MAX_SLUG_LENGTH,
    ],
)
def test_valid_slug_formats(valid_slug: str) -> None:
    """Valid URL-safe lowercase slugs must be accepted."""
    req = WorkspaceCreateRequest(name="Acme Support", slug=valid_slug)
    assert req.slug == valid_slug


@pytest.mark.parametrize(
    "uppercase_slug",
    [
        "Acme",
        "ACME",
        "acme-Support",
        "Acme-Support",
        "SUPPORTFLOW",
    ],
)
def test_uppercase_slug_rejected(uppercase_slug: str) -> None:
    """Slugs containing uppercase letters must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name="Acme Support", slug=uppercase_slug)
    assert "Invalid workspace slug format" in str(exc_info.value)


@pytest.mark.parametrize(
    "spaced_slug",
    [
        "acme support",
        " acme",
        "acme ",
        "acme - support",
    ],
)
def test_slug_with_spaces_rejected(spaced_slug: str) -> None:
    """Slugs containing spaces must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name="Acme Support", slug=spaced_slug)
    assert "Invalid workspace slug format" in str(exc_info.value)


@pytest.mark.parametrize(
    "consecutive_hyphen_slug",
    [
        "acme--support",
        "supportflow---ai",
        "a--b",
    ],
)
def test_consecutive_hyphen_slug_rejected(consecutive_hyphen_slug: str) -> None:
    """Slugs containing consecutive hyphens must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name="Acme Support", slug=consecutive_hyphen_slug)
    assert "Invalid workspace slug format" in str(exc_info.value)


@pytest.mark.parametrize(
    "hyphen_boundary_slug",
    [
        "-acme",
        "acme-",
        "-acme-support",
        "acme-support-",
        "-",
        "--",
    ],
)
def test_leading_trailing_hyphen_slug_rejected(hyphen_boundary_slug: str) -> None:
    """Slugs with leading or trailing hyphens must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name="Acme Support", slug=hyphen_boundary_slug)
    assert "Invalid workspace slug format" in str(exc_info.value)


def test_slug_exceeds_maximum_length() -> None:
    """Slugs exceeding 63 characters must be rejected."""
    long_slug = "a" * (MAX_SLUG_LENGTH + 1)
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name="Acme Support", slug=long_slug)
    assert "cannot exceed 63 characters" in str(exc_info.value)


def test_empty_slug_rejected() -> None:
    """Empty slugs must be rejected."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceCreateRequest(name="Acme Support", slug="")
    assert "Workspace slug cannot be empty" in str(exc_info.value)


# ---------------------------------------------------------------------------
# WorkspaceUpdateRequest Tests
# ---------------------------------------------------------------------------


def test_empty_update_request_rejected() -> None:
    """Updating with neither name nor slug provided must raise ValidationError."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceUpdateRequest()
    assert "At least one field (name or slug) must be provided" in str(exc_info.value)


def test_partial_update_name_only() -> None:
    """Updating name only is permitted."""
    req = WorkspaceUpdateRequest(name="  New Acme Name  ")
    assert req.name == "New Acme Name"
    assert req.slug is None


def test_partial_update_slug_only() -> None:
    """Updating slug only is permitted."""
    req = WorkspaceUpdateRequest(slug="new-acme-slug")
    assert req.name is None
    assert req.slug == "new-acme-slug"


def test_update_both_name_and_slug() -> None:
    """Updating both name and slug is permitted."""
    req = WorkspaceUpdateRequest(name="New Acme", slug="new-acme")
    assert req.name == "New Acme"
    assert req.slug == "new-acme"


def test_workspace_update_rejects_invalid_name() -> None:
    """Invalid name in update request is rejected using the same rules."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceUpdateRequest(name="   ")
    assert "Workspace name cannot be empty or whitespace" in str(exc_info.value)


def test_workspace_update_rejects_invalid_slug() -> None:
    """Invalid slug in update request is rejected using the same rules."""
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceUpdateRequest(slug="Invalid_Slug!")
    assert "Invalid workspace slug format" in str(exc_info.value)


@pytest.mark.parametrize(
    "extra_field",
    [
        {"id": str(uuid.uuid4())},
        {"created_at": "2026-01-01T00:00:00Z"},
        {"updated_at": "2026-01-01T00:00:00Z"},
        {"deleted_at": "2026-01-01T00:00:00Z"},
        {"owner_id": str(uuid.uuid4())},
    ],
)
def test_workspace_update_forbids_extra_fields(extra_field: dict[str, str]) -> None:
    """WorkspaceUpdateRequest must forbid modification of IDs, timestamps, or deleted_at."""
    data = {"name": "Valid Name", **extra_field}
    with pytest.raises(ValidationError) as exc_info:
        WorkspaceUpdateRequest(**data)  # type: ignore[arg-type]
    assert "Extra inputs are not permitted" in str(exc_info.value)


# ---------------------------------------------------------------------------
# MemberInviteRequest Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_email,expected_email",
    [
        ("user@example.com", "user@example.com"),
        ("User@Example.COM", "user@example.com"),
        ("  Jane.Doe@SupportFlow.AI  ", "jane.doe@supportflow.ai"),
        ("agent+support@sub.domain.co.uk", "agent+support@sub.domain.co.uk"),
    ],
)
def test_member_invite_valid_emails_normalized(raw_email: str, expected_email: str) -> None:
    """Invitation emails are validated and normalized to lowercase and trimmed."""
    req = MemberInviteRequest(email=raw_email, role=WorkspaceRole.AGENT)
    assert req.email == expected_email


@pytest.mark.parametrize(
    "invalid_email",
    [
        "notanemail",
        "missing@domain",
        "@missinguser.com",
        "spaces in@email.com",
        "",
    ],
)
def test_member_invite_invalid_email_rejected(invalid_email: str) -> None:
    """Invalid emails must raise ValidationError."""
    with pytest.raises(ValidationError):
        MemberInviteRequest(email=invalid_email, role=WorkspaceRole.AGENT)


@pytest.mark.parametrize("role", list(WorkspaceRole))
def test_member_invite_accepts_all_workspace_roles(role: WorkspaceRole) -> None:
    """MemberInviteRequest accepts all canonical WorkspaceRole values."""
    req = MemberInviteRequest(email="invitee@example.com", role=role)
    assert req.role == role
    assert isinstance(req.role, WorkspaceRole)


def test_member_invite_rejects_invalid_role() -> None:
    """MemberInviteRequest rejects unknown roles."""
    with pytest.raises(ValidationError) as exc_info:
        MemberInviteRequest(email="invitee@example.com", role="superadmin")  # type: ignore[arg-type]
    assert "Input should be 'owner', 'admin', 'agent' or 'viewer'" in str(exc_info.value)


# ---------------------------------------------------------------------------
# MemberUpdateRoleRequest Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", list(WorkspaceRole))
def test_member_update_role_accepts_all_workspace_roles(role: WorkspaceRole) -> None:
    """MemberUpdateRoleRequest accepts all canonical WorkspaceRole values."""
    req = MemberUpdateRoleRequest(role=role)
    assert req.role == role


def test_member_update_role_rejects_invalid_role() -> None:
    """MemberUpdateRoleRequest rejects unknown roles."""
    with pytest.raises(ValidationError) as exc_info:
        MemberUpdateRoleRequest(role="moderator")  # type: ignore[arg-type]
    assert "Input should be 'owner', 'admin', 'agent' or 'viewer'" in str(exc_info.value)


def test_member_update_role_forbids_extra_fields() -> None:
    """MemberUpdateRoleRequest forbids unexpected extra attributes."""
    with pytest.raises(ValidationError):
        MemberUpdateRoleRequest(role=WorkspaceRole.AGENT, user_id=str(uuid.uuid4()))  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# WorkspaceResponse Tests
# ---------------------------------------------------------------------------


def test_workspace_response_serialization_from_dict() -> None:
    """WorkspaceResponse serializes from a dictionary."""
    ws_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    data = {
        "id": ws_id,
        "name": "Acme Support",
        "slug": "acme-support",
        "created_at": now,
        "updated_at": now,
    }
    resp = WorkspaceResponse.model_validate(data)
    assert resp.id == ws_id
    assert resp.name == "Acme Support"
    assert resp.slug == "acme-support"
    assert resp.created_at == now
    assert resp.updated_at == now


def test_workspace_response_serialization_from_orm_attributes() -> None:
    """WorkspaceResponse serializes from an object with attributes (ORM model mock)."""
    class MockWorkspace:
        id = uuid.uuid4()
        name = "Enterprise Desk"
        slug = "enterprise-desk"
        created_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        updated_at = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
        deleted_at = None

    mock_ws = MockWorkspace()
    resp = WorkspaceResponse.model_validate(mock_ws)
    assert resp.id == mock_ws.id
    assert resp.name == mock_ws.name
    assert resp.slug == mock_ws.slug
    assert resp.created_at == mock_ws.created_at
    assert resp.updated_at == mock_ws.updated_at
    # Ensure deleted_at is not exposed
    assert not hasattr(resp, "deleted_at")


# ---------------------------------------------------------------------------
# WorkspaceMemberResponse & WorkspaceMemberListResponse Tests
# ---------------------------------------------------------------------------


def test_workspace_member_response_serialization_from_dict() -> None:
    """WorkspaceMemberResponse serializes from a dictionary."""
    mem_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    u_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    data = {
        "id": mem_id,
        "workspace_id": ws_id,
        "user_id": u_id,
        "role": WorkspaceRole.ADMIN,
        "status": MembershipStatus.ACTIVE,
        "joined_at": now,
        "created_at": now,
        "email": "admin@example.com",
        "full_name": "Admin User",
    }
    resp = WorkspaceMemberResponse.model_validate(data)
    assert resp.id == mem_id
    assert resp.workspace_id == ws_id
    assert resp.user_id == u_id
    assert resp.role == WorkspaceRole.ADMIN
    assert resp.status == MembershipStatus.ACTIVE
    assert resp.joined_at == now
    assert resp.email == "admin@example.com"
    assert resp.full_name == "Admin User"


def test_workspace_member_response_extracts_user_attributes_from_orm() -> None:
    """WorkspaceMemberResponse extracts user email and full_name from ORM user relationship."""
    class MockUser:
        id = uuid.uuid4()
        email = "saransh@example.com"
        full_name = "Saransh Sharma"
        hashed_password = "$argon2id$v=19$m=65536,t=3,p=1$secret"
        is_active = True
        is_verified = True
        last_login_at = datetime.now(timezone.utc)

    class MockMembership:
        id = uuid.uuid4()
        workspace_id = uuid.uuid4()
        user_id = MockUser.id
        role = WorkspaceRole.OWNER
        status = MembershipStatus.ACTIVE
        joined_at = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone.utc)
        created_at = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone.utc)
        user = MockUser()

    mock_m = MockMembership()
    resp = WorkspaceMemberResponse.model_validate(mock_m)
    assert resp.id == mock_m.id
    assert resp.workspace_id == mock_m.workspace_id
    assert resp.user_id == mock_m.user_id
    assert resp.role == WorkspaceRole.OWNER
    assert resp.status == MembershipStatus.ACTIVE
    assert resp.joined_at == mock_m.joined_at
    assert resp.created_at == mock_m.created_at
    assert resp.email == "saransh@example.com"
    assert resp.full_name == "Saransh Sharma"

    # Sensitive fields check: ensure no security fields are present in the response
    resp_dict = resp.model_dump()
    assert "hashed_password" not in resp_dict
    assert "is_active" not in resp_dict
    assert "is_verified" not in resp_dict
    assert "last_login_at" not in resp_dict
    assert "deleted_at" not in resp_dict


def test_workspace_member_list_response() -> None:
    """WorkspaceMemberListResponse serializes a list of members with total count."""
    ws_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    m1 = WorkspaceMemberResponse(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        user_id=uuid.uuid4(),
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
        joined_at=now,
        created_at=now,
        email="owner@example.com",
        full_name="Owner User",
    )
    m2 = WorkspaceMemberResponse(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        user_id=uuid.uuid4(),
        role=WorkspaceRole.VIEWER,
        status=MembershipStatus.INVITED,
        joined_at=None,
        created_at=now,
        email="viewer@example.com",
        full_name="Viewer User",
    )

    list_resp = WorkspaceMemberListResponse(members=[m1, m2], total=2)
    assert len(list_resp.members) == 2
    assert list_resp.total == 2
    assert list_resp.members[0].role == WorkspaceRole.OWNER
    assert list_resp.members[1].role == WorkspaceRole.VIEWER
    assert list_resp.members[1].joined_at is None


def test_workspace_member_list_response_empty() -> None:
    """WorkspaceMemberListResponse supports empty membership lists with total=0."""
    list_resp = WorkspaceMemberListResponse(members=[], total=0)
    assert list_resp.members == []
    assert list_resp.total == 0
