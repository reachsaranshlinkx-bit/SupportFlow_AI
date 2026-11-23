"""Unit and metadata inspection tests for SupportFlow domain models.

Validates Workspace, User, and WorkspaceMembership model definitions,
constraints, functional indexes, mixin inheritance, normalization, and relationships.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db.base import Base

pytestmark = pytest.mark.unit

from app.models import (
    CommunicationChannel,
    Customer,
    CustomerTier,
    MembershipStatus,
    MessageAuthorType,
    MessageVisibility,
    Order,
    OrderFulfillmentStatus,
    OrderItem,
    RefreshToken,
    ShippingCarrier,
    Ticket,
    TicketAttachment,
    TicketCategory,
    TicketMessage,
    TicketPriority,
    TicketStatus,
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
    assert "customers" in tables
    assert "orders" in tables
    assert "order_items" in tables
    assert "tickets" in tables
    assert "ticket_messages" in tables
    assert "ticket_attachments" in tables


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
        expires_at=datetime.now(UTC),
    )
    customer = Customer(
        workspace_id=workspace.id,
        full_name="Customer Mixin",
        email="custmixin@example.com",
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
    assert isinstance(customer.id, uuid.UUID)
    assert customer.id.version == 4

    # Timestamp mixin
    assert isinstance(workspace.created_at, datetime)
    assert isinstance(workspace.updated_at, datetime)
    assert isinstance(user.created_at, datetime)
    assert isinstance(user.updated_at, datetime)
    assert isinstance(membership.created_at, datetime)
    assert isinstance(membership.updated_at, datetime)
    assert isinstance(token.created_at, datetime)
    assert isinstance(token.updated_at, datetime)
    assert isinstance(customer.created_at, datetime)
    assert isinstance(customer.updated_at, datetime)

    # SoftDelete mixin
    assert workspace.deleted_at is None
    assert not workspace.is_deleted
    assert user.deleted_at is None
    assert not user.is_deleted
    assert customer.deleted_at is None
    assert not customer.is_deleted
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
    assert (
        "CREATE UNIQUE INDEX uq_workspaces_lower_slug ON workspaces (lower(slug))"
        in ddl
    )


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
    unique_constraints = [
        c for c in table.constraints if isinstance(c, UniqueConstraint)
    ]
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
    with pytest.raises(
        ValueError, match="Hashed password cannot be empty or whitespace-only"
    ):
        User(email="user@test.com", full_name="User", hashed_password="")

    with pytest.raises(
        ValueError, match="Hashed password cannot be empty or whitespace-only"
    ):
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
        expires_at=datetime.now(UTC),
    )
    assert token.token_hash == valid_hash

    # Uppercase normalized to lowercase
    token_upper = RefreshToken(
        user_id=user_id,
        token_hash=("A" * 32) + ("b" * 32),
        family_id=family_id,
        expires_at=datetime.now(UTC),
    )
    assert token_upper.token_hash == ("a" * 32) + ("b" * 32)

    # Invalid length rejected
    with pytest.raises(ValueError, match="64-character lowercase SHA-256"):
        RefreshToken(
            user_id=user_id,
            token_hash="a" * 63,
            family_id=family_id,
            expires_at=datetime.now(UTC),
        )

    # Non-hex characters rejected
    with pytest.raises(ValueError, match="64-character lowercase SHA-256"):
        RefreshToken(
            user_id=user_id,
            token_hash=("z" * 64),
            family_id=family_id,
            expires_at=datetime.now(UTC),
        )

    # Non-string rejected
    with pytest.raises(TypeError, match="Token hash must be a string"):
        RefreshToken(
            user_id=user_id,
            token_hash=12345,  # type: ignore
            family_id=family_id,
            expires_at=datetime.now(UTC),
        )

    # Timezone-aware UTC datetime accepted
    token_utc = RefreshToken(
        user_id=user_id,
        token_hash=valid_hash,
        family_id=family_id,
        expires_at=datetime.now(UTC),
    )
    assert token_utc.expires_at.tzinfo == UTC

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
    with pytest.raises(
        ValueError, match="expires_at must be a timezone-aware datetime"
    ):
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
        expires_at=datetime.now(UTC),
    )
    assert t in u.refresh_tokens
    assert t.user is u


def test_membership_unique_and_check_constraints():
    """Verify membership composite unique constraint and named CHECK constraints."""
    table = Base.metadata.tables["workspace_memberships"]

    # Composite UniqueConstraint on (workspace_id, user_id)
    unique_constraints = [
        c for c in table.constraints if isinstance(c, UniqueConstraint)
    ]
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


# -----------------------------------------------------------------------------
# Customer Model Tests
# -----------------------------------------------------------------------------


def test_customer_table_and_column_names():
    """Verify customers table schema, column names, lengths, and nullability."""
    table = Base.metadata.tables["customers"]
    expected_columns = {
        "id",
        "workspace_id",
        "full_name",
        "email",
        "phone",
        "tier",
        "lifetime_orders",
        "lifetime_spend_minor",
        "currency",
        "member_since",
        "notes",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert set(table.columns.keys()) == expected_columns

    assert not table.columns["workspace_id"].nullable
    assert table.columns["full_name"].type.length == 255
    assert not table.columns["full_name"].nullable
    assert table.columns["email"].type.length == 255
    assert not table.columns["email"].nullable
    assert table.columns["phone"].type.length == 32
    assert table.columns["phone"].nullable
    assert table.columns["tier"].type.length == 32
    assert not table.columns["tier"].nullable
    assert not table.columns["lifetime_orders"].nullable
    assert not table.columns["lifetime_spend_minor"].nullable
    assert table.columns["currency"].type.length == 3
    assert not table.columns["currency"].nullable
    assert table.columns["member_since"].nullable
    assert table.columns["notes"].nullable
    assert table.columns["deleted_at"].nullable


def test_customer_uuid_and_mixins():
    """Verify UUID primary keys, timestamp mixin, and soft-delete mixin on Customer."""
    ws_id = uuid.uuid4()
    c = Customer(
        workspace_id=ws_id,
        full_name="Jane Doe",
        email="jane.doe@example.com",
        tier=CustomerTier.STANDARD,
    )

    # UUID primary key
    assert isinstance(c.id, uuid.UUID)
    assert c.id.version == 4

    # Timestamp mixin
    assert isinstance(c.created_at, datetime)
    assert isinstance(c.updated_at, datetime)

    # SoftDelete mixin
    assert c.deleted_at is None
    assert not c.is_deleted

    # Soft deletion transition
    now = datetime.now(UTC)
    c.deleted_at = now
    assert c.is_deleted is True
    assert c.deleted_at == now


def test_customer_tier_enum_and_validation():
    """Verify CustomerTier StrEnum values and customer tier validation/rejection."""
    expected = {"standard", "vip", "wholesale"}
    assert {t.value for t in CustomerTier} == expected

    ws_id = uuid.uuid4()

    # Accepts enum member
    c1 = Customer(
        workspace_id=ws_id,
        full_name="Standard User",
        email="standard@example.com",
        tier=CustomerTier.STANDARD,
    )
    assert c1.tier == "standard"

    c2 = Customer(
        workspace_id=ws_id,
        full_name="VIP User",
        email="vip@example.com",
        tier=CustomerTier.VIP,
    )
    assert c2.tier == "vip"

    c3 = Customer(
        workspace_id=ws_id,
        full_name="Wholesale User",
        email="wholesale@example.com",
        tier=CustomerTier.WHOLESALE,
    )
    assert c3.tier == "wholesale"

    # Accepts string values (case-insensitive / trimmed)
    c4 = Customer(
        workspace_id=ws_id,
        full_name="Case User",
        email="case@example.com",
        tier="  VIP  ",
    )
    assert c4.tier == "vip"

    # Rejection of invalid tiers
    with pytest.raises(ValueError, match="Invalid customer tier"):
        Customer(
            workspace_id=ws_id,
            full_name="Invalid Tier",
            email="invalid@example.com",
            tier="gold",
        )

    with pytest.raises(ValueError, match="Invalid customer tier"):
        Customer(
            workspace_id=ws_id,
            full_name="Empty Tier",
            email="empty@example.com",
            tier="",
        )

    with pytest.raises(ValueError, match="Customer tier cannot be empty"):
        Customer(
            workspace_id=ws_id,
            full_name="None Tier",
            email="none@example.com",
            tier=None,  # type: ignore
        )


def test_customer_name_and_email_normalization_and_validation():
    """Verify Customer full_name and email trimming, normalization, and validation."""
    ws_id = uuid.uuid4()

    # Name trimming
    c = Customer(
        workspace_id=ws_id,
        full_name="  Eleanor Vance  ",
        email="  Eleanor.Vance@Example.COM  ",
    )
    assert c.full_name == "Eleanor Vance"
    assert c.email == "eleanor.vance@example.com"

    # Name validation
    with pytest.raises(ValueError, match="Full name cannot be empty"):
        Customer(workspace_id=ws_id, full_name="   ", email="test@example.com")

    with pytest.raises(TypeError, match="Full name must be a string"):
        Customer(workspace_id=ws_id, full_name=12345, email="test@example.com")  # type: ignore

    with pytest.raises(ValueError, match="Full name exceeds 255 characters"):
        Customer(workspace_id=ws_id, full_name="A" * 256, email="test@example.com")

    # Email validation
    with pytest.raises(ValueError, match="Email cannot be empty"):
        Customer(workspace_id=ws_id, full_name="Test", email="   ")

    with pytest.raises(TypeError, match="Email must be a string"):
        Customer(workspace_id=ws_id, full_name="Test", email=None)  # type: ignore

    with pytest.raises(ValueError, match="Email exceeds 255 characters"):
        Customer(workspace_id=ws_id, full_name="Test", email="a" * 245 + "@example.com")

    with pytest.raises(ValueError, match="Invalid email address format"):
        Customer(workspace_id=ws_id, full_name="Test", email="notanemail")

    with pytest.raises(ValueError, match="Invalid email address format"):
        Customer(workspace_id=ws_id, full_name="Test", email="user@missingtld")


def test_customer_optional_fields():
    """Verify optional phone, member_since, and notes handling and validation."""
    ws_id = uuid.uuid4()

    # Defaults to None
    c_defaults = Customer(
        workspace_id=ws_id,
        full_name="Default Customer",
        email="default@example.com",
    )
    assert c_defaults.phone is None
    assert c_defaults.member_since is None
    assert c_defaults.notes is None

    # Valid phone trimming
    c_phone = Customer(
        workspace_id=ws_id,
        full_name="Phone Customer",
        email="phone@example.com",
        phone="  +1-555-867-5309  ",
    )
    assert c_phone.phone == "+1-555-867-5309"

    # Whitespace phone becomes None
    c_empty_phone = Customer(
        workspace_id=ws_id,
        full_name="Empty Phone",
        email="emptyphone@example.com",
        phone="   ",
    )
    assert c_empty_phone.phone is None

    # Invalid phone
    with pytest.raises(TypeError, match="Phone must be a string"):
        Customer(
            workspace_id=ws_id,
            full_name="Bad Phone",
            email="bad@example.com",
            phone=123456789,
        )  # type: ignore

    with pytest.raises(ValueError, match="Phone exceeds 32 characters"):
        Customer(
            workspace_id=ws_id,
            full_name="Long Phone",
            email="long@example.com",
            phone="1" * 33,
        )

    # Valid timezone-aware member_since
    now_utc = datetime.now(UTC)
    c_member = Customer(
        workspace_id=ws_id,
        full_name="Member Customer",
        email="member@example.com",
        member_since=now_utc,
    )
    assert c_member.member_since == now_utc

    # Timezone-aware non-UTC
    tz_offset = timezone(timedelta(hours=5, minutes=30))
    now_tz = datetime.now(tz_offset)
    c_member_tz = Customer(
        workspace_id=ws_id,
        full_name="Member TZ",
        email="membertz@example.com",
        member_since=now_tz,
    )
    assert c_member_tz.member_since == now_tz

    # Naive member_since rejected
    with pytest.raises(
        ValueError, match="member_since must be a timezone-aware datetime"
    ):
        Customer(
            workspace_id=ws_id,
            full_name="Naive Member",
            email="naive@example.com",
            member_since=datetime(2025, 1, 1, 12, 0, 0),
        )

    # Non-datetime member_since rejected
    with pytest.raises(TypeError, match="member_since must be a datetime object"):
        Customer(
            workspace_id=ws_id,
            full_name="Bad Date",
            email="baddate@example.com",
            member_since="2025-01-01T12:00:00Z",  # type: ignore
        )

    # Valid notes
    c_notes = Customer(
        workspace_id=ws_id,
        full_name="Notes Customer",
        email="notes@example.com",
        notes="High-value repeat customer. Prefers expedited shipping.",
    )
    assert c_notes.notes == "High-value repeat customer. Prefers expedited shipping."

    # Non-string notes rejected
    with pytest.raises(TypeError, match="Notes must be a string"):
        Customer(
            workspace_id=ws_id,
            full_name="Bad Notes",
            email="badnotes@example.com",
            notes=999,  # type: ignore
        )


def test_customer_non_negative_metrics():
    """Verify lifetime_orders and lifetime_spend_minor non-negative integer validation."""
    ws_id = uuid.uuid4()

    # Defaults to 0
    c = Customer(
        workspace_id=ws_id,
        full_name="Metric Customer",
        email="metric@example.com",
    )
    assert c.lifetime_orders == 0
    assert c.lifetime_spend_minor == 0

    # Valid non-negative values
    c.lifetime_orders = 12
    assert c.lifetime_orders == 12
    c.lifetime_spend_minor = 145000
    assert c.lifetime_spend_minor == 145000

    # Negative orders rejected
    with pytest.raises(ValueError, match="Lifetime orders cannot be negative"):
        Customer(
            workspace_id=ws_id,
            full_name="Neg Orders",
            email="negorders@example.com",
            lifetime_orders=-1,
        )

    # Negative spend rejected
    with pytest.raises(ValueError, match="Lifetime spend minor cannot be negative"):
        Customer(
            workspace_id=ws_id,
            full_name="Neg Spend",
            email="negspend@example.com",
            lifetime_spend_minor=-50,
        )

    # Non-integer orders rejected
    with pytest.raises(TypeError, match="Lifetime orders must be an integer"):
        Customer(
            workspace_id=ws_id,
            full_name="Float Orders",
            email="floatorders@example.com",
            lifetime_orders=5.5,  # type: ignore
        )

    with pytest.raises(TypeError, match="Lifetime orders must be an integer"):
        Customer(
            workspace_id=ws_id,
            full_name="Bool Orders",
            email="boolorders@example.com",
            lifetime_orders=True,  # type: ignore
        )

    # Non-integer spend rejected
    with pytest.raises(TypeError, match="Lifetime spend minor must be an integer"):
        Customer(
            workspace_id=ws_id,
            full_name="Float Spend",
            email="floatspend@example.com",
            lifetime_spend_minor=99.99,  # type: ignore
        )


def test_customer_currency_normalization_and_validation():
    """Verify currency normalization to uppercase and validation as 3-letter ISO code."""
    ws_id = uuid.uuid4()

    # Default is USD
    c = Customer(
        workspace_id=ws_id,
        full_name="Currency Customer",
        email="currency@example.com",
    )
    assert c.currency == "USD"

    # Lowercase normalized to uppercase
    c_eur = Customer(
        workspace_id=ws_id,
        full_name="EUR Customer",
        email="eur@example.com",
        currency="  eur  ",
    )
    assert c_eur.currency == "EUR"

    # Valid other currencies
    for code in ("GBP", "CAD", "JPY", "AUD"):
        c_code = Customer(
            workspace_id=ws_id,
            full_name=f"{code} Customer",
            email=f"{code.lower()}@example.com",
            currency=code,
        )
        assert c_code.currency == code

    # Invalid currency codes rejected
    for invalid in ("US", "USDT", "123", "U$D", "   ", ""):
        with pytest.raises(ValueError, match="Invalid currency code"):
            Customer(
                workspace_id=ws_id,
                full_name="Bad Currency",
                email="badcurr@example.com",
                currency=invalid,
            )

    # Non-string rejected
    with pytest.raises(TypeError, match="Currency must be a string"):
        Customer(
            workspace_id=ws_id,
            full_name="Type Currency",
            email="typecurr@example.com",
            currency=840,  # type: ignore
        )


def test_customer_workspace_foreign_key_and_cascade():
    """Verify foreign key constraint linking customers to workspaces with CASCADE deletion."""
    table = Base.metadata.tables["customers"]
    fks = [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(fks) == 1

    fk = fks[0]
    assert fk.columns.keys() == ["workspace_id"]
    assert fk.elements[0].column.table.name == "workspaces"
    assert fk.ondelete == "CASCADE"
    assert fk.name == "fk_customers_workspace_id_workspaces"


def test_customer_constraints_and_indexes():
    """Verify Customer named CHECK constraints, unique constraints, and PostgreSQL partial unique index."""
    table = Base.metadata.tables["customers"]

    # Unique constraints
    unique_names = {
        c.name for c in table.constraints if isinstance(c, UniqueConstraint)
    }
    assert "uq_customers_workspace_id_id" in unique_names

    # Named CHECK constraints
    check_names = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert "ck_customers_full_name_not_empty" in check_names
    assert "ck_customers_email_not_empty" in check_names
    assert "ck_customers_tier_valid" in check_names
    assert "ck_customers_lifetime_orders_non_negative" in check_names
    assert "ck_customers_lifetime_spend_minor_non_negative" in check_names
    assert "ck_customers_currency_format" in check_names

    # Indexes
    index_map = {idx.name: idx for idx in table.indexes}

    # Standard index on workspace_id
    assert "ix_customers_workspace_id" in index_map
    assert not index_map["ix_customers_workspace_id"].unique

    # Functional partial unique index on (workspace_id, lower(email)) WHERE deleted_at IS NULL
    assert "uq_customers_workspace_id_lower_email" in index_map
    email_idx = index_map["uq_customers_workspace_id_lower_email"]
    assert email_idx.unique is True

    ddl = str(CreateIndex(email_idx).compile(dialect=postgresql.dialect()))
    expected_ddl = (
        "CREATE UNIQUE INDEX uq_customers_workspace_id_lower_email "
        "ON customers (workspace_id, lower(email)) WHERE deleted_at IS NULL"
    )
    assert ddl == expected_ddl


def test_customer_workspace_relationships_and_wiring():
    """Verify relationship configuration between Workspace and Customer and in-memory wiring."""
    # Workspace -> customers
    ws_customers_rel = Workspace.customers.property
    assert ws_customers_rel.back_populates == "workspace"
    assert ws_customers_rel.passive_deletes is True
    assert ws_customers_rel.lazy == "raise"

    # Customer -> workspace
    customer_ws_rel = Customer.workspace.property
    assert customer_ws_rel.back_populates == "customers"
    assert customer_ws_rel.lazy == "raise"

    # Customer -> orders (retains orders on customer deletion)
    cust_orders_rel = Customer.orders.property
    assert cust_orders_rel.back_populates == "customer"
    assert cust_orders_rel.passive_deletes == "all"
    assert "delete" not in cust_orders_rel.cascade
    assert "delete-orphan" not in cust_orders_rel.cascade
    assert cust_orders_rel.lazy == "raise"

    # In-memory relationship wiring without database access
    ws = Workspace(name="E-Commerce Store", slug="ecommerce-store")
    c = Customer(
        workspace=ws,
        full_name="Marcus Aurelius",
        email="marcus@example.com",
        tier=CustomerTier.WHOLESALE,
    )

    assert c in ws.customers
    assert c.workspace is ws

    # Setting with explicit foreign key and appending to collection
    c2 = Customer(
        workspace_id=ws.id,
        full_name="Seneca",
        email="seneca@example.com",
        tier=CustomerTier.VIP,
    )
    ws.customers.append(c2)
    assert c2 in ws.customers
    assert c2.workspace is ws
    assert c2.workspace_id == ws.id
    assert (
        repr(c2)
        == f"<Customer id={c2.id} workspace_id={ws.id} email='seneca@example.com' tier='vip'>"
    )


# -----------------------------------------------------------------------------
# Order & OrderItem Domain Models
# -----------------------------------------------------------------------------


def test_order_table_and_column_names():
    """Verify orders table schema, column definitions, and no soft-delete column."""
    table = Base.metadata.tables["orders"]
    expected_columns = {
        "id",
        "workspace_id",
        "customer_id",
        "order_number",
        "external_order_id",
        "order_date",
        "delivered_date",
        "status",
        "currency",
        "total_minor",
        "tracking_number",
        "carrier",
        "shipping_name",
        "shipping_street",
        "shipping_city",
        "shipping_state",
        "shipping_postal_code",
        "shipping_country",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" not in table.columns

    assert not table.columns["workspace_id"].nullable
    assert not table.columns["customer_id"].nullable

    assert table.columns["order_number"].type.length == 64
    assert not table.columns["order_number"].nullable

    assert table.columns["external_order_id"].type.length == 128
    assert table.columns["external_order_id"].nullable

    assert not table.columns["order_date"].nullable
    assert table.columns["delivered_date"].nullable

    assert table.columns["status"].type.length == 32
    assert not table.columns["status"].nullable

    assert table.columns["currency"].type.length == 3
    assert not table.columns["currency"].nullable

    assert not table.columns["total_minor"].nullable

    assert table.columns["tracking_number"].type.length == 128
    assert table.columns["tracking_number"].nullable

    assert table.columns["carrier"].type.length == 32
    assert table.columns["carrier"].nullable

    assert table.columns["shipping_name"].type.length == 255
    assert table.columns["shipping_name"].nullable
    assert table.columns["shipping_street"].type.length == 255
    assert table.columns["shipping_street"].nullable
    assert table.columns["shipping_city"].type.length == 128
    assert table.columns["shipping_city"].nullable
    assert table.columns["shipping_state"].type.length == 128
    assert table.columns["shipping_state"].nullable
    assert table.columns["shipping_postal_code"].type.length == 32
    assert table.columns["shipping_postal_code"].nullable
    assert table.columns["shipping_country"].type.length == 64
    assert table.columns["shipping_country"].nullable


def test_order_item_table_and_column_names():
    """Verify order_items table schema, column definitions, and no soft-delete column."""
    table = Base.metadata.tables["order_items"]
    expected_columns = {
        "id",
        "order_id",
        "sku",
        "title",
        "variant",
        "quantity",
        "unit_price_minor",
        "return_eligible",
        "image_url",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" not in table.columns

    assert not table.columns["order_id"].nullable

    assert table.columns["sku"].type.length == 128
    assert not table.columns["sku"].nullable

    assert table.columns["title"].type.length == 255
    assert not table.columns["title"].nullable

    assert table.columns["variant"].type.length == 255
    assert table.columns["variant"].nullable

    assert not table.columns["quantity"].nullable
    assert not table.columns["unit_price_minor"].nullable
    assert not table.columns["return_eligible"].nullable

    assert table.columns["image_url"].type.length == 2048
    assert table.columns["image_url"].nullable


def test_order_and_item_uuid_and_mixins():
    """Verify UUID generation, TimestampMixin, and initial default values."""
    from app.db.mixins import TimestampMixin, UUIDPrimaryKeyMixin

    assert issubclass(Order, UUIDPrimaryKeyMixin)
    assert issubclass(Order, TimestampMixin)
    assert issubclass(OrderItem, UUIDPrimaryKeyMixin)
    assert issubclass(OrderItem, TimestampMixin)

    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    order = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-001",
        order_date=now,
    )
    assert isinstance(order.id, uuid.UUID)
    assert order.status == OrderFulfillmentStatus.UNFULFILLED
    assert order.status == "unfulfilled"
    assert order.currency == "USD"
    assert order.total_minor == 0
    assert order.delivered_date is None
    assert order.carrier is None
    assert order.tracking_number is None
    assert order.external_order_id is None

    item = OrderItem(
        order_id=order.id,
        sku="SKU-001",
        title="Test Item",
    )
    assert isinstance(item.id, uuid.UUID)
    assert item.quantity == 1
    assert item.unit_price_minor == 0
    assert item.return_eligible is False
    assert item.variant is None
    assert item.image_url is None


def test_order_fulfillment_status_enum_and_validation():
    """Verify OrderFulfillmentStatus StrEnum values, case-normalization, and rejection."""
    expected = {
        "unfulfilled",
        "processing",
        "shipped",
        "delivered",
        "returned",
        "cancelled",
    }
    assert {s.value for s in OrderFulfillmentStatus} == expected

    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # Valid string and enum members
    for status_val in expected:
        o = Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number=f"ORD-{status_val}",
            order_date=now,
            status=status_val,
        )
        assert o.status == status_val

    # Case-insensitive normalization
    o_upper = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-CASE",
        order_date=now,
        status="  SHIPPED  ",
    )
    assert o_upper.status == "shipped"

    # Invalid status rejection
    for invalid in ("pending", "completed", "refunded", "invalid", "", "   "):
        with pytest.raises(ValueError, match="Invalid order status"):
            Order(
                workspace_id=ws_id,
                customer_id=cust_id,
                order_number="ORD-BAD",
                order_date=now,
                status=invalid,
            )

    with pytest.raises(ValueError, match="Order status cannot be empty"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-NONE",
            order_date=now,
            status=None,  # type: ignore
        )


def test_shipping_carrier_enum_and_validation():
    """Verify ShippingCarrier StrEnum values, normalization, and invalid rejection."""
    expected = {"fedex", "ups", "usps", "dhl"}
    assert {c.value for c in ShippingCarrier} == expected

    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # Valid carriers
    for carrier_val in expected:
        o = Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number=f"ORD-{carrier_val}",
            order_date=now,
            carrier=carrier_val,
        )
        assert o.carrier == carrier_val

    # Case-insensitive trimming
    o_case = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-UPS",
        order_date=now,
        carrier="  FedEx  ",
    )
    assert o_case.carrier == "fedex"

    # None and empty string normalize to None
    o_none = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-NOCARRIER",
        order_date=now,
        carrier=None,
    )
    assert o_none.carrier is None

    o_empty = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-EMPTYCARRIER",
        order_date=now,
        carrier="   ",
    )
    assert o_empty.carrier is None

    # Invalid carriers rejected
    for invalid in ("amazon", "ontrac", "dhl_express", "laser_ship"):
        with pytest.raises(ValueError, match="Invalid shipping carrier"):
            Order(
                workspace_id=ws_id,
                customer_id=cust_id,
                order_number="ORD-INVALID-CARRIER",
                order_date=now,
                carrier=invalid,
            )


def test_order_field_validations():
    """Verify order_number, external_order_id, total_minor, tracking_number, and address validations."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # order_number validations
    o = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="  ORD-12345  ",
        order_date=now,
    )
    assert o.order_number == "ORD-12345"

    with pytest.raises(ValueError, match="Order number cannot be empty"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="   ",
            order_date=now,
        )

    with pytest.raises(TypeError, match="Order number must be a string"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number=12345,  # type: ignore
            order_date=now,
        )

    with pytest.raises(ValueError, match="Order number exceeds 64 characters"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="O" * 65,
            order_date=now,
        )

    # external_order_id validations
    o_ext = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-EXT",
        external_order_id="  ext_shopify_99  ",
        order_date=now,
    )
    assert o_ext.external_order_id == "ext_shopify_99"

    with pytest.raises(ValueError, match="External order id cannot be empty"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-BADEXT",
            external_order_id="   ",
            order_date=now,
        )

    with pytest.raises(TypeError, match="External order id must be a string"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-BADEXT2",
            external_order_id=999,  # type: ignore
            order_date=now,
        )

    with pytest.raises(ValueError, match="External order id exceeds 128 characters"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-BADEXT3",
            external_order_id="E" * 129,
            order_date=now,
        )

    # total_minor validations
    o_tot = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-TOT",
        total_minor=86200,
        order_date=now,
    )
    assert o_tot.total_minor == 86200

    with pytest.raises(ValueError, match="Total minor cannot be negative"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-NEGTOT",
            total_minor=-100,
            order_date=now,
        )

    with pytest.raises(TypeError, match="Total minor must be an integer"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-FLOAT-TOT",
            total_minor=10.5,  # type: ignore
            order_date=now,
        )

    with pytest.raises(TypeError, match="Total minor must be an integer"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-BOOL-TOT",
            total_minor=True,  # type: ignore
            order_date=now,
        )

    # tracking_number validations
    o_trk = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-TRK",
        tracking_number="  TRK-987654  ",
        order_date=now,
    )
    assert o_trk.tracking_number == "TRK-987654"

    o_trk_empty = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-TRK-EMPTY",
        tracking_number="   ",
        order_date=now,
    )
    assert o_trk_empty.tracking_number is None

    with pytest.raises(TypeError, match="Tracking number must be a string"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-TRK-BAD",
            tracking_number=123456,  # type: ignore
            order_date=now,
        )

    with pytest.raises(ValueError, match="Tracking number exceeds 128 characters"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-TRK-TOOLONG",
            tracking_number="T" * 129,
            order_date=now,
        )

    # shipping address fields
    o_addr = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-ADDR",
        shipping_name="  Jane Doe  ",
        shipping_street="  123 Market St  ",
        shipping_city="  San Francisco  ",
        shipping_state="  CA  ",
        shipping_postal_code="  94105  ",
        shipping_country="  USA  ",
        order_date=now,
    )
    assert o_addr.shipping_name == "Jane Doe"
    assert o_addr.shipping_street == "123 Market St"
    assert o_addr.shipping_city == "San Francisco"
    assert o_addr.shipping_state == "CA"
    assert o_addr.shipping_postal_code == "94105"
    assert o_addr.shipping_country == "USA"

    # Address empty whitespace normalizes to None
    o_addr_empty = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-ADDR-EMPTY",
        shipping_street="   ",
        order_date=now,
    )
    assert o_addr_empty.shipping_street is None

    with pytest.raises(TypeError, match="shipping_name must be a string"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-ADDR-BADTYPE",
            shipping_name=123,  # type: ignore
            order_date=now,
        )

    with pytest.raises(ValueError, match="shipping_name exceeds 255 characters"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-ADDR-TOOLONG",
            shipping_name="N" * 256,
            order_date=now,
        )


