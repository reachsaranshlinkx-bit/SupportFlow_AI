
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
