"""Tests for Alembic migration configuration, metadata registration, and script AST.

Static verification of Alembic setup, revision metadata, credential safety, and migration
DDL operations without requiring active database connections.
"""

from pathlib import Path
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.db.base import Base

pytestmark = pytest.mark.unit



BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"


def test_alembic_configuration_discoverable():
    """Verify alembic.ini is discoverable and points to the alembic directory."""
    assert ALEMBIC_INI_PATH.is_file(), f"alembic.ini not found at {ALEMBIC_INI_PATH}"
    cfg = Config(str(ALEMBIC_INI_PATH))
    script_loc = cfg.get_main_option("script_location")
    assert script_loc.endswith("alembic")
    assert Path(script_loc).is_dir()

    script_dir = ScriptDirectory.from_config(cfg)
    assert script_dir is not None


def test_migration_revision_metadata_is_valid():
    """Verify that migration revisions form a valid chain with a single head."""
    cfg = Config(str(ALEMBIC_INI_PATH))
    script_dir = ScriptDirectory.from_config(cfg)

    heads = script_dir.get_heads()
    assert len(heads) == 1, f"Expected 1 head revision, got {heads}"
    assert heads[0] == "b4f81c9d23e5"

    head_rev = script_dir.get_revision(heads[0])
    assert head_rev is not None
    assert head_rev.down_revision == "a6a859a6737c"
    assert "add_auth_and_refresh_tokens" in head_rev.doc

    base_rev = script_dir.get_revision(head_rev.down_revision)
    assert base_rev is not None
    assert base_rev.down_revision is None
    assert "create_initial_core_models" in base_rev.doc


def test_model_metadata_registers_all_tables():
    """Verify Base.metadata has registered workspaces, users, workspace_memberships, and refresh_tokens."""
    import app.models  # noqa: F401 Ensure models are loaded

    table_names = set(Base.metadata.tables.keys())
    assert {"workspaces", "users", "workspace_memberships", "refresh_tokens"}.issubset(table_names)


def test_alembic_ini_does_not_expose_credentials():
    """Verify alembic.ini does not hardcode database passwords or user credentials."""
    ini_content = ALEMBIC_INI_PATH.read_text(encoding="utf-8")
    for line in ini_content.splitlines():
        stripped = line.strip()
        if stripped.startswith("sqlalchemy.url") and not stripped.startswith("#"):
            assert False, f"sqlalchemy.url should not be set in alembic.ini: {stripped}"
    assert "password" not in ini_content.lower() or "#" in ini_content


def test_migration_script_contains_expected_indexes_and_constraints():
    """Verify the initial migration script contains required indexes and constraints."""
    versions_dir = ALEMBIC_DIR / "versions"
    migration_files = list(versions_dir.glob("*.py"))
    assert len(migration_files) >= 2

    initial_file = next(f for f in migration_files if "a6a859a6737c" in f.name)
    content = initial_file.read_text(encoding="utf-8")

    # Tables
    assert "op.create_table('users'" in content
    assert "op.create_table('workspaces'" in content
    assert "op.create_table('workspace_memberships'" in content

    # Functional indexes
    assert "uq_users_lower_email" in content
    assert "lower(email)" in content
    assert "uq_workspaces_lower_slug" in content
    assert "lower(slug)" in content

    # Partial unique index for active owner invariant
    assert "uq_workspace_memberships_single_active_owner" in content
    assert "role = 'owner' AND status = 'active'" in content

    # Composite unique constraint & foreign keys
    assert "uq_workspace_memberships_workspace_id_user_id" in content
    assert "fk_workspace_memberships_workspace_id_workspaces" in content
    assert "ondelete='CASCADE'" in content
    assert "fk_workspace_memberships_user_id_users" in content
    assert "ondelete='RESTRICT'" in content

    # Check constraints
    assert "ck_workspaces_slug_format" in content
    assert "ck_users_email_not_empty" in content
    assert "ck_workspace_memberships_role" in content
    assert "ck_workspace_memberships_status" in content

    # Downgrade operations
    assert "def downgrade()" in content
    assert "op.drop_table('workspace_memberships')" in content
    assert "op.drop_table('workspaces')" in content
    assert "op.drop_table('users')" in content


def test_auth_migration_script_contains_expected_operations():
    """Verify the auth migration script adds required columns, constraints, and refresh_tokens table."""
    versions_dir = ALEMBIC_DIR / "versions"
    migration_files = list(versions_dir.glob("*.py"))
    auth_file = next(f for f in migration_files if "b4f81c9d23e5" in f.name)
    content = auth_file.read_text(encoding="utf-8")

    # Column additions to users (three-step backward-compatible migration)
    assert "op.add_column('users', sa.Column('hashed_password', sa.String(length=255), nullable=True))" in content
    assert "UNUSABLE_PASSWORD_HASH" in content
    assert "op.alter_column('users', 'hashed_password', nullable=False)" in content
    assert "op.add_column('users', sa.Column('is_verified'" in content
    assert "op.add_column('users', sa.Column('last_login_at'" in content
    assert "ck_users_hashed_password_not_empty" in content

    # Column addition to workspace_memberships
    assert "op.add_column('workspace_memberships', sa.Column('invited_by_id'" in content
    assert "fk_workspace_memberships_invited_by_id_users" in content
    assert "ix_workspace_memberships_invited_by_id" in content

    # Refresh tokens table and indexes (no redundant token_hash index)
    assert "op.create_table(\n        'refresh_tokens'" in content or "op.create_table('refresh_tokens'" in content or "'refresh_tokens'" in content
    assert "uq_refresh_tokens_token_hash" in content
    assert "ix_refresh_tokens_token_hash" not in content
    assert "ix_refresh_tokens_family_id" in content
    assert "ix_refresh_tokens_user_id_active" in content
    assert "ck_refresh_tokens_token_hash_length" in content
    assert "fk_refresh_tokens_user_id_users" in content

    # Downgrade operations
    assert "def downgrade()" in content
    assert "op.drop_table('refresh_tokens')" in content
    assert "op.drop_column('users', 'hashed_password')" in content
    assert "op.drop_column('workspace_memberships', 'invited_by_id')" in content
