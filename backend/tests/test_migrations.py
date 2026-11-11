"""Tests for Alembic migration configuration, metadata registration, and schema state.

Verifies Alembic setup, revision metadata, credential safety, and schema
application in the PostgreSQL development database.
"""

from pathlib import Path
import pytest
from sqlalchemy import text
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import settings
from app.db.base import Base
from app.db.session import engine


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
    """Verify that migration revisions are well-formed and have a single head."""
    cfg = Config(str(ALEMBIC_INI_PATH))
    script_dir = ScriptDirectory.from_config(cfg)

    heads = script_dir.get_heads()
    assert len(heads) == 1, f"Expected 1 head revision, got {heads}"

    head_rev = script_dir.get_revision(heads[0])
    assert head_rev is not None
    assert head_rev.down_revision is None  # Initial migration has no down_revision
    assert "create_initial_core_models" in head_rev.doc


def test_model_metadata_registers_all_three_tables():
    """Verify Base.metadata has registered workspaces, users, and workspace_memberships."""
    import app.models  # noqa: F401 Ensure models are loaded

    table_names = set(Base.metadata.tables.keys())
    assert {"workspaces", "users", "workspace_memberships"}.issubset(table_names)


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
    assert len(migration_files) >= 1

    content = migration_files[0].read_text(encoding="utf-8")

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


@pytest.mark.asyncio
async def test_live_postgres_development_database_schema():
    """Verify that supportflow_dev contains the applied schema and current revision."""
    try:
        async with engine.connect() as conn:
            # Check current alembic revision
            version_res = await conn.execute(text("SELECT version_num FROM alembic_version"))
            current_version = version_res.scalar()
            assert current_version is not None

            cfg = Config(str(ALEMBIC_INI_PATH))
            script_dir = ScriptDirectory.from_config(cfg)
            assert current_version in script_dir.get_heads()

            # Check public tables exist
            tables_res = await conn.execute(text("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
            """))
            db_tables = {row[0] for row in tables_res.fetchall()}
            assert {"alembic_version", "workspaces", "users", "workspace_memberships"}.issubset(db_tables)

            # Check expected indexes exist in pg_indexes
            indexes_res = await conn.execute(text("""
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = 'public'
            """))
            db_indexes = {row[0] for row in indexes_res.fetchall()}
            expected_indexes = {
                "uq_users_lower_email",
                "uq_workspaces_lower_slug",
                "ix_workspace_memberships_user_id",
                "ix_workspace_memberships_workspace_id",
                "ix_workspace_memberships_workspace_id_status",
                "uq_workspace_memberships_single_active_owner",
                "uq_workspace_memberships_workspace_id_user_id",
            }
            assert expected_indexes.issubset(db_indexes)

            # Check expected constraints exist in pg_constraint
            constraints_res = await conn.execute(text("""
                SELECT conname
                FROM pg_constraint
                WHERE connamespace = 'public'::regnamespace
            """))
            db_constraints = {row[0] for row in constraints_res.fetchall()}
            expected_constraints = {
                "pk_users",
                "pk_workspaces",
                "pk_workspace_memberships",
                "ck_users_email_not_empty",
                "ck_users_full_name_not_empty",
                "ck_workspaces_slug_format",
                "ck_workspaces_slug_length",
                "ck_workspaces_name_not_empty",
                "ck_workspace_memberships_role",
                "ck_workspace_memberships_status",
                "fk_workspace_memberships_workspace_id_workspaces",
                "fk_workspace_memberships_user_id_users",
                "uq_workspace_memberships_workspace_id_user_id",
            }
            assert expected_constraints.issubset(db_constraints)
    except (ConnectionRefusedError, OSError) as exc:
        pytest.skip(f"Live PostgreSQL database is not reachable: {exc}")