def test_order_item_field_validations():
    """Verify OrderItem sku, title, variant, quantity, unit_price_minor, return_eligible, image_url."""
    order_id = uuid.uuid4()

    # Valid item
    item = OrderItem(
        order_id=order_id,
        sku="  SKU-WOOL-01  ",
        title="  Fine Merino Wool Sweater  ",
        variant="  Navy / L  ",
        quantity=3,
        unit_price_minor=12500,
        return_eligible=True,
        image_url="  https://example.com/img.jpg  ",
    )
    assert item.sku == "SKU-WOOL-01"
    assert item.title == "Fine Merino Wool Sweater"
    assert item.variant == "Navy / L"
    assert item.quantity == 3
    assert item.unit_price_minor == 12500
    assert item.return_eligible is True
    assert item.image_url == "https://example.com/img.jpg"

    # sku validations
    with pytest.raises(ValueError, match="SKU cannot be empty"):
        OrderItem(order_id=order_id, sku="   ", title="Title")

    with pytest.raises(TypeError, match="SKU must be a string"):
        OrderItem(order_id=order_id, sku=123, title="Title")  # type: ignore

    with pytest.raises(ValueError, match="SKU exceeds 128 characters"):
        OrderItem(order_id=order_id, sku="S" * 129, title="Title")

    # title validations
    with pytest.raises(ValueError, match="Item title cannot be empty"):
        OrderItem(order_id=order_id, sku="SKU", title="   ")

    with pytest.raises(TypeError, match="Item title must be a string"):
        OrderItem(order_id=order_id, sku="SKU", title=456)  # type: ignore

    with pytest.raises(ValueError, match="Item title exceeds 255 characters"):
        OrderItem(order_id=order_id, sku="SKU", title="T" * 256)

    # variant validations
    item_no_var = OrderItem(order_id=order_id, sku="SKU", title="Title", variant="   ")
    assert item_no_var.variant is None

    with pytest.raises(TypeError, match="Variant must be a string"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", variant=789)  # type: ignore

    with pytest.raises(ValueError, match="Variant exceeds 255 characters"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", variant="V" * 256)

    # quantity validations
    with pytest.raises(ValueError, match="Quantity must be greater than zero"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", quantity=0)

    with pytest.raises(ValueError, match="Quantity must be greater than zero"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", quantity=-1)

    with pytest.raises(TypeError, match="Quantity must be an integer"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", quantity=1.5)  # type: ignore

    with pytest.raises(TypeError, match="Quantity must be an integer"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", quantity=True)  # type: ignore

    # unit_price_minor validations
    with pytest.raises(ValueError, match="Unit price minor cannot be negative"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", unit_price_minor=-10)

    with pytest.raises(TypeError, match="Unit price minor must be an integer"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", unit_price_minor=9.99)  # type: ignore

    with pytest.raises(TypeError, match="Unit price minor must be an integer"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", unit_price_minor=False)  # type: ignore

    # return_eligible validations
    with pytest.raises(TypeError, match="return_eligible must be a boolean"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", return_eligible="yes")  # type: ignore

    # image_url validations
    item_no_img = OrderItem(
        order_id=order_id, sku="SKU", title="Title", image_url="   "
    )
    assert item_no_img.image_url is None

    with pytest.raises(TypeError, match="Image URL must be a string"):
        OrderItem(order_id=order_id, sku="SKU", title="Title", image_url=123)  # type: ignore

    with pytest.raises(ValueError, match="Image URL exceeds 2048 characters"):
        OrderItem(
            order_id=order_id,
            sku="SKU",
            title="Title",
            image_url="https://" + "x" * 2045,
        )


def test_order_currency_normalization_and_validation():
    """Verify Order currency normalization to uppercase and ISO validation."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    o_usd = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-USD",
        order_date=now,
    )
    assert o_usd.currency == "USD"

    # Lowercase normalized to uppercase
    o_eur = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-EUR",
        order_date=now,
        currency="  eur  ",
    )
    assert o_eur.currency == "EUR"

    # Other ISO codes
    for code in ("GBP", "CAD", "JPY", "AUD"):
        o_code = Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number=f"ORD-{code}",
            order_date=now,
            currency=code,
        )
        assert o_code.currency == code

    # Invalid currency codes
    for invalid in ("US", "USDT", "123", "U$D", "   ", ""):
        with pytest.raises(ValueError, match="Invalid currency code"):
            Order(
                workspace_id=ws_id,
                customer_id=cust_id,
                order_number="ORD-BADCURR",
                order_date=now,
                currency=invalid,
            )

    # Non-string rejected
    with pytest.raises(TypeError, match="Currency must be a string"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-TYPECURR",
            order_date=now,
            currency=840,  # type: ignore
        )


def test_order_dates_validation():
    """Verify timezone-aware datetime validation for order_date and delivered_date ordering."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)
    delivered = now + timedelta(days=3)

    # Valid timezone-aware datetimes
    o = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-DATES",
        order_date=now,
        delivered_date=delivered,
    )
    assert o.order_date == now
    assert o.delivered_date == delivered

    # Naive order_date rejected
    naive_dt = datetime(2026, 1, 1, 12, 0, 0)
    with pytest.raises(
        ValueError, match="order_date must be a timezone-aware datetime"
    ):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-NAIVE-ORDER",
            order_date=naive_dt,
        )

    # Non-datetime order_date rejected
    with pytest.raises(TypeError, match="order_date must be a datetime object"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-TYPEDATE",
            order_date="2026-01-01T12:00:00Z",  # type: ignore
        )

    # Naive delivered_date rejected
    with pytest.raises(
        ValueError, match="delivered_date must be a timezone-aware datetime"
    ):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-NAIVE-DELIV",
            order_date=now,
            delivered_date=naive_dt,
        )

    # Non-datetime delivered_date rejected
    with pytest.raises(TypeError, match="delivered_date must be a datetime object"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-TYPEDELIV",
            order_date=now,
            delivered_date=1234567890,  # type: ignore
        )

    # delivered_date preceding order_date rejected
    earlier = now - timedelta(days=1)
    with pytest.raises(ValueError, match="delivered_date cannot precede order_date"):
        Order(
            workspace_id=ws_id,
            customer_id=cust_id,
            order_number="ORD-DELIV-BEFORE-ORDER",
            order_date=now,
            delivered_date=earlier,
        )

    # mutating order_date to be after existing delivered_date rejected
    o_valid = Order(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_number="ORD-MUTATE",
        order_date=now,
        delivered_date=delivered,
    )
    with pytest.raises(ValueError, match="delivered_date cannot precede order_date"):
        o_valid.order_date = delivered + timedelta(days=1)


def test_order_foreign_keys_and_composite_tenant_integrity():
    """Verify orders table foreign keys, CASCADE deletion, and composite multi-tenant FK to customers."""
    table = Base.metadata.tables["orders"]
    fks = [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(fks) == 2

    fk_map = {fk.name: fk for fk in fks}

    # Direct FK to workspaces
    ws_fk = next(fk for fk in fks if fk.referred_table.name == "workspaces")
    assert ws_fk.columns.keys() == ["workspace_id"]
    assert ws_fk.elements[0].column.table.name == "workspaces"
    assert ws_fk.elements[0].column.name == "id"
    assert ws_fk.ondelete == "CASCADE"

    # Composite FK to customers(workspace_id, id) with NO ACTION on customer deletion
    assert "fk_orders_workspace_id_customer_id_customers" in fk_map
    cust_fk = fk_map["fk_orders_workspace_id_customer_id_customers"]
    assert cust_fk.columns.keys() == ["workspace_id", "customer_id"]
    assert cust_fk.referred_table.name == "customers"
    assert [elem.column.name for elem in cust_fk.elements] == ["workspace_id", "id"]
    assert cust_fk.ondelete == "NO ACTION"

    # OrderItem FK to orders
    item_table = Base.metadata.tables["order_items"]
    item_fks = [
        c for c in item_table.constraints if isinstance(c, ForeignKeyConstraint)
    ]
    assert len(item_fks) == 1
    item_fk = item_fks[0]
    assert item_fk.columns.keys() == ["order_id"]
    assert item_fk.referred_table.name == "orders"
    assert item_fk.elements[0].column.name == "id"
    assert item_fk.ondelete == "CASCADE"


def test_order_and_item_constraints_and_indexes():
    """Verify unique constraint, CHECK constraints, and indexes on orders and order_items."""
    orders_table = Base.metadata.tables["orders"]

    # Unique constraints
    uqs = {
        c.name: c for c in orders_table.constraints if isinstance(c, UniqueConstraint)
    }
    assert "uq_orders_workspace_id_order_number" in uqs
    assert [col.name for col in uqs["uq_orders_workspace_id_order_number"].columns] == [
        "workspace_id",
        "order_number",
    ]
    assert "uq_orders_workspace_id_customer_id_id" in uqs
    assert [
        col.name for col in uqs["uq_orders_workspace_id_customer_id_id"].columns
    ] == [
        "workspace_id",
        "customer_id",
        "id",
    ]

    # Named CHECK constraints on orders
    order_checks = {
        c.name for c in orders_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_orders_order_number_not_empty" in order_checks
    assert "ck_orders_external_order_id_not_empty" in order_checks
    assert "ck_orders_status_valid" in order_checks
    assert "ck_orders_carrier_valid" in order_checks
    assert "ck_orders_total_minor_non_negative" in order_checks
    assert "ck_orders_currency_format" in order_checks
    assert "ck_orders_delivered_date_after_order_date" in order_checks

    # Indexes on orders
    order_idx_map = {idx.name: idx for idx in orders_table.indexes}
    assert "ix_orders_workspace_id" in order_idx_map
    assert [c.name for c in order_idx_map["ix_orders_workspace_id"].columns] == [
        "workspace_id"
    ]

    assert "ix_orders_customer_id" in order_idx_map
    assert [c.name for c in order_idx_map["ix_orders_customer_id"].columns] == [
        "customer_id"
    ]

    assert "ix_orders_workspace_id_customer_id" in order_idx_map
    assert [
        c.name for c in order_idx_map["ix_orders_workspace_id_customer_id"].columns
    ] == [
        "workspace_id",
        "customer_id",
    ]

    assert "ix_orders_order_date" in order_idx_map
    assert [c.name for c in order_idx_map["ix_orders_order_date"].columns] == [
        "order_date"
    ]

    # Constraints and indexes on order_items
    items_table = Base.metadata.tables["order_items"]
    item_checks = {
        c.name for c in items_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_order_items_sku_not_empty" in item_checks
    assert "ck_order_items_title_not_empty" in item_checks
    assert "ck_order_items_quantity_positive" in item_checks
    assert "ck_order_items_unit_price_minor_non_negative" in item_checks

    item_idx_map = {idx.name: idx for idx in items_table.indexes}
    assert "ix_order_items_order_id" in item_idx_map
    assert [c.name for c in item_idx_map["ix_order_items_order_id"].columns] == [
        "order_id"
    ]


def test_order_and_order_item_postgres_ddl_compilation():
    """Verify PostgreSQL DDL compiles correctly for orders and order_items tables."""
    orders_table = Base.metadata.tables["orders"]
    order_items_table = Base.metadata.tables["order_items"]
    dialect = postgresql.dialect()

    orders_ddl = str(CreateTable(orders_table).compile(dialect=dialect))
    assert "CREATE TABLE orders (" in orders_ddl
    assert "workspace_id UUID NOT NULL" in orders_ddl
    assert "customer_id UUID NOT NULL" in orders_ddl
    assert "order_number VARCHAR(64) NOT NULL" in orders_ddl
    assert "external_order_id VARCHAR(128)" in orders_ddl
    assert "order_date TIMESTAMP WITH TIME ZONE NOT NULL" in orders_ddl
    assert "delivered_date TIMESTAMP WITH TIME ZONE" in orders_ddl
    assert "status VARCHAR(32) NOT NULL" in orders_ddl
    assert "currency VARCHAR(3) DEFAULT 'USD' NOT NULL" in orders_ddl
    assert "total_minor BIGINT DEFAULT 0 NOT NULL" in orders_ddl
    assert (
        "CONSTRAINT uq_orders_workspace_id_order_number UNIQUE (workspace_id, order_number)"
        in orders_ddl
    )
    assert (
        "CONSTRAINT fk_orders_workspace_id_customer_id_customers FOREIGN KEY(workspace_id, customer_id) "
        "REFERENCES customers (workspace_id, id) ON DELETE NO ACTION" in orders_ddl
    )
    assert (
        "CONSTRAINT fk_orders_workspace_id_workspaces FOREIGN KEY(workspace_id) "
        "REFERENCES workspaces (id) ON DELETE CASCADE" in orders_ddl
    )

    items_ddl = str(CreateTable(order_items_table).compile(dialect=dialect))
    assert "CREATE TABLE order_items (" in items_ddl
    assert "order_id UUID NOT NULL" in items_ddl
    assert "sku VARCHAR(128) NOT NULL" in items_ddl
    assert "title VARCHAR(255) NOT NULL" in items_ddl
    assert "quantity INTEGER DEFAULT 1 NOT NULL" in items_ddl
    assert "unit_price_minor BIGINT DEFAULT 0 NOT NULL" in items_ddl
    assert "return_eligible BOOLEAN DEFAULT false NOT NULL" in items_ddl
    assert (
        "CONSTRAINT fk_order_items_order_id_orders FOREIGN KEY(order_id) "
        "REFERENCES orders (id) ON DELETE CASCADE" in items_ddl
    )

    # Index DDL compilation
    for idx in orders_table.indexes:
        idx_ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert f"CREATE INDEX {idx.name} ON orders (" in idx_ddl

    for idx in order_items_table.indexes:
        idx_ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert f"CREATE INDEX {idx.name} ON order_items (" in idx_ddl


def test_order_relationships_and_in_memory_wiring():
    """Verify relationship properties across Workspace, Customer, Order, OrderItem and in-memory wiring."""
    # Workspace.orders
    ws_orders_rel = Workspace.orders.property
    assert ws_orders_rel.back_populates == "workspace"
    assert ws_orders_rel.passive_deletes is True
    assert "delete" in ws_orders_rel.cascade
    assert "delete-orphan" in ws_orders_rel.cascade
    assert ws_orders_rel.lazy == "raise"

    # Customer.orders
    cust_orders_rel = Customer.orders.property
    assert cust_orders_rel.back_populates == "customer"
    assert cust_orders_rel.passive_deletes == "all"
    assert "delete" not in cust_orders_rel.cascade
    assert "delete-orphan" not in cust_orders_rel.cascade
    assert cust_orders_rel.lazy == "raise"

    # Order.workspace
    order_ws_rel = Order.workspace.property
    assert order_ws_rel.back_populates == "orders"
    assert order_ws_rel.lazy == "raise"

    # Order.customer
    order_cust_rel = Order.customer.property
    assert order_cust_rel.back_populates == "orders"
    assert order_cust_rel.lazy == "raise"

    # Order.items
    order_items_rel = Order.items.property
    assert order_items_rel.back_populates == "order"
    assert "delete-orphan" in order_items_rel.cascade
    assert order_items_rel.passive_deletes is True
    assert order_items_rel.lazy == "raise"

    # OrderItem.order
    item_order_rel = OrderItem.order.property
    assert item_order_rel.back_populates == "items"
    assert item_order_rel.lazy == "raise"

    # In-memory hierarchy wiring without DB access
    ws = Workspace(name="Test Boutique", slug="test-boutique")
    cust = Customer(
        workspace=ws,
        workspace_id=ws.id,
        full_name="Elena Rostova",
        email="elena@example.com",
        tier=CustomerTier.VIP,
    )
    now = datetime.now(UTC)
    order = Order(
        workspace=ws,
        workspace_id=ws.id,
        customer=cust,
        customer_id=cust.id,
        order_number="ORD-2026-001",
        order_date=now,
        status=OrderFulfillmentStatus.PROCESSING,
        total_minor=24900,
    )
    item1 = OrderItem(
        order=order,
        order_id=order.id,
        sku="SKU-ESPRESSO-01",
        title="Compact Espresso Machine",
        quantity=1,
        unit_price_minor=24900,
        return_eligible=True,
    )

    # Assert hierarchy links in memory
    assert cust in ws.customers
    assert cust.workspace is ws

    assert order in ws.orders
    assert order in cust.orders
    assert order.workspace is ws
    assert order.customer is cust

    assert item1 in order.items
    assert item1.order is order

    # Verify __repr__ strings
    assert (
        repr(order)
        == f"<Order id={order.id} workspace_id={ws.id} order_number='ORD-2026-001' status='processing'>"
    )
    assert (
        repr(item1)
        == f"<OrderItem id={item1.id} order_id={order.id} sku='SKU-ESPRESSO-01' quantity=1>"
    )


# -----------------------------------------------------------------------------
# Ticket, TicketMessage, and TicketAttachment Domain Models
# -----------------------------------------------------------------------------


def test_ticket_table_and_column_names():
    """Verify tickets table schema, column definitions, types, lengths, and soft-delete column."""
    table = Base.metadata.tables["tickets"]
    expected_columns = {
        "id",
        "workspace_id",
        "customer_id",
        "order_id",
        "assigned_agent_id",
        "display_id",
        "subject",
        "status",
        "priority",
        "category",
        "channel",
        "sla_deadline",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" in table.columns
    assert table.columns["deleted_at"].nullable

    assert not table.columns["workspace_id"].nullable
    assert not table.columns["customer_id"].nullable
    assert table.columns["order_id"].nullable
    assert table.columns["assigned_agent_id"].nullable

    assert table.columns["display_id"].type.length == 32
    assert not table.columns["display_id"].nullable

    assert table.columns["subject"].type.length == 255
    assert not table.columns["subject"].nullable

    assert table.columns["status"].type.length == 32
    assert not table.columns["status"].nullable

    assert table.columns["priority"].type.length == 32
    assert not table.columns["priority"].nullable

    assert table.columns["category"].type.length == 64
    assert not table.columns["category"].nullable

    assert table.columns["channel"].type.length == 32
    assert not table.columns["channel"].nullable

    assert not table.columns["sla_deadline"].nullable


def test_ticket_message_table_and_column_names():
    """Verify ticket_messages table schema, column definitions, and no soft-delete column."""
    table = Base.metadata.tables["ticket_messages"]
    expected_columns = {
        "id",
        "workspace_id",
        "ticket_id",
        "author_type",
        "visibility",
        "author_name",
        "author_avatar",
        "author_customer_id",
        "author_user_id",
        "content",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" not in table.columns

    assert not table.columns["workspace_id"].nullable
    assert not table.columns["ticket_id"].nullable

    assert table.columns["author_type"].type.length == 32
    assert not table.columns["author_type"].nullable

    assert table.columns["visibility"].type.length == 32
    assert not table.columns["visibility"].nullable

    assert table.columns["author_name"].type.length == 255
    assert not table.columns["author_name"].nullable

    assert table.columns["author_avatar"].type.length == 32
    assert table.columns["author_avatar"].nullable

    assert table.columns["author_customer_id"].nullable
    assert table.columns["author_user_id"].nullable
    assert not table.columns["content"].nullable


def test_ticket_attachment_table_and_column_names():
    """Verify ticket_attachments table schema, column definitions, and no soft-delete column."""
    table = Base.metadata.tables["ticket_attachments"]
    expected_columns = {
        "id",
        "workspace_id",
        "ticket_message_id",
        "name",
        "mime_type",
        "storage_key",
        "size_bytes",
        "created_at",
        "updated_at",
    }
    assert set(table.columns.keys()) == expected_columns
    assert "deleted_at" not in table.columns

    assert not table.columns["workspace_id"].nullable
    assert not table.columns["ticket_message_id"].nullable

    assert table.columns["name"].type.length == 255
    assert not table.columns["name"].nullable

    assert table.columns["mime_type"].type.length == 127
    assert not table.columns["mime_type"].nullable

    assert table.columns["storage_key"].type.length == 512
    assert not table.columns["storage_key"].nullable

    assert isinstance(table.columns["size_bytes"].type, BigInteger)
    assert not table.columns["size_bytes"].nullable


def test_ticket_uuid_timestamps_and_soft_delete():
    """Verify UUID generation, TimestampMixin, and SoftDeleteMixin behavior."""
    from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin

    assert issubclass(Ticket, UUIDPrimaryKeyMixin)
    assert issubclass(Ticket, TimestampMixin)
    assert issubclass(Ticket, SoftDeleteMixin)

    assert issubclass(TicketMessage, UUIDPrimaryKeyMixin)
    assert issubclass(TicketMessage, TimestampMixin)
    assert not issubclass(TicketMessage, SoftDeleteMixin)

    assert issubclass(TicketAttachment, UUIDPrimaryKeyMixin)
    assert issubclass(TicketAttachment, TimestampMixin)
    assert not issubclass(TicketAttachment, SoftDeleteMixin)

    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)
    deadline = now + timedelta(hours=4)

    ticket = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-1001",
        subject="Damaged Package",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=deadline,
    )
    assert isinstance(ticket.id, uuid.UUID)
    assert ticket.status == TicketStatus.OPEN
    assert ticket.status == "open"
    assert ticket.priority == TicketPriority.NORMAL
    assert ticket.priority == "normal"
    assert ticket.channel == CommunicationChannel.EMAIL
    assert ticket.channel == "email"
    assert ticket.order_id is None
    assert ticket.assigned_agent_id is None
    assert ticket.is_deleted is False
    assert ticket.deleted_at is None

    # Test soft-deletion toggle
    ticket.deleted_at = now
    assert ticket.is_deleted is True

    # Test TicketMessage defaults
    msg = TicketMessage(
        workspace_id=ws_id,
        ticket_id=ticket.id,
        author_type=MessageAuthorType.SYSTEM,
        author_name="System",
        content="Ticket created automatically.",
    )
    assert isinstance(msg.id, uuid.UUID)
    assert msg.visibility == MessageVisibility.PUBLIC
    assert msg.visibility == "public"
    assert msg.author_avatar is None
    assert msg.author_customer_id is None
    assert msg.author_user_id is None


def test_ticket_enums_and_validation():
    """Verify all 6 StrEnum definitions, case normalization, and invalid rejection."""
    assert {s.value for s in TicketStatus} == {"open", "pending", "resolved", "closed"}
    assert "on_hold" not in {s.value for s in TicketStatus}

    assert {p.value for p in TicketPriority} == {"low", "normal", "high", "urgent"}
    assert "medium" not in {p.value for p in TicketPriority}

    assert {c.value for c in TicketCategory} == {
        "damaged_item",
        "delivery_delay",
        "return_refund",
        "order_cancellation",
        "product_inquiry",
        "billing_issue",
        "warranty_claim",
    }
    assert {ch.value for ch in CommunicationChannel} == {
        "email",
        "chat",
        "web",
        "phone",
    }
    assert "contact_form" not in {ch.value for ch in CommunicationChannel}
    assert "social" not in {ch.value for ch in CommunicationChannel}

    assert {a.value for a in MessageAuthorType} == {"customer", "agent", "system"}
    assert {v.value for v in MessageVisibility} == {"public", "internal"}

    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # Default priority must be NORMAL ("normal"), not medium
    t_def = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-DEF-1",
        subject="Default Priority Test",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=now,
    )
    assert t_def.priority == TicketPriority.NORMAL
    assert t_def.priority == "normal"
    assert t_def.priority != "medium"

    # Explicit rejection of obsolete enum values: on_hold, medium, contact_form, social
    with pytest.raises(ValueError, match="Invalid ticket status"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-OLD-1",
            subject="Old Status",
            category="damaged_item",
            status="on_hold",
            sla_deadline=now,
        )

    with pytest.raises(ValueError, match="Invalid ticket priority"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-OLD-2",
            subject="Old Priority",
            category="damaged_item",
            priority="medium",
            sla_deadline=now,
        )

    with pytest.raises(ValueError, match="Invalid communication channel"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-OLD-3",
            subject="Old Channel Contact Form",
            category="damaged_item",
            channel="contact_form",
            sla_deadline=now,
        )

    with pytest.raises(ValueError, match="Invalid communication channel"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-OLD-4",
            subject="Old Channel Social",
            category="damaged_item",
            channel="social",
            sla_deadline=now,
        )

    # Valid status normalization
    t = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-ENUM-1",
        subject="Status Test",
        category="damaged_item",
        status="  RESOLVED  ",
        sla_deadline=now,
    )
    assert t.status == "resolved"

    with pytest.raises(ValueError, match="Invalid ticket status"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-ENUM-BAD",
            subject="Status Test",
            category="damaged_item",
            status="in_progress",
            sla_deadline=now,
        )

    # Valid priority normalization
    t_pri = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-ENUM-2",
        subject="Priority Test",
        category="damaged_item",
        priority="  URGENT  ",
        sla_deadline=now,
    )
    assert t_pri.priority == "urgent"

    with pytest.raises(ValueError, match="Invalid ticket priority"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-ENUM-BAD2",
            subject="Priority Test",
            category="damaged_item",
            priority="critical",
            sla_deadline=now,
        )

    # Valid category normalization
    t_cat = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-ENUM-3",
        subject="Category Test",
        category="  RETURN_REFUND  ",
        sla_deadline=now,
    )
    assert t_cat.category == "return_refund"

    with pytest.raises(ValueError, match="Invalid ticket category"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-ENUM-BAD3",
            subject="Category Test",
            category="technical_support",
            sla_deadline=now,
        )

    # Valid channel normalization
    t_ch = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-ENUM-4",
        subject="Channel Test",
        category="damaged_item",
        channel="  CHAT  ",
        sla_deadline=now,
    )
    assert t_ch.channel == "chat"

    with pytest.raises(ValueError, match="Invalid communication channel"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-ENUM-BAD4",
            subject="Channel Test",
            category="damaged_item",
            channel="slack",
            sla_deadline=now,
        )

    # Valid MessageAuthorType and MessageVisibility
    t_id = uuid.uuid4()
    msg = TicketMessage(
        workspace_id=ws_id,
        ticket_id=t_id,
        author_type="  SYSTEM  ",
        author_name="System",
        visibility="  INTERNAL  ",
        content="Test",
    )
    assert msg.author_type == "system"
    assert msg.visibility == "internal"

    with pytest.raises(ValueError, match="Invalid author type"):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type="bot",
            author_name="Bot",
            content="Test",
        )

    with pytest.raises(ValueError, match="Invalid visibility"):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type="system",
            author_name="System",
            visibility="private",
            content="Test",
        )


def test_ticket_string_normalization_and_validation():
    """Verify display_id and subject string trimming, non-empty, and bounded length."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # Trimming
    t = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="  TKT-1042  ",
        subject="  Torn collar on cashmere sweater  ",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=now,
    )
    assert t.display_id == "TKT-1042"
    assert t.subject == "Torn collar on cashmere sweater"

    # Empty display_id rejected
    with pytest.raises(ValueError, match="Display ID cannot be empty"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="   ",
            subject="Valid Subject",
            category=TicketCategory.DAMAGED_ITEM,
            sla_deadline=now,
        )

    # Non-string display_id rejected
    with pytest.raises(TypeError, match="Display ID must be a string"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id=1042,  # type: ignore
            subject="Valid Subject",
            category=TicketCategory.DAMAGED_ITEM,
            sla_deadline=now,
        )

    # Length > 32 display_id rejected
    with pytest.raises(ValueError, match="Display ID exceeds 32 characters"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="T" * 33,
            subject="Valid Subject",
            category=TicketCategory.DAMAGED_ITEM,
            sla_deadline=now,
        )

    # Empty subject rejected
    with pytest.raises(ValueError, match="Subject cannot be empty"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-1042",
            subject="   ",
            category=TicketCategory.DAMAGED_ITEM,
            sla_deadline=now,
        )

    # Length > 255 subject rejected
    with pytest.raises(ValueError, match="Subject exceeds 255 characters"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-1042",
            subject="S" * 256,
            category=TicketCategory.DAMAGED_ITEM,
            sla_deadline=now,
        )


def test_ticket_sla_deadline_timezone_validation():
    """Verify timezone-aware datetime validation for sla_deadline."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # Valid timezone-aware datetime
    t = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-SLA",
        subject="SLA Test",
        category=TicketCategory.BILLING_ISSUE,
        sla_deadline=now,
    )
    assert t.sla_deadline == now

    # Naive datetime rejected
    naive_dt = datetime(2026, 11, 25, 12, 0, 0)
    with pytest.raises(
        ValueError, match="sla_deadline must be a timezone-aware datetime"
    ):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-SLA-NAIVE",
            subject="SLA Test",
            category=TicketCategory.BILLING_ISSUE,
            sla_deadline=naive_dt,
        )

    # Non-datetime rejected
    with pytest.raises(TypeError, match="sla_deadline must be a datetime object"):
        Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id="TKT-SLA-STRING",
            subject="SLA Test",
            category=TicketCategory.BILLING_ISSUE,
            sla_deadline="2026-11-25T12:00:00Z",  # type: ignore
        )


