"""Integration test verifying applied schema in supportflow_test."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

pytestmark = pytest.mark.integration

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


@pytest.mark.asyncio
async def test_live_postgres_test_database_schema(test_engine):
    """Verify that supportflow_test contains the applied schema and current revision."""
    async with test_engine.connect() as conn:
        # Confirm connected strictly to supportflow_test
        db_res = await conn.execute(text("SELECT current_database();"))
        assert db_res.scalar() == "supportflow_test"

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
        assert {"alembic_version", "workspaces", "users", "workspace_memberships", "refresh_tokens"}.issubset(db_tables)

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
            "ix_workspace_memberships_invited_by_id",
            "uq_workspace_memberships_single_active_owner",
            "uq_workspace_memberships_workspace_id_user_id",
            "ix_refresh_tokens_family_id",
            "ix_refresh_tokens_user_id",
            "ix_refresh_tokens_user_id_active",
            "uq_refresh_tokens_token_hash",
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
            "pk_refresh_tokens",
            "ck_users_email_not_empty",
            "ck_users_full_name_not_empty",
            "ck_users_hashed_password_not_empty",
            "ck_workspaces_slug_format",
            "ck_workspaces_slug_length",
            "ck_workspaces_name_not_empty",
            "ck_workspace_memberships_role",
            "ck_workspace_memberships_status",
            "ck_refresh_tokens_token_hash_length",
            "fk_workspace_memberships_workspace_id_workspaces",
            "fk_workspace_memberships_user_id_users",
            "fk_workspace_memberships_invited_by_id_users",
            "fk_refresh_tokens_user_id_users",
            "uq_workspace_memberships_workspace_id_user_id",
            "uq_refresh_tokens_token_hash",
        }
        assert expected_constraints.issubset(db_constraints)
