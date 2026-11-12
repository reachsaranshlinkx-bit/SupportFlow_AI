"""Unit and metadata inspection tests for SupportFlow domain models.

Validates Workspace, User, and WorkspaceMembership model definitions,
constraints, functional indexes, mixin inheritance, normalization, and relationships.
"""

from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from app.db.base import Base

pytestmark = pytest.mark.unit

from app.models import (
    MembershipStatus,
    RefreshToken,
    User,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
)


# -----------------------------------------------------------------------------
# Metadata Registration & Table/Column Inspection
# -----------------------------------------------------------------------------


def test_models_registered_in_base_metadata():
    """Verify all domain models register their tables in Base.metadata."""
    tables = Base.metadata.tables
    assert "workspaces" in tables
    assert "users" in tables
    assert "workspace_memberships" in tables
    assert "refresh_tokens" in tables


def test_workspace_table_and_column_names():
    """Verify workspaces table schema and column types."""
    table = Base.metadata.tables["workspaces"]
    expected_columns = {"id", "name", "slug", "created_at", "updated_at", "deleted_at"}
    assert set(table.columns.keys()) == expected_columns

    assert table.columns["name"].type.length == 255
    assert not table.columns["name"].nullable
    assert table.columns["slug"].type.length == 63
    assert not table.columns["slug"].nullable