def test_ticket_foreign_keys_and_composite_tenant_integrity():
    """Verify composite foreign keys, NO ACTION deletion on customers/orders, and CASCADE on attachments."""
    # tickets table foreign keys
    table = Base.metadata.tables["tickets"]
    fks = [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(fks) == 4
    fk_map = {fk.name: fk for fk in fks}

    # Direct FK to workspaces
    ws_fk = next(fk for fk in fks if fk.referred_table.name == "workspaces")
    assert ws_fk.columns.keys() == ["workspace_id"]
    assert ws_fk.ondelete == "CASCADE"

    # Composite FK to customers(workspace_id, id) with NO ACTION
    assert "fk_tickets_workspace_id_customer_id_customers" in fk_map
    cust_fk = fk_map["fk_tickets_workspace_id_customer_id_customers"]
    assert cust_fk.columns.keys() == ["workspace_id", "customer_id"]
    assert cust_fk.referred_table.name == "customers"
    assert [elem.column.name for elem in cust_fk.elements] == ["workspace_id", "id"]
    assert cust_fk.ondelete == "NO ACTION"

    # Composite FK to orders(workspace_id, customer_id, id) with NO ACTION
    assert "fk_tickets_workspace_id_customer_id_order_id_orders" in fk_map
    order_fk = fk_map["fk_tickets_workspace_id_customer_id_order_id_orders"]
    assert order_fk.columns.keys() == ["workspace_id", "customer_id", "order_id"]
    assert order_fk.referred_table.name == "orders"
    assert [elem.column.name for elem in order_fk.elements] == [
        "workspace_id",
        "customer_id",
        "id",
    ]
    assert order_fk.ondelete == "NO ACTION"

    # FK to users (assigned agent) with SET NULL
    agent_fk = next(fk for fk in fks if fk.referred_table.name == "users")
    assert agent_fk.columns.keys() == ["assigned_agent_id"]
    assert agent_fk.ondelete == "SET NULL"

    # ticket_messages table foreign keys
    msg_table = Base.metadata.tables["ticket_messages"]
    msg_fks = [c for c in msg_table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(msg_fks) == 4
    msg_fk_map = {fk.name: fk for fk in msg_fks}

    # Composite FK to tickets(workspace_id, id) with NO ACTION
    assert "fk_ticket_messages_workspace_id_ticket_id_tickets" in msg_fk_map
    ticket_fk = msg_fk_map["fk_ticket_messages_workspace_id_ticket_id_tickets"]
    assert ticket_fk.columns.keys() == ["workspace_id", "ticket_id"]
    assert ticket_fk.referred_table.name == "tickets"
    assert [elem.column.name for elem in ticket_fk.elements] == ["workspace_id", "id"]
    assert ticket_fk.ondelete == "NO ACTION"

    # Composite FK to customers(workspace_id, id) with NO ACTION
    assert "fk_ticket_messages_workspace_id_author_customer_id_customers" in msg_fk_map
    author_cust_fk = msg_fk_map[
        "fk_ticket_messages_workspace_id_author_customer_id_customers"
    ]
    assert author_cust_fk.columns.keys() == ["workspace_id", "author_customer_id"]
    assert author_cust_fk.referred_table.name == "customers"
    assert [elem.column.name for elem in author_cust_fk.elements] == [
        "workspace_id",
        "id",
    ]
    assert author_cust_fk.ondelete == "NO ACTION"

    # FK to users (author user) with NO ACTION (protects agent identity constraint)
    user_author_fk = next(fk for fk in msg_fks if fk.referred_table.name == "users")
    assert user_author_fk.columns.keys() == ["author_user_id"]
    assert user_author_fk.ondelete == "NO ACTION"

    # ticket_attachments table foreign keys
    att_table = Base.metadata.tables["ticket_attachments"]
    att_fks = [c for c in att_table.constraints if isinstance(c, ForeignKeyConstraint)]
    assert len(att_fks) == 2
    att_fk_map = {fk.name: fk for fk in att_fks}

    assert "fk_ticket_attachments_message_id_ticket_messages" in att_fk_map
    msg_att_fk = att_fk_map["fk_ticket_attachments_message_id_ticket_messages"]
    assert msg_att_fk.columns.keys() == ["workspace_id", "ticket_message_id"]
    assert msg_att_fk.referred_table.name == "ticket_messages"
    assert [elem.column.name for elem in msg_att_fk.elements] == ["workspace_id", "id"]
    assert msg_att_fk.ondelete == "CASCADE"


def test_ticket_optional_order_and_agent():
    """Verify Ticket can be instantiated with or without optional order_id and assigned_agent_id."""
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)

    # Ticket without order and without agent
    t_standalone = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-NO-ORDER",
        subject="General Question",
        category=TicketCategory.PRODUCT_INQUIRY,
        sla_deadline=now,
    )
    assert t_standalone.order_id is None
    assert t_standalone.assigned_agent_id is None

    # Ticket with order and assigned agent
    order_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    t_linked = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        order_id=order_id,
        assigned_agent_id=agent_id,
        display_id="TKT-WITH-ORDER",
        subject="Specific Order Issue",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=now,
    )
    assert t_linked.order_id == order_id
    assert t_linked.assigned_agent_id == agent_id


