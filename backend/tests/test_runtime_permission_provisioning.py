"""Static regression tests for runtime database permission provisioning."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SQL_PATH = REPO_ROOT / "docker" / "provision-runtime-permissions.sql"


@pytest.fixture(scope="module")
def provisioning_sql() -> str:
    """Load the canonical runtime permission provisioning script."""
    assert SQL_PATH.is_file(), f"SQL provisioning file not found: {SQL_PATH}"
    return re.sub(r"\s+", " ", SQL_PATH.read_text(encoding="utf-8")).lower()


def test_provisioning_script_has_one_transaction(provisioning_sql: str) -> None:
    """All permission changes must be enclosed in one transaction."""
    assert len(re.findall(r"\bbegin\s*;", provisioning_sql)) == 1
    assert len(re.findall(r"\bcommit\s*;", provisioning_sql)) == 1


def test_protected_tables_are_excluded_from_blanket_crud_grants(
    provisioning_sql: str,
) -> None:
    """Migration history and audit events must not receive blanket CRUD grants."""
    assert (
        "and c.relname not in "
        "( 'alembic_version', 'platform_operator_audit_events', 'knowledge_document_publication_events' )"
        in provisioning_sql
    )


def test_audit_table_receives_only_select_and_insert(
    provisioning_sql: str,
) -> None:
    """The audit table must have explicit restrictive permissions."""
    assert (
        "revoke all privileges on table "
        "public.platform_operator_audit_events from supportflow_app" in provisioning_sql
    )
    assert (
        "grant select, insert on table "
        "public.platform_operator_audit_events to supportflow_app" in provisioning_sql
    )


def test_alembic_table_privileges_are_revoked(provisioning_sql: str) -> None:
    """The runtime role must not access migration history."""
    assert (
        "revoke all privileges on table public.alembic_version "
        "from supportflow_app" in provisioning_sql
    )


def test_default_privileges_are_preserved(provisioning_sql: str) -> None:
    """Ordinary future application tables retain CRUD permissions."""
    assert provisioning_sql.count("alter default privileges") == 3
    assert (
        "grant select, insert, update, delete on tables to supportflow_app"
        in provisioning_sql
    )


def test_effective_permission_checks_precede_commit(
    provisioning_sql: str,
) -> None:
    """The script must verify protected permissions before committing."""
    verification_position = provisioning_sql.index(
        "verify effective runtime permissions"
    )
    commit_position = provisioning_sql.rfind("commit;")

    assert verification_position < commit_position

    assert "has_table_privilege" in provisioning_sql
    assert "has_schema_privilege" in provisioning_sql
    assert "audit_events" in provisioning_sql
    assert "has_any_column_privilege" in provisioning_sql