def test_user_table_and_column_names():
    """Verify users table schema and column types."""
    table = Base.metadata.tables["users"]
    expected_columns = {
        "id",
        "email",
        "full_name",
        "hashed_password",
        "is_active",
        "is_verified",
        "last_login_at",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert set(table.columns.keys()) == expected_columns

    assert table.columns["email"].type.length == 255
    assert not table.columns["email"].nullable
    assert table.columns["full_name"].type.length == 255
    assert not table.columns["full_name"].nullable
    assert table.columns["hashed_password"].type.length == 255
    assert not table.columns["hashed_password"].nullable
    assert not table.columns["is_active"].nullable
    assert not table.columns["is_verified"].nullable
    assert table.columns["last_login_at"].nullable


def test_workspace_membership_table_and_column_names():
    """Verify workspace_memberships table schema and column types."""
    table = Base.metadata.tables["workspace_memberships"]
    expected_columns = {
        "id",
        "workspace_id",
        "user_id",
        "invited_by_id",
        "role",
        "status",
        "joined_at",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" not in table.columns

    assert table.columns["role"].type.length == 32
    assert not table.columns["role"].nullable
    assert table.columns["status"].type.length == 32
    assert not table.columns["status"].nullable
    assert table.columns["joined_at"].nullable
    assert table.columns["invited_by_id"].nullable


def test_refresh_token_table_and_column_names():
    """Verify refresh_tokens table schema and column types."""
    table = Base.metadata.tables["refresh_tokens"]
    expected_columns = {
        "id",
        "user_id",
        "token_hash",
        "family_id",
        "is_revoked",
        "expires_at",
        "user_agent",
        "ip_address",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" not in table.columns

    assert table.columns["token_hash"].type.length == 64
    assert not table.columns["token_hash"].nullable
    assert not table.columns["user_id"].nullable
    assert not table.columns["family_id"].nullable
    assert not table.columns["is_revoked"].nullable
    assert not table.columns["expires_at"].nullable
    assert table.columns["user_agent"].nullable
    assert table.columns["user_agent"].type.length == 512
    assert table.columns["ip_address"].nullable
    assert table.columns["ip_address"].type.length == 45


# -----------------------------------------------------------------------------
# UUID Primary Keys & Mixin Inheritance
# -----------------------------------------------------------------------------


def test_uuid_primary_keys_and_mixins():
    """Verify UUID primary keys and mixin inheritance on instantiated models."""
    workspace = Workspace(name="Acme Corp", slug="acme")
    user = User(
        email="alex@example.com",
        full_name="Alex Mercer",
        hashed_password="$argon2id$v=19$m=65536,t=3,p=1$fakehash",
    )
    membership = WorkspaceMembership(
        workspace_id=workspace.id,
        user_id=user.id,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )
    token = RefreshToken(
        user_id=user.id,
        token_hash="a" * 64,
        family_id=uuid.uuid4(),
        expires_at=datetime.now(timezone.utc),
    )

    # UUID primary keys
    assert isinstance(workspace.id, uuid.UUID)
    assert workspace.id.version == 4
    assert isinstance(user.id, uuid.UUID)
    assert user.id.version == 4
    assert isinstance(membership.id, uuid.UUID)
    assert membership.id.version == 4
    assert isinstance(token.id, uuid.UUID)
    assert token.id.version == 4

    # Timestamp mixin
    assert isinstance(workspace.created_at, datetime)
    assert isinstance(workspace.updated_at, datetime)
    assert isinstance(user.created_at, datetime)
    assert isinstance(user.updated_at, datetime)
    assert isinstance(membership.created_at, datetime)
    assert isinstance(membership.updated_at, datetime)
    assert isinstance(token.created_at, datetime)
    assert isinstance(token.updated_at, datetime)

    # SoftDelete mixin
    assert workspace.deleted_at is None
    assert not workspace.is_deleted
    assert user.deleted_at is None
    assert not user.is_deleted
    assert not hasattr(membership, "deleted_at")


# -----------------------------------------------------------------------------
# Workspace Slug Normalization & Validation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_slug,expected_normalized",
    [
        ("acme", "acme"),
        ("  support-flow  ", "support-flow"),
        ("PROD-ALPHA-1", "prod-alpha-1"),
        ("  my-workspace-99  ", "my-workspace-99"),
        ("single123", "single123"),
    ],
)
def test_workspace_slug_normalization(raw_slug: str, expected_normalized: str):
    """Verify workspace slugs are trimmed and lowercased upon assignment."""
    w = Workspace(name="Acme", slug=raw_slug)
    assert w.slug == expected_normalized

    w.slug = raw_slug
    assert w.slug == expected_normalized


@pytest.mark.parametrize(
    "invalid_slug",
    [
        "",
        "   ",
        "-leading-hyphen",
        "trailing-hyphen-",
        "consecutive--hyphens",
        "invalid_underscore",
        "has spaces",
        "punctuation!mark",
        "a" * 64,  # Exceeds max length of 63
    ],
)
def test_workspace_slug_rejection(invalid_slug: str):
    """Verify invalid slug patterns are rejected with ValueError."""
    with pytest.raises(ValueError):
        Workspace(name="Acme", slug=invalid_slug)


def test_workspace_name_validation():
    """Verify workspace name normalization and validation."""
    w = Workspace(name="  Acme Corp  ", slug="acme")
    assert w.name == "Acme Corp"

    with pytest.raises(ValueError):
        Workspace(name="   ", slug="acme")

    with pytest.raises(ValueError):
        Workspace(name="A" * 256, slug="acme")


# -----------------------------------------------------------------------------
# User Email Normalization & Validation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_email,expected_normalized",
    [
        ("User@Example.COM", "user@example.com"),
        ("  Dev.Lead@supportflow.io  ", "dev.lead@supportflow.io"),
        ("TEST+LABEL@DOMAIN.ORG", "test+label@domain.org"),
    ],
)
def test_user_email_normalization(raw_email: str, expected_normalized: str):
    """Verify user emails are trimmed and converted to lowercase."""
    u = User(email=raw_email, full_name="Test User")
    assert u.email == expected_normalized


@pytest.mark.parametrize(
    "invalid_email",
    [
        "",
        "   ",
        "not-an-email",
        "@missing-local.com",
        "missing-domain@",
        "missing-tld@domain",
        "a" * 250 + "@example.com",  # Exceeds 255 chars
    ],
)
def test_user_email_rejection(invalid_email: str):
    """Verify empty, whitespace-only, and malformed emails are rejected."""
    with pytest.raises(ValueError):
        User(email=invalid_email, full_name="Test User")


def test_user_full_name_validation():
    """Verify user full name normalization and validation."""
    u = User(email="test@example.com", full_name="  Jane Doe  ")
    assert u.full_name == "Jane Doe"

    with pytest.raises(ValueError):
        User(email="test@example.com", full_name="   ")

    with pytest.raises(ValueError):
        User(email="test@example.com", full_name="A" * 256)


# -----------------------------------------------------------------------------
# WorkspaceMembership Roles & Statuses
# -----------------------------------------------------------------------------


def test_workspace_roles_enum_and_values():
    """Verify WorkspaceRole StrEnum defines expected roles."""
    expected = {"owner", "admin", "agent", "viewer"}
    assert {r.value for r in WorkspaceRole} == expected

    # Accepts enum member
    m1 = WorkspaceMembership(role=WorkspaceRole.OWNER, status=MembershipStatus.ACTIVE)
    assert m1.role == "owner"

    # Accepts raw string matching enum
    m2 = WorkspaceMembership(role="admin", status=MembershipStatus.ACTIVE)
    assert m2.role == "admin"

    with pytest.raises(ValueError, match="Invalid workspace role"):
        WorkspaceMembership(role="superadmin", status=MembershipStatus.ACTIVE)


def test_workspace_membership_role_has_no_defaults():
    """Verify role column is non-nullable and has no Python- or server-side default."""
    table = Base.metadata.tables["workspace_memberships"]
    role_col = table.columns["role"]

    assert not role_col.nullable
    assert role_col.default is None
    assert role_col.server_default is None

    # Role is not implicitly assigned when omitted on instantiation
    m = WorkspaceMembership(status=MembershipStatus.ACTIVE)
    assert getattr(m, "role", None) is None

    # Status retains its invited default
    status_col = table.columns["status"]
    assert not status_col.nullable
    assert status_col.default is not None
    assert status_col.default.arg == MembershipStatus.INVITED


@pytest.mark.parametrize(
    "role",
    [
        WorkspaceRole.OWNER,
        WorkspaceRole.ADMIN,
        WorkspaceRole.AGENT,
        WorkspaceRole.VIEWER,
    ],
)
def test_explicit_valid_roles_accepted(role: WorkspaceRole):
    """Verify all valid roles can be explicitly supplied."""
    m = WorkspaceMembership(role=role, status=MembershipStatus.ACTIVE)
    assert m.role == role.value


def test_membership_statuses_enum_and_values():
    """Verify MembershipStatus StrEnum defines expected statuses."""
    expected = {"invited", "active", "suspended"}
    assert {s.value for s in MembershipStatus} == expected

    # Accepts enum member
    m1 = WorkspaceMembership(role=WorkspaceRole.AGENT, status=MembershipStatus.INVITED)
    assert m1.status == "invited"

    # Accepts raw string matching enum
    m2 = WorkspaceMembership(role=WorkspaceRole.AGENT, status="suspended")
    assert m2.status == "suspended"

    with pytest.raises(ValueError, match="Invalid membership status"):
        WorkspaceMembership(role=WorkspaceRole.AGENT, status="deleted")


# -----------------------------------------------------------------------------
# Database Constraints & Indexes Inspection
# -----------------------------------------------------------------------------


def test_workspace_constraints_and_functional_indexes():
    """Verify workspace named CHECK constraints and functional unique index."""
    table = Base.metadata.tables["workspaces"]

    # Named CHECK constraints
    check_names = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "ck_workspaces_slug_format" in check_names
    assert "ck_workspaces_name_not_empty" in check_names
    assert "ck_workspaces_slug_length" in check_names

    # Functional unique index on lower(slug)
    index_map = {idx.name: idx for idx in table.indexes}
    assert "uq_workspaces_lower_slug" in index_map
    lower_slug_idx = index_map["uq_workspaces_lower_slug"]
    assert lower_slug_idx.unique is True

    ddl = str(CreateIndex(lower_slug_idx).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX uq_workspaces_lower_slug ON workspaces (lower(slug))" in ddl


def test_user_constraints_and_functional_indexes():
    """Verify user named CHECK constraints and functional unique index."""
    table = Base.metadata.tables["users"]

    # Named CHECK constraints
    check_names = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "ck_users_email_not_empty" in check_names
    assert "ck_users_full_name_not_empty" in check_names
    assert "ck_users_hashed_password_not_empty" in check_names

    # Functional unique index on lower(email)
    index_map = {idx.name: idx for idx in table.indexes}
    assert "uq_users_lower_email" in index_map
    lower_email_idx = index_map["uq_users_lower_email"]
    assert lower_email_idx.unique is True

    ddl = str(CreateIndex(lower_email_idx).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX uq_users_lower_email ON users (lower(email))" in ddl

    # Verify no redundant index on is_active
    indexed_columns = [col.name for idx in table.indexes for col in idx.columns]
    assert "is_active" not in indexed_columns


def test_membership_foreign_keys_and_deletion_policies():
    """Verify membership foreign keys, CASCADE on workspace, RESTRICT on user, SET NULL on invited_by."""
    table = Base.metadata.tables["workspace_memberships"]

    fks = [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(fks) == 3

    fk_map = {fk.columns.keys()[0]: fk for fk in fks}
    assert "workspace_id" in fk_map
    assert "user_id" in fk_map
    assert "invited_by_id" in fk_map

    ws_fk = fk_map["workspace_id"]
    assert ws_fk.elements[0].column.table.name == "workspaces"
    assert ws_fk.ondelete == "CASCADE"
    assert ws_fk.name == "fk_workspace_memberships_workspace_id_workspaces"

    user_fk = fk_map["user_id"]
    assert user_fk.elements[0].column.table.name == "users"
    assert user_fk.ondelete == "RESTRICT"
    assert user_fk.name == "fk_workspace_memberships_user_id_users"

    invited_by_fk = fk_map["invited_by_id"]
    assert invited_by_fk.elements[0].column.table.name == "users"
    assert invited_by_fk.ondelete == "SET NULL"


def test_refresh_token_constraints_and_indexes():
    """Verify refresh_tokens constraints, unique index, and foreign key to users."""
    table = Base.metadata.tables["refresh_tokens"]

    # Foreign key to users with CASCADE
    fks = [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(fks) == 1
    fk = fks[0]
    assert fk.columns.keys()[0] == "user_id"
    assert fk.elements[0].column.table.name == "users"
    assert fk.ondelete == "CASCADE"
    assert fk.name == "fk_refresh_tokens_user_id_users"

    # Unique constraint on token_hash
    unique_constraints = [c for c in table.constraints if isinstance(c, UniqueConstraint)]
    assert len(unique_constraints) == 1
    assert unique_constraints[0].name == "uq_refresh_tokens_token_hash"
    assert set(unique_constraints[0].columns.keys()) == {"token_hash"}

    # Check constraint on token_hash length
    check_names = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "ck_refresh_tokens_token_hash_length" in check_names

    # Indexes (no redundant non-unique index on token_hash)
    index_names = {idx.name for idx in table.indexes}
    assert "ix_refresh_tokens_token_hash" not in index_names
    assert "ix_refresh_tokens_family_id" in index_names
    assert "ix_refresh_tokens_user_id" in index_names
    assert "ix_refresh_tokens_user_id_active" in index_names


def test_user_hashed_password_validation():
    """Verify User.hashed_password validator rules."""
    # Valid hash
    user = User(
        email="user@test.com",
        full_name="Valid User",
        hashed_password="$argon2id$v=19$m=65536,t=3,p=1$fakehash123",
    )
    assert user.hashed_password == "$argon2id$v=19$m=65536,t=3,p=1$fakehash123"

    # Non-string rejected
    with pytest.raises(TypeError, match="Hashed password must be a string"):
        User(email="user@test.com", full_name="User", hashed_password=12345)  # type: ignore

    # Empty or whitespace-only rejected
    with pytest.raises(ValueError, match="Hashed password cannot be empty or whitespace-only"):
        User(email="user@test.com", full_name="User", hashed_password="")

    with pytest.raises(ValueError, match="Hashed password cannot be empty or whitespace-only"):
        User(email="user@test.com", full_name="User", hashed_password="   ")

    # Exceeding 255 chars rejected
    with pytest.raises(ValueError, match="Hashed password exceeds 255 characters"):
        User(email="user@test.com", full_name="User", hashed_password="a" * 256)


def test_refresh_token_validation():
    """Verify RefreshToken validator rules."""
    user_id = uuid.uuid4()
    family_id = uuid.uuid4()
    valid_hash = "a" * 64

    # Valid token instantiation
    token = RefreshToken(
        user_id=user_id,
        token_hash=valid_hash,
        family_id=family_id,
        expires_at=datetime.now(timezone.utc),
    )
    assert token.token_hash == valid_hash

    # Uppercase normalized to lowercase
    token_upper = RefreshToken(
        user_id=user_id,
        token_hash=("A" * 32) + ("b" * 32),
        family_id=family_id,
        expires_at=datetime.now(timezone.utc),
    )
    assert token_upper.token_hash == ("a" * 32) + ("b" * 32)

    # Invalid length rejected
    with pytest.raises(ValueError, match="64-character lowercase SHA-256"):
        RefreshToken(
            user_id=user_id,
            token_hash="a" * 63,
            family_id=family_id,
            expires_at=datetime.now(timezone.utc),
        )

    # Non-hex characters rejected
    with pytest.raises(ValueError, match="64-character lowercase SHA-256"):
        RefreshToken(
            user_id=user_id,
            token_hash=("z" * 64),
            family_id=family_id,
            expires_at=datetime.now(timezone.utc),
        )

    # Non-string rejected
    with pytest.raises(TypeError, match="Token hash must be a string"):
        RefreshToken(
            user_id=user_id,
            token_hash=12345,  # type: ignore
            family_id=family_id,
            expires_at=datetime.now(timezone.utc),
        )

    # Timezone-aware UTC datetime accepted
    token_utc = RefreshToken(
        user_id=user_id,
        token_hash=valid_hash,
        family_id=family_id,
        expires_at=datetime.now(timezone.utc),
    )
    assert token_utc.expires_at.tzinfo == timezone.utc

    # Other timezone-aware datetime accepted
    other_tz = timezone(timedelta(hours=5, minutes=30))
    token_tz = RefreshToken(
        user_id=user_id,
        token_hash=valid_hash,
        family_id=family_id,
        expires_at=datetime.now(other_tz),
    )
    assert token_tz.expires_at.tzinfo == other_tz

    # Naive datetime rejected
    with pytest.raises(ValueError, match="expires_at must be a timezone-aware datetime"):
        RefreshToken(
            user_id=user_id,
            token_hash=valid_hash,
            family_id=family_id,
            expires_at=datetime(2026, 12, 1, 12, 0, 0),  # naive
        )

    # Non-datetime input rejected
    with pytest.raises(TypeError, match="expires_at must be a datetime object"):
        RefreshToken(
            user_id=user_id,
            token_hash=valid_hash,
            family_id=family_id,
            expires_at="2026-12-01T12:00:00Z",  # type: ignore
        )


def test_refresh_token_relationships():
    """Verify relationship between User and RefreshToken."""
    u = User(
        email="tokenuser@test.com",
        full_name="Token User",
        hashed_password="$argon2id$v=19$m=65536,t=3,p=1$fakehash123",
    )
    t = RefreshToken(
        user=u,
        token_hash="c" * 64,
        family_id=uuid.uuid4(),
        expires_at=datetime.now(timezone.utc),
    )
    assert t in u.refresh_tokens
    assert t.user is u


def test_membership_unique_and_check_constraints():
    """Verify membership composite unique constraint and named CHECK constraints."""
    table = Base.metadata.tables["workspace_memberships"]

    # Composite UniqueConstraint on (workspace_id, user_id)
    unique_constraints = [c for c in table.constraints if isinstance(c, UniqueConstraint)]
    assert len(unique_constraints) == 1
    uc = unique_constraints[0]
    assert uc.name == "uq_workspace_memberships_workspace_id_user_id"
    assert set(uc.columns.keys()) == {"workspace_id", "user_id"}

    # Named CHECK constraints
    check_names = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "ck_workspace_memberships_role" in check_names
    assert "ck_workspace_memberships_status" in check_names


def test_membership_indexes_and_active_owner_partial_index():
    """Verify workspace_memberships indexes and active owner partial unique index."""
    table = Base.metadata.tables["workspace_memberships"]
    index_map = {idx.name: idx for idx in table.indexes}

    # Standard indexes
    assert "ix_workspace_memberships_workspace_id" in index_map
    assert not index_map["ix_workspace_memberships_workspace_id"].unique

    assert "ix_workspace_memberships_user_id" in index_map
    assert not index_map["ix_workspace_memberships_user_id"].unique

    assert "ix_workspace_memberships_workspace_id_status" in index_map
    composite_idx = index_map["ix_workspace_memberships_workspace_id_status"]
    assert [c.name for c in composite_idx.columns] == ["workspace_id", "status"]
    assert not composite_idx.unique

    # Partial unique index for active owner invariant
    assert "uq_workspace_memberships_single_active_owner" in index_map
    owner_idx = index_map["uq_workspace_memberships_single_active_owner"]
    assert owner_idx.unique is True

    ddl = str(CreateIndex(owner_idx).compile(dialect=postgresql.dialect()))
    expected_ddl = (
        "CREATE UNIQUE INDEX uq_workspace_memberships_single_active_owner "
        "ON workspace_memberships (workspace_id) WHERE role = 'owner' AND status = 'active'"
    )
    assert ddl == expected_ddl


# -----------------------------------------------------------------------------
# SQLAlchemy Relationships Configuration
# -----------------------------------------------------------------------------


def test_workspace_membership_relationships():
    """Verify relationships between Workspace, User, and WorkspaceMembership."""
    # Workspace -> memberships
    ws_memberships_rel = Workspace.memberships.property
    assert ws_memberships_rel.back_populates == "workspace"
    assert ws_memberships_rel.passive_deletes is True
    assert ws_memberships_rel.cascade.delete_orphan is True
    assert ws_memberships_rel.lazy == "raise"

    # User -> memberships
    user_memberships_rel = User.memberships.property
    assert user_memberships_rel.back_populates == "user"
    assert user_memberships_rel.passive_deletes is True
    assert ws_memberships_rel.lazy == "raise"

    # WorkspaceMembership -> workspace
    membership_ws_rel = WorkspaceMembership.workspace.property
    assert membership_ws_rel.back_populates == "memberships"
    assert membership_ws_rel.lazy == "raise"

    # WorkspaceMembership -> user
    membership_user_rel = WorkspaceMembership.user.property
    assert membership_user_rel.back_populates == "memberships"
    assert membership_user_rel.lazy == "raise"


def test_in_memory_relationship_wiring():
    """Verify bidirectional relationship navigation works in-memory without database access."""
    ws = Workspace(name="SupportFlow AI", slug="supportflow-ai")
    u = User(
        email="owner@supportflow.ai",
        full_name="Platform Owner",
        hashed_password="$argon2id$v=19$m=65536,t=3,p=1$fakehash123",
    )
    m = WorkspaceMembership(
        workspace=ws,
        user=u,
        role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )

    assert m in ws.memberships
    assert m in u.memberships
    assert m.workspace is ws
    assert m.user is u