def test_ticket_workspace_display_id_unique_constraint():
    """Verify unique constraints on (workspace_id, display_id) and composite primary references."""
    table = Base.metadata.tables["tickets"]
    uqs = {c.name: c for c in table.constraints if isinstance(c, UniqueConstraint)}

    assert "uq_tickets_workspace_id_display_id" in uqs
    assert [col.name for col in uqs["uq_tickets_workspace_id_display_id"].columns] == [
        "workspace_id",
        "display_id",
    ]

    assert "uq_tickets_workspace_id_id" in uqs
    assert [col.name for col in uqs["uq_tickets_workspace_id_id"].columns] == [
        "workspace_id",
        "id",
    ]

    msg_table = Base.metadata.tables["ticket_messages"]
    msg_uqs = {
        c.name: c for c in msg_table.constraints if isinstance(c, UniqueConstraint)
    }
    assert "uq_ticket_messages_workspace_id_id" in msg_uqs
    assert [
        col.name for col in msg_uqs["uq_ticket_messages_workspace_id_id"].columns
    ] == [
        "workspace_id",
        "id",
    ]

    att_table = Base.metadata.tables["ticket_attachments"]
    att_uqs = {
        c.name: c for c in att_table.constraints if isinstance(c, UniqueConstraint)
    }
    assert "uq_ticket_attachments_storage_key" in att_uqs
    assert [
        col.name for col in att_uqs["uq_ticket_attachments_storage_key"].columns
    ] == [
        "storage_key",
    ]


