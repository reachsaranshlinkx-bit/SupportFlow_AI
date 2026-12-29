"""PostgreSQL integration tests for runtime permission provisioning."""

from __future__ import annotations

from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.db_utils import get_validated_test_database_url

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROVISIONING_SQL_PATH = (
    BACKEND_DIR.parent / "docker" / "provision-runtime-permissions.sql"
)

TEST_DATABASE = "supportflow_operator_bootstrap_test"

PERMISSION_QUERY = """
SELECT
    has_any_column_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'UPDATE'
    ) AS audit_column_update,

    has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'SELECT'
    ) AS alembic_column_select,

    has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'INSERT'
    ) AS alembic_column_insert,

    has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'UPDATE'
    ) AS alembic_column_update,

    has_any_column_privilege(
        'supportflow_app',
        'public.alembic_version',
        'REFERENCES'
    ) AS alembic_column_references,
    has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'SELECT'
    ) AS audit_select,
    has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'INSERT'
    ) AS audit_insert,
    has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'UPDATE'
    ) AS audit_update,
    has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'DELETE'
    ) AS audit_delete,
    has_table_privilege(
        'supportflow_app',
        'public.platform_operator_audit_events',
        'TRUNCATE'
    ) AS audit_truncate,

    has_table_privilege(
        'supportflow_app',
        'public.customers',
        'SELECT'
    ) AS customers_select,
    has_table_privilege(
        'supportflow_app',
        'public.customers',
        'INSERT'
    ) AS customers_insert,
    has_table_privilege(
        'supportflow_app',
        'public.customers',
        'UPDATE'
    ) AS customers_update,
    has_table_privilege(
        'supportflow_app',
        'public.customers',
        'DELETE'
    ) AS customers_delete,

    has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'SELECT'
    ) AS alembic_select,
    has_table_privilege(
        'supportflow_app',
        'public.alembic_version',
        'UPDATE'
    ) AS alembic_update,

    has_schema_privilege(
        'supportflow_app',
        'public',
        'CREATE'
    ) AS schema_create;
"""

EXPECTED_PERMISSIONS = {
    "audit_select": True,
    "audit_insert": True,
    "audit_update": False,
    "audit_delete": False,
    "audit_truncate": False,
    "customers_select": True,
    "customers_insert": True,
    "customers_update": True,
    "customers_delete": True,
    "alembic_select": False,
    "alembic_update": False,
    "schema_create": False,
    "audit_column_update": False,
    "alembic_column_select": False,
    "alembic_column_insert": False,
    "alembic_column_update": False,
    "alembic_column_references": False,
}


pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_runtime_permission_provisioning_is_repeatable(
    operator_bootstrap_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Verify provisioning produces identical secure permissions on repeated runs."""
    assert operator_bootstrap_session_factory is not None
    assert PROVISIONING_SQL_PATH.is_file()

    database_url = get_validated_test_database_url(
        "SUPPORTFLOW_OPERATOR_BOOTSTRAP_TEST_DATABASE_URL",
        expected_db=TEST_DATABASE,
    )

    if not database_url.username or not database_url.host or not database_url.database:
        raise RuntimeError("Incomplete dedicated integration database URL.")

    connection = await asyncpg.connect(
        host=database_url.host,
        port=database_url.port or 5432,
        user=database_url.username,
        password=database_url.password,
        database=database_url.database,
    )

    try:
        database_name, connected_user = await connection.fetchrow(
            "SELECT current_database(), current_user"
        )

        assert database_name == TEST_DATABASE
        assert connected_user == "supportflow_migrator"

        sql = PROVISIONING_SQL_PATH.read_text(encoding="utf-8")

        # Run the complete provisioning script twice.
        for run_number in (1, 2):
            await connection.execute(sql)

            result = await connection.fetchrow(PERMISSION_QUERY)

            assert result is not None
            assert dict(result) == EXPECTED_PERMISSIONS, (
                f"Permission mismatch after provisioning run {run_number}: "
                f"{dict(result)}"
            )

    finally:
        await connection.close()


PUBLICATION_AUDIT_PERMISSION_QUERY = """
SELECT
    has_table_privilege(
        'supportflow_app',
        'public.knowledge_document_publication_events',
        'SELECT'
    ) AS pub_audit_select,
    has_table_privilege(
        'supportflow_app',
        'public.knowledge_document_publication_events',
        'INSERT'
    ) AS pub_audit_insert,
    has_table_privilege(
        'supportflow_app',
        'public.knowledge_document_publication_events',
        'UPDATE'
    ) AS pub_audit_update,
    has_table_privilege(
        'supportflow_app',
        'public.knowledge_document_publication_events',
        'DELETE'
    ) AS pub_audit_delete,
    has_table_privilege(
        'supportflow_app',
        'public.knowledge_document_publication_events',
        'TRUNCATE'
    ) AS pub_audit_truncate,
    has_any_column_privilege(
        'supportflow_app',
        'public.knowledge_document_publication_events',
        'UPDATE'
    ) AS pub_audit_column_update;
"""

EXPECTED_PUBLICATION_AUDIT_PERMISSIONS = {
    "pub_audit_select": True,
    "pub_audit_insert": True,
    "pub_audit_update": False,
    "pub_audit_delete": False,
    "pub_audit_truncate": False,
    "pub_audit_column_update": False,
}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_runtime_permission_provisioning_protects_publication_audit_events() -> (
    None
):
    """Verify repeated provisioning preserves append-only privileges on publication audit events."""
    assert PROVISIONING_SQL_PATH.is_file()

    database_url = get_validated_test_database_url(
        "SUPPORTFLOW_MIGRATION_DATABASE_URL",
        expected_db="supportflow_migration_test",
    )

    if not database_url.username or not database_url.host or not database_url.database:
        raise RuntimeError("Incomplete dedicated current-head test database URL.")

    connection = await asyncpg.connect(
        host=database_url.host,
        port=database_url.port or 5432,
        user=database_url.username,
        password=database_url.password,
        database=database_url.database,
    )

    try:
        database_name, connected_user, database_owner = await connection.fetchrow(
            """
            SELECT
                current_database(),
                current_user,
                pg_get_userbyid(d.datdba) AS database_owner
            FROM pg_database AS d
            WHERE d.datname = current_database()
            """
        )
        assert database_name == "supportflow_migration_test"
        assert connected_user == "supportflow_migrator"
        assert database_owner == "postgres"

        public_schema_owner = await connection.fetchval(
            """
            SELECT pg_get_userbyid(nspowner)
            FROM pg_namespace
            WHERE nspname = 'public'
            """
        )
        assert public_schema_owner == "supportflow_migrator"

        pub_table_owner = await connection.fetchval(
            """
            SELECT pg_get_userbyid(c.relowner)
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND c.relname = 'knowledge_document_publication_events'
            """
        )
        assert pub_table_owner == "supportflow_migrator"

        revisions = [
            row["version_num"]
            for row in await connection.fetch("SELECT version_num FROM alembic_version")
        ]
        assert revisions == ["c3e8a1b4d9f2"], (
            f"Expected Alembic revision ['c3e8a1b4d9f2'], got {revisions!r}"
        )

        pub_table = await connection.fetchval(
            "SELECT to_regclass('public.knowledge_document_publication_events')"
        )
        assert pub_table is not None

        sql = PROVISIONING_SQL_PATH.read_text(encoding="utf-8")

        for run_number in (1, 2):
            await connection.execute(sql)
            result = await connection.fetchrow(PUBLICATION_AUDIT_PERMISSION_QUERY)
            assert result is not None
            assert dict(result) == EXPECTED_PUBLICATION_AUDIT_PERMISSIONS, (
                f"Publication audit permission mismatch after run {run_number}: "
                f"{dict(result)}"
            )
    finally:
        await connection.close()