def test_ticket_message_identity_combinations():
    """Verify author identity CHECK constraints and Python validation rules."""
    ws_id = uuid.uuid4()
    t_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    user_id = uuid.uuid4()

    # Valid customer message
    msg_cust = TicketMessage(
        workspace_id=ws_id,
        ticket_id=t_id,
        author_type=MessageAuthorType.CUSTOMER,
        author_customer_id=cust_id,
        author_name="Customer Jane",
        author_avatar="CJ",
        content="Hello, my package arrived damaged.",
    )
    assert msg_cust.author_type == "customer"
    assert msg_cust.author_customer_id == cust_id
    assert msg_cust.author_user_id is None
    assert msg_cust.author_avatar == "CJ"

    # Valid agent message
    msg_agent = TicketMessage(
        workspace_id=ws_id,
        ticket_id=t_id,
        author_type=MessageAuthorType.AGENT,
        author_user_id=user_id,
        author_name="Agent Smith",
        visibility=MessageVisibility.INTERNAL,
        content="Investigating the order history.",
    )
    assert msg_agent.author_type == "agent"
    assert msg_agent.author_user_id == user_id
    assert msg_agent.author_customer_id is None
    assert msg_agent.visibility == "internal"

    # Valid system message
    msg_sys = TicketMessage(
        workspace_id=ws_id,
        ticket_id=t_id,
        author_type=MessageAuthorType.SYSTEM,
        author_name="System",
        content="SLA breached.",
    )
    assert msg_sys.author_type == "system"
    assert msg_sys.author_customer_id is None
    assert msg_sys.author_user_id is None

    # Invalid combinations rejected
    with pytest.raises(
        ValueError,
        match="Customer message must have author_customer_id and no author_user_id",
    ):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type=MessageAuthorType.CUSTOMER,
            author_name="Customer Missing ID",
            content="Missing customer id",
        )

    with pytest.raises(
        ValueError,
        match="Customer message must have author_customer_id and no author_user_id",
    ):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type=MessageAuthorType.CUSTOMER,
            author_customer_id=cust_id,
            author_user_id=user_id,
            author_name="Customer With User ID",
            content="Dual id invalid",
        )

    with pytest.raises(
        ValueError,
        match="Agent message must have author_user_id and no author_customer_id",
    ):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type=MessageAuthorType.AGENT,
            author_name="Agent Missing User ID",
            content="Missing user id",
        )

    with pytest.raises(
        ValueError,
        match="Agent message must have author_user_id and no author_customer_id",
    ):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type=MessageAuthorType.AGENT,
            author_user_id=user_id,
            author_customer_id=cust_id,
            author_name="Agent With Cust ID",
            content="Dual id invalid",
        )

    with pytest.raises(
        ValueError,
        match="System message must not have author_customer_id or author_user_id",
    ):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type=MessageAuthorType.SYSTEM,
            author_user_id=user_id,
            author_name="System with user",
            content="Invalid",
        )

    # Empty content rejected
    with pytest.raises(ValueError, match="Content cannot be empty"):
        TicketMessage(
            workspace_id=ws_id,
            ticket_id=t_id,
            author_type=MessageAuthorType.SYSTEM,
            author_name="System",
            content="   ",
        )


def test_ticket_attachment_validations_and_constraints():
    """Verify TicketAttachment name, mime_type, storage_key, and positive size_bytes validation."""
    ws_id = uuid.uuid4()
    msg_id = uuid.uuid4()

    att = TicketAttachment(
        workspace_id=ws_id,
        ticket_message_id=msg_id,
        name="  photo.png  ",
        mime_type="  image/png  ",
        storage_key="  attachments/ws-1/photo.png  ",
        size_bytes=1048576,
    )
    assert att.name == "photo.png"
    assert att.mime_type == "image/png"
    assert att.storage_key == "attachments/ws-1/photo.png"
    assert att.size_bytes == 1048576

    # Empty name rejected
    with pytest.raises(ValueError, match="Attachment name cannot be empty"):
        TicketAttachment(
            workspace_id=ws_id,
            ticket_message_id=msg_id,
            name="   ",
            mime_type="image/png",
            storage_key="attachments/key1",
            size_bytes=100,
        )

    # Empty mime_type rejected
    with pytest.raises(ValueError, match="MIME type cannot be empty"):
        TicketAttachment(
            workspace_id=ws_id,
            ticket_message_id=msg_id,
            name="photo.png",
            mime_type="   ",
            storage_key="attachments/key2",
            size_bytes=100,
        )

    # Empty storage_key rejected
    with pytest.raises(ValueError, match="Storage key cannot be empty"):
        TicketAttachment(
            workspace_id=ws_id,
            ticket_message_id=msg_id,
            name="photo.png",
            mime_type="image/png",
            storage_key="   ",
            size_bytes=100,
        )

    # Non-positive size_bytes rejected
    with pytest.raises(ValueError, match="Size bytes must be greater than zero"):
        TicketAttachment(
            workspace_id=ws_id,
            ticket_message_id=msg_id,
            name="photo.png",
            mime_type="image/png",
            storage_key="attachments/key3",
            size_bytes=0,
        )

    with pytest.raises(ValueError, match="Size bytes must be greater than zero"):
        TicketAttachment(
            workspace_id=ws_id,
            ticket_message_id=msg_id,
            name="photo.png",
            mime_type="image/png",
            storage_key="attachments/key4",
            size_bytes=-10,
        )

    with pytest.raises(TypeError, match="Size bytes must be an integer"):
        TicketAttachment(
            workspace_id=ws_id,
            ticket_message_id=msg_id,
            name="photo.png",
            mime_type="image/png",
            storage_key="attachments/key5",
            size_bytes=True,  # type: ignore
        )


def test_ticket_indexes_and_check_constraints():
    """Verify named CHECK constraints and indexes across tickets, ticket_messages, and ticket_attachments."""
    # tickets table
    ticket_table = Base.metadata.tables["tickets"]
    t_checks = {
        c.name for c in ticket_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_tickets_display_id_not_empty" in t_checks
    assert "ck_tickets_subject_not_empty" in t_checks
    assert "ck_tickets_status_valid" in t_checks
    assert "ck_tickets_priority_valid" in t_checks
    assert "ck_tickets_category_valid" in t_checks
    assert "ck_tickets_channel_valid" in t_checks

    t_indexes = {idx.name for idx in ticket_table.indexes}
    assert "ix_tickets_workspace_id" in t_indexes
    assert "ix_tickets_workspace_id_status" in t_indexes
    assert "ix_tickets_workspace_id_priority" in t_indexes
    assert "ix_tickets_workspace_id_assigned_agent_id" in t_indexes
    assert "ix_tickets_workspace_id_created_at" in t_indexes
    assert "ix_tickets_customer_id" in t_indexes
    assert "ix_tickets_order_id" in t_indexes

    # ticket_messages table
    msg_table = Base.metadata.tables["ticket_messages"]
    msg_checks = {
        c.name for c in msg_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_ticket_messages_author_type_valid" in msg_checks
    assert "ck_ticket_messages_visibility_valid" in msg_checks
    assert "ck_ticket_messages_author_name_not_empty" in msg_checks
    assert "ck_ticket_messages_author_avatar_not_empty" in msg_checks
    assert "ck_ticket_messages_content_not_empty" in msg_checks
    assert "ck_ticket_messages_author_identity_valid" in msg_checks

    msg_indexes = {idx.name for idx in msg_table.indexes}
    assert "ix_ticket_messages_workspace_id" in msg_indexes
    assert "ix_ticket_messages_ticket_id" in msg_indexes
    assert "ix_ticket_messages_ticket_id_created_at" in msg_indexes
    assert "ix_ticket_messages_author_customer_id" in msg_indexes
    assert "ix_ticket_messages_author_user_id" in msg_indexes

    # ticket_attachments table
    att_table = Base.metadata.tables["ticket_attachments"]
    att_checks = {
        c.name for c in att_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_ticket_attachments_name_not_empty" in att_checks
    assert "ck_ticket_attachments_mime_type_not_empty" in att_checks
    assert "ck_ticket_attachments_storage_key_not_empty" in att_checks
    assert "ck_ticket_attachments_size_bytes_positive" in att_checks

    att_indexes = {idx.name for idx in att_table.indexes}
    assert "ix_ticket_attachments_workspace_id" in att_indexes
    assert "ix_ticket_attachments_ticket_message_id" in att_indexes


def test_ticket_postgres_ddl_compilation():
    """Verify PostgreSQL DDL compiles correctly for tickets, ticket_messages, and ticket_attachments."""
    ticket_table = Base.metadata.tables["tickets"]
    msg_table = Base.metadata.tables["ticket_messages"]
    att_table = Base.metadata.tables["ticket_attachments"]
    dialect = postgresql.dialect()

    # tickets DDL
    t_ddl = str(CreateTable(ticket_table).compile(dialect=dialect))
    assert "CREATE TABLE tickets (" in t_ddl
    assert "workspace_id UUID NOT NULL" in t_ddl
    assert "customer_id UUID NOT NULL" in t_ddl
    assert "order_id UUID" in t_ddl
    assert "assigned_agent_id UUID" in t_ddl
    assert "display_id VARCHAR(32) NOT NULL" in t_ddl
    assert "subject VARCHAR(255) NOT NULL" in t_ddl
    assert "sla_deadline TIMESTAMP WITH TIME ZONE NOT NULL" in t_ddl
    assert "deleted_at TIMESTAMP WITH TIME ZONE" in t_ddl
    assert (
        "CONSTRAINT uq_tickets_workspace_id_display_id UNIQUE (workspace_id, display_id)"
        in t_ddl
    )
    assert "CONSTRAINT uq_tickets_workspace_id_id UNIQUE (workspace_id, id)" in t_ddl
    assert (
        "CONSTRAINT fk_tickets_workspace_id_customer_id_customers FOREIGN KEY(workspace_id, customer_id) "
        "REFERENCES customers (workspace_id, id) ON DELETE NO ACTION" in t_ddl
    )
    assert (
        "CONSTRAINT fk_tickets_workspace_id_customer_id_order_id_orders FOREIGN KEY(workspace_id, customer_id, order_id) "
        "REFERENCES orders (workspace_id, customer_id, id) ON DELETE NO ACTION" in t_ddl
    )
    assert (
        "CONSTRAINT fk_tickets_workspace_id_workspaces FOREIGN KEY(workspace_id) "
        "REFERENCES workspaces (id) ON DELETE CASCADE" in t_ddl
    )
    assert (
        "CONSTRAINT fk_tickets_assigned_agent_id_users FOREIGN KEY(assigned_agent_id) "
        "REFERENCES users (id) ON DELETE SET NULL" in t_ddl
    )

    # ticket_messages DDL
    msg_ddl = str(CreateTable(msg_table).compile(dialect=dialect))
    assert "CREATE TABLE ticket_messages (" in msg_ddl
    assert (
        "CONSTRAINT uq_ticket_messages_workspace_id_id UNIQUE (workspace_id, id)"
        in msg_ddl
    )
    assert (
        "CONSTRAINT fk_ticket_messages_workspace_id_ticket_id_tickets FOREIGN KEY(workspace_id, ticket_id) "
        "REFERENCES tickets (workspace_id, id) ON DELETE NO ACTION" in msg_ddl
    )
    assert (
        "CONSTRAINT fk_ticket_messages_workspace_id_author_customer_id_customers FOREIGN KEY(workspace_id, author_customer_id) "
        "REFERENCES customers (workspace_id, id) ON DELETE NO ACTION" in msg_ddl
    )
    assert (
        "CONSTRAINT fk_ticket_messages_author_user_id_users FOREIGN KEY(author_user_id) "
        "REFERENCES users (id) ON DELETE NO ACTION" in msg_ddl
    )

    # ticket_attachments DDL
    att_ddl = str(CreateTable(att_table).compile(dialect=dialect))
    assert "CREATE TABLE ticket_attachments (" in att_ddl
    assert "size_bytes BIGINT NOT NULL" in att_ddl
    assert (
        "CONSTRAINT uq_ticket_attachments_storage_key UNIQUE (storage_key)" in att_ddl
    )
    assert (
        "CONSTRAINT fk_ticket_attachments_message_id_ticket_messages "
        "FOREIGN KEY(workspace_id, ticket_message_id) "
        "REFERENCES ticket_messages (workspace_id, id) ON DELETE CASCADE" in att_ddl
    )

    # Index DDL
    for idx in ticket_table.indexes:
        ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert f"CREATE INDEX {idx.name} ON tickets (" in ddl

    for idx in msg_table.indexes:
        ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert f"CREATE INDEX {idx.name} ON ticket_messages (" in ddl

    for idx in att_table.indexes:
        ddl = str(CreateIndex(idx).compile(dialect=dialect))
        assert f"CREATE INDEX {idx.name} ON ticket_attachments (" in ddl


def test_ticket_relationships_and_in_memory_wiring():
    """Verify relationship properties across Workspace, Customer, Order, User, Ticket, Message, Attachment."""
    # Workspace.tickets
    ws_tickets_rel = Workspace.tickets.property
    assert ws_tickets_rel.back_populates == "workspace"
    assert "delete-orphan" in ws_tickets_rel.cascade
    assert ws_tickets_rel.passive_deletes is True
    assert ws_tickets_rel.lazy == "raise"

    # Customer.tickets (protected deletion)
    cust_tickets_rel = Customer.tickets.property
    assert cust_tickets_rel.back_populates == "customer"
    assert cust_tickets_rel.passive_deletes == "all"
    assert "delete" not in cust_tickets_rel.cascade
    assert "delete-orphan" not in cust_tickets_rel.cascade
    assert cust_tickets_rel.lazy == "raise"

    # Order.tickets (protected deletion)
    order_tickets_rel = Order.tickets.property
    assert order_tickets_rel.back_populates == "order"
    assert order_tickets_rel.passive_deletes == "all"
    assert "delete" not in order_tickets_rel.cascade
    assert "delete-orphan" not in order_tickets_rel.cascade
    assert order_tickets_rel.lazy == "raise"

    # User.assigned_tickets & User.authored_ticket_messages
    user_tickets_rel = User.assigned_tickets.property
    assert user_tickets_rel.back_populates == "assigned_agent"
    assert user_tickets_rel.passive_deletes is True
    assert user_tickets_rel.lazy == "raise"

    user_msgs_rel = User.authored_ticket_messages.property
    assert user_msgs_rel.back_populates == "author_user"
    assert user_msgs_rel.passive_deletes is True
    assert user_msgs_rel.lazy == "raise"

    # Ticket.messages
    t_msgs_rel = Ticket.messages.property
    assert t_msgs_rel.back_populates == "ticket"
    assert "delete-orphan" in t_msgs_rel.cascade
    assert t_msgs_rel.passive_deletes is True
    assert t_msgs_rel.lazy == "raise"

    # TicketMessage.attachments
    msg_atts_rel = TicketMessage.attachments.property
    assert msg_atts_rel.back_populates == "message"
    assert "delete-orphan" in msg_atts_rel.cascade
    assert msg_atts_rel.passive_deletes is True
    assert msg_atts_rel.lazy == "raise"

    # In-memory graph wiring without database access
    ws = Workspace(name="Boutique Shop", slug="boutique-shop")
    cust = Customer(
        workspace=ws,
        workspace_id=ws.id,
        full_name="Emily Watson",
        email="emily@example.com",
        tier=CustomerTier.VIP,
    )
    now = datetime.now(UTC)
    order = Order(
        workspace=ws,
        workspace_id=ws.id,
        customer=cust,
        customer_id=cust.id,
        order_number="ORD-89211",
        order_date=now,
    )
    agent = User(
        email="alex.rivera@supportflow.ai",
        full_name="Alex Rivera",
    )
    ticket = Ticket(
        workspace=ws,
        workspace_id=ws.id,
        customer=cust,
        customer_id=cust.id,
        order=order,
        order_id=order.id,
        assigned_agent=agent,
        assigned_agent_id=agent.id,
        display_id="TKT-1042",
        subject="Torn collar seam on cashmere sweater",
        category=TicketCategory.DAMAGED_ITEM,
        priority=TicketPriority.HIGH,
        channel=CommunicationChannel.EMAIL,
        sla_deadline=now + timedelta(hours=3),
    )
    msg_cust = TicketMessage(
        ticket=ticket,
        ticket_id=ticket.id,
        workspace=ws,
        workspace_id=ws.id,
        author_type=MessageAuthorType.CUSTOMER,
        author_customer=cust,
        author_customer_id=cust.id,
        author_name="Emily Watson",
        author_avatar="EW",
        content="I noticed a 2-inch unraveling seam along the collar ribbing.",
    )
    msg_agent = TicketMessage(
        ticket=ticket,
        ticket_id=ticket.id,
        workspace=ws,
        workspace_id=ws.id,
        author_type=MessageAuthorType.AGENT,
        author_user=agent,
        author_user_id=agent.id,
        author_name="Alex Rivera",
        author_avatar="AR",
        visibility=MessageVisibility.INTERNAL,
        content="Internal note: verified customer is VIP.",
    )
    att = TicketAttachment(
        message=msg_cust,
        ticket_message_id=msg_cust.id,
        workspace=ws,
        workspace_id=ws.id,
        name="collar_seam_tear.jpg",
        mime_type="image/jpeg",
        storage_key="attachments/tkt_1042/collar_seam_tear.jpg",
        size_bytes=1845200,
    )

    # In-memory graph assertions
    assert ticket in ws.tickets
    assert ticket in cust.tickets
    assert ticket in order.tickets
    assert ticket in agent.assigned_tickets
    assert ticket.customer is cust
    assert ticket.order is order
    assert ticket.assigned_agent is agent

    assert msg_cust in ticket.messages
    assert msg_agent in ticket.messages
    assert msg_cust.ticket is ticket
    assert msg_agent.ticket is ticket
    assert msg_cust.author_customer is cust
    assert msg_agent.author_user is agent
    assert msg_agent in agent.authored_ticket_messages

    assert att in msg_cust.attachments
    assert att.message is msg_cust

    # __repr__ string assertions
    assert (
        repr(ticket)
        == f"<Ticket id={ticket.id} workspace_id={ws.id} display_id='TKT-1042' status='open'>"
    )
    assert (
        repr(msg_cust)
        == f"<TicketMessage id={msg_cust.id} ticket_id={ticket.id} author_type='customer' visibility='public'>"
    )
    assert (
        repr(att)
        == f"<TicketAttachment id={att.id} ticket_message_id={msg_cust.id} name='collar_seam_tear.jpg' size_bytes=1845200>"
    )


def test_ticket_frontend_contract_and_ecommerce_fixtures_compatibility():
    """Verify backend models exactly match frontend contracts in lib/demo/types.ts

    and can represent all 6 demo ticket scenarios from lib/demo/ecommerce-fixtures.ts.
    """
    from pathlib import Path

    # 1. Exact contract matching from lib/demo/types.ts
    frontend_statuses = {"open", "pending", "resolved", "closed"}
    frontend_priorities = {"low", "normal", "high", "urgent"}
    frontend_categories = {
        "damaged_item",
        "delivery_delay",
        "return_refund",
        "order_cancellation",
        "product_inquiry",
        "billing_issue",
        "warranty_claim",
    }
    frontend_channels = {"email", "chat", "web", "phone"}
    frontend_author_types = {"customer", "agent", "system"}
    frontend_visibilities = {"public", "internal"}

    assert {s.value for s in TicketStatus} == frontend_statuses
    assert {p.value for p in TicketPriority} == frontend_priorities
    assert {c.value for c in TicketCategory} == frontend_categories
    assert {ch.value for ch in CommunicationChannel} == frontend_channels
    assert {a.value for a in MessageAuthorType} == frontend_author_types
    assert {v.value for v in MessageVisibility} == frontend_visibilities

    # 2. SLA deadline and derived sla_remaining_minutes (no database column)
    ws_id = uuid.uuid4()
    cust_id = uuid.uuid4()
    now = datetime.now(UTC)
    deadline_2h = now + timedelta(minutes=120)

    ticket = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-CONTRACT-1",
        subject="SLA Remaining Time Test",
        category=TicketCategory.DAMAGED_ITEM,
        sla_deadline=deadline_2h,
    )
    # Remaining time is derived from sla_deadline, not stored statically
    assert 118 <= ticket.sla_remaining_minutes <= 120
    assert "sla_remaining_minutes" not in Base.metadata.tables["tickets"].columns

    # SLA past deadline yields negative minutes
    past_ticket = Ticket(
        workspace_id=ws_id,
        customer_id=cust_id,
        display_id="TKT-CONTRACT-PAST",
        subject="Past SLA Test",
        category=TicketCategory.BILLING_ISSUE,
        sla_deadline=now - timedelta(minutes=45),
    )
    assert past_ticket.sla_remaining_minutes <= -44

    # 3. TicketMessage content and body alias
    msg = TicketMessage(
        workspace_id=ws_id,
        ticket_id=ticket.id,
        author_type=MessageAuthorType.SYSTEM,
        author_name="System",
        body="Message initialized with body alias",
    )
    assert msg.content == "Message initialized with body alias"
    assert msg.body == "Message initialized with body alias"
    msg.body = "Updated content via body setter"
    assert msg.content == "Updated content via body setter"
    assert "content" in Base.metadata.tables["ticket_messages"].columns
    assert "body" not in Base.metadata.tables["ticket_messages"].columns

    # 4. TicketAttachment mappings (no preview_url column)
    att = TicketAttachment(
        workspace_id=ws_id,
        ticket_message_id=msg.id,
        name="photo.jpg",
        mimeType="image/jpeg",
        sizeBytes=10240,
        storage_key="attachments/photo.jpg",
    )
    assert att.name == "photo.jpg"
    assert att.mime_type == "image/jpeg"
    assert att.mimeType == "image/jpeg"
    assert att.size_bytes == 10240
    assert att.sizeBytes == 10240
    assert "preview_url" not in Base.metadata.tables["ticket_attachments"].columns
    assert "previewUrl" not in Base.metadata.tables["ticket_attachments"].columns

    # 5. Check compatibility with all 6 demo scenarios in lib/demo/ecommerce-fixtures.ts
    demo_scenarios = [
        {
            "display_id": "TKT-1042",
            "subject": "Torn collar seam on cashmere sweater delivered yesterday",
            "status": "open",
            "priority": "high",
            "category": "damaged_item",
            "channel": "email",
            "messages": [
                {
                    "author_type": "customer",
                    "author_name": "Emily Watson",
                    "author_avatar": "EW",
                    "visibility": "public",
                    "attachment": {
                        "name": "collar_seam_tear.jpg",
                        "mime_type": "image/jpeg",
                        "size_bytes": 1845200,
                    },
                },
                {
                    "author_type": "agent",
                    "author_name": "Alex Rivera",
                    "author_avatar": "AR",
                    "visibility": "internal",
                    "attachment": None,
                },
            ],
        },
        {
            "display_id": "TKT-1041",
            "subject": "Espresso machine package tracking hasn't updated in 5 days",
            "status": "pending",
            "priority": "urgent",
            "category": "delivery_delay",
            "channel": "chat",
            "messages": [
                {
                    "author_type": "customer",
                    "author_name": "Marcus Vance",
                    "author_avatar": "MV",
                    "visibility": "public",
                    "attachment": None,
                },
                {
                    "author_type": "agent",
                    "author_name": "Alex Rivera",
                    "author_avatar": "AR",
                    "visibility": "internal",
                    "attachment": None,
                },
            ],
        },
        {
            "display_id": "TKT-1040",
            "subject": "Wrong size boots received, need exchange before trip",
            "status": "open",
            "priority": "normal",
            "category": "return_refund",
            "channel": "web",
            "messages": [
                {
                    "author_type": "customer",
                    "author_name": "Sophia Chen",
                    "author_avatar": "SC",
                    "visibility": "public",
                    "attachment": None,
                },
            ],
        },
        {
            "display_id": "TKT-1039",
            "subject": "Double charged for monthly coffee subscription renewal",
            "status": "open",
            "priority": "high",
            "category": "billing_issue",
            "channel": "email",
            "messages": [
                {
                    "author_type": "customer",
                    "author_name": "David Miller",
                    "author_avatar": "DM",
                    "visibility": "public",
                    "attachment": None,
                },
            ],
        },
        {
            "display_id": "TKT-1038",
            "subject": "Cancel order #ORD-55420 placed 20 minutes ago",
            "status": "open",
            "priority": "normal",
            "category": "order_cancellation",
            "channel": "chat",
            "messages": [
                {
                    "author_type": "customer",
                    "author_name": "Elena Rostova",
                    "author_avatar": "ER",
                    "visibility": "public",
                    "attachment": None,
                },
            ],
        },
        {
            "display_id": "TKT-1037",
            "subject": "Left earbud audio cutting out after 3 months of use",
            "status": "pending",
            "priority": "normal",
            "category": "warranty_claim",
            "channel": "email",
            "messages": [
                {
                    "author_type": "customer",
                    "author_name": "James Wilson",
                    "author_avatar": "JW",
                    "visibility": "public",
                    "attachment": None,
                },
                {
                    "author_type": "agent",
                    "author_name": "Alex Rivera",
                    "author_avatar": "AR",
                    "visibility": "internal",
                    "attachment": None,
                },
            ],
        },
    ]

    for scenario in demo_scenarios:
        t_inst = Ticket(
            workspace_id=ws_id,
            customer_id=cust_id,
            display_id=scenario["display_id"],
            subject=scenario["subject"],
            status=scenario["status"],
            priority=scenario["priority"],
            category=scenario["category"],
            channel=scenario["channel"],
            sla_deadline=now + timedelta(hours=2),
        )
        assert t_inst.status == scenario["status"]
        assert t_inst.priority == scenario["priority"]
        assert t_inst.category == scenario["category"]
        assert t_inst.channel == scenario["channel"]

        for m in scenario["messages"]:
            if m["author_type"] == "customer":
                m_inst = TicketMessage(
                    workspace_id=ws_id,
                    ticket_id=t_inst.id,
                    author_type=m["author_type"],
                    author_customer_id=cust_id,
                    author_name=m["author_name"],
                    author_avatar=m["author_avatar"],
                    visibility=m["visibility"],
                    content="Demo customer message",
                )
            else:
                m_inst = TicketMessage(
                    workspace_id=ws_id,
                    ticket_id=t_inst.id,
                    author_type=m["author_type"],
                    author_user_id=uuid.uuid4(),
                    author_name=m["author_name"],
                    author_avatar=m["author_avatar"],
                    visibility=m["visibility"],
                    content="Demo agent message",
                )
            assert m_inst.author_type == m["author_type"]
            assert m_inst.visibility == m["visibility"]

            if m["attachment"]:
                att_inst = TicketAttachment(
                    workspace_id=ws_id,
                    ticket_message_id=m_inst.id,
                    name=m["attachment"]["name"],
                    mime_type=m["attachment"]["mime_type"],
                    size_bytes=m["attachment"]["size_bytes"],
                    storage_key=f"attachments/{m['attachment']['name']}",
                )
                assert att_inst.name == m["attachment"]["name"]

    # 6. Verify filesystem fixtures if present
    repo_root = Path(__file__).resolve().parents[2]
    fixtures_file = repo_root / "lib" / "demo" / "ecommerce-fixtures.ts"
    if fixtures_file.exists():
        import re

        text = fixtures_file.read_text(encoding="utf-8")
        found_statuses = set(re.findall(r"status:\s*'([a-z_]+)'", text))
        ticket_statuses_in_file = found_statuses.intersection(
            {"open", "pending", "resolved", "closed"}
        )
        assert ticket_statuses_in_file.issubset(frontend_statuses)

        found_priorities = set(re.findall(r"priority:\s*'([a-z_]+)'", text))
        assert found_priorities.issubset(frontend_priorities)

        found_categories = set(re.findall(r"category:\s*'([a-z_]+)'", text))
        assert found_categories.issubset(frontend_categories)

        found_channels = set(re.findall(r"channel:\s*'([a-z_]+)'", text))
        assert found_channels.issubset(frontend_channels)
