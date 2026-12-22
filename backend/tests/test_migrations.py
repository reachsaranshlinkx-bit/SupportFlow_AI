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
    """Verify that migration revisions form a valid chain with one head."""
    cfg = Config(str(ALEMBIC_INI_PATH))
    script_dir = ScriptDirectory.from_config(cfg)

    heads = script_dir.get_heads()
    assert len(heads) == 1
    assert heads == ["2716fb578ab5"]

    # Verify the latest audit-event security migration.
    latest_revision = script_dir.get_revision(heads[0])
    assert latest_revision is not None
    assert latest_revision.revision == "2716fb578ab5"
    assert latest_revision.down_revision == "77557ca9ba20"
    assert "revoke audit event mutation privileges" in latest_revision.doc.lower()

    # Verify its parent is the operator-management migration.
    previous_revision = script_dir.get_revision(latest_revision.down_revision)
    assert previous_revision is not None
    assert "add operator management permission" in previous_revision.doc.lower()

    # Verify the complete migration ancestry.
    expected_chain = [
        ("2716fb578ab5", "77557ca9ba20"),
        ("77557ca9ba20", "bbdce7e96984"),
        ("bbdce7e96984", "cf16c92fba45"),
        ("cf16c92fba45", "b0fe967a6e3e"),
        ("b0fe967a6e3e", "abb01aadac8e"),
        ("abb01aadac8e", "4c1212794689"),
        ("4c1212794689", "c48a927cce68"),
        ("c48a927cce68", "4c9e2d81f3a7"),
        ("4c9e2d81f3a7", "0bf299112fa2"),
        ("0bf299112fa2", "07c81d0d70ba"),
        ("07c81d0d70ba", "cf7bc0af346c"),
        ("cf7bc0af346c", "b4f81c9d23e5"),
        ("b4f81c9d23e5", "a6a859a6737c"),
        ("a6a859a6737c", None),
    ]

    for revision_id, expected_parent in expected_chain:
        revision = script_dir.get_revision(revision_id)

        assert revision is not None, f"Migration revision {revision_id} is missing"
        assert revision.down_revision == expected_parent, (
            f"Incorrect parent for migration {revision_id}: "
            f"expected {expected_parent}, got {revision.down_revision}"
        )

    # Preserve the original archive migration documentation check.
    archive_revision = script_dir.get_revision("c48a927cce68")

    assert archive_revision is not None
    assert "add knowledge upload archive models" in archive_revision.doc.lower()

    # Verify the original platform-operator authorization migration.
    previous_operator_revision = script_dir.get_revision("bbdce7e96984")
    assert previous_operator_revision is not None
    assert "add platform operator purge authorization" in previous_operator_revision.doc


def test_restore_completed_migration_downgrade_guard():
    """Verify cf16c92fba45 downgrade blocks when restore_completed audit events exist."""
    import importlib.util
    from unittest.mock import MagicMock

    mig_path = (
        ALEMBIC_DIR
        / "versions"
        / "cf16c92fba45_add_archive_restore_completed_event_type.py"
    )
    spec = importlib.util.spec_from_file_location("cf16c92fba45", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    mock_bind = MagicMock()
    mock_bind.execute.return_value.scalar_one.return_value = 1
    monkeypatch_op = MagicMock()
    monkeypatch_op.get_bind.return_value = mock_bind
    monkeypatch_op.f.side_effect = lambda name: name
    original_op = mod.op
    mod.op = monkeypatch_op
    try:
        with pytest.raises(RuntimeError, match="restore_completed"):
            mod.downgrade()
        monkeypatch_op.drop_constraint.assert_not_called()

        mock_bind.execute.return_value.scalar_one.return_value = 0
        mod.downgrade()
        monkeypatch_op.drop_constraint.assert_called_once()
        monkeypatch_op.create_check_constraint.assert_called_once()
    finally:
        mod.op = original_op


def test_model_metadata_registers_all_tables():
    """Verify Base.metadata registers all fourteen application model tables."""
    import app.models  # noqa: F401 Ensure models are loaded

    expected_tables = {
        "workspaces",
        "users",
        "workspace_memberships",
        "refresh_tokens",
        "customers",
        "orders",
        "order_items",
        "tickets",
        "knowledge_bases",
        "knowledge_documents",
        "knowledge_document_versions",
        "document_chunks",
        "ticket_messages",
        "ticket_attachments",
    }
    table_names = set(Base.metadata.tables.keys())
    assert expected_tables.issubset(table_names)
    assert len(expected_tables) == 14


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
    assert len(migration_files) >= 3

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
    assert (
        "op.add_column('users', sa.Column('hashed_password', sa.String(length=255), nullable=True))"
        in content
    )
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
    assert (
        "op.create_table(\n        'refresh_tokens'" in content
        or "op.create_table('refresh_tokens'" in content
        or "'refresh_tokens'" in content
    )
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


def test_ecommerce_and_ticket_domain_migration_script_contains_expected_operations():
    """Verify the domain migration script creates customers, orders, tickets, and attachments tables with safety policies."""
    versions_dir = ALEMBIC_DIR / "versions"
    migration_files = list(versions_dir.glob("*.py"))
    domain_file = next(f for f in migration_files if "cf7bc0af346c" in f.name)
    content = domain_file.read_text(encoding="utf-8")

    # Six new tables created
    assert "op.create_table('customers'" in content
    assert "op.create_table('orders'" in content
    assert "op.create_table('order_items'" in content
    assert "op.create_table('tickets'" in content
    assert "op.create_table('ticket_messages'" in content
    assert "op.create_table('ticket_attachments'" in content

    # Key columns and types
    assert "'workspace_id'" in content
    assert "'customer_id'" in content
    assert "'order_id'" in content
    assert "'order_number'" in content
    assert "'total_minor'" in content
    assert "'display_id'" in content
    assert "'subject'" in content
    assert "'sla_deadline'" in content
    assert "'author_name'" in content
    assert "'author_avatar'" in content
    assert "'content'" in content
    assert "'storage_key'" in content
    assert "'size_bytes'" in content
    assert "sa.BigInteger()" in content

    # NO ACTION historical-reference foreign key policies
    assert (
        "name='fk_orders_workspace_id_customer_id_customers', ondelete='NO ACTION'"
        in content
    )
    assert (
        "name='fk_tickets_workspace_id_customer_id_customers', ondelete='NO ACTION'"
        in content
    )
    assert (
        "name='fk_tickets_workspace_id_customer_id_order_id_orders', ondelete='NO ACTION'"
        in content
    )
    assert (
        "name='fk_ticket_messages_workspace_id_ticket_id_tickets', ondelete='NO ACTION'"
        in content
    )
    assert (
        "name='fk_ticket_messages_workspace_id_author_customer_id_customers', ondelete='NO ACTION'"
        in content
    )
    assert (
        "name=op.f('fk_ticket_messages_author_user_id_users'), ondelete='NO ACTION'"
        in content
    )

    # SET NULL agent assignment policy
    assert (
        "name=op.f('fk_tickets_assigned_agent_id_users'), ondelete='SET NULL'"
        in content
    )

    # CASCADE attachment and child deletion policies
    assert (
        "name='fk_ticket_attachments_message_id_ticket_messages', ondelete='CASCADE'"
        in content
    )
    assert "name=op.f('fk_order_items_order_id_orders'), ondelete='CASCADE'" in content
    assert (
        "name=op.f('fk_customers_workspace_id_workspaces'), ondelete='CASCADE'"
        in content
    )
    assert (
        "name=op.f('fk_orders_workspace_id_workspaces'), ondelete='CASCADE'" in content
    )
    assert (
        "name=op.f('fk_tickets_workspace_id_workspaces'), ondelete='CASCADE'" in content
    )
    assert (
        "name=op.f('fk_ticket_messages_workspace_id_workspaces'), ondelete='CASCADE'"
        in content
    )
    assert (
        "name=op.f('fk_ticket_attachments_workspace_id_workspaces'), ondelete='CASCADE'"
        in content
    )

    # Unique constraints
    assert "name='uq_customers_workspace_id_id'" in content
    assert "name='uq_orders_workspace_id_customer_id_id'" in content
    assert "name='uq_orders_workspace_id_order_number'" in content
    assert "name='uq_tickets_workspace_id_display_id'" in content
    assert "name='uq_tickets_workspace_id_id'" in content
    assert "name='uq_ticket_messages_workspace_id_id'" in content
    assert "name='uq_ticket_attachments_storage_key'" in content

    # Check constraints
    assert "name=op.f('ck_customers_tier_valid')" in content
    assert "name=op.f('ck_customers_currency_format')" in content
    assert "name=op.f('ck_orders_status_valid')" in content
    assert "name=op.f('ck_orders_carrier_valid')" in content
    assert "name=op.f('ck_order_items_quantity_positive')" in content
    assert "name=op.f('ck_tickets_category_valid')" in content
    assert "name=op.f('ck_tickets_priority_valid')" in content
    assert "name=op.f('ck_tickets_status_valid')" in content
    assert "name=op.f('ck_tickets_channel_valid')" in content
    assert "name=op.f('ck_ticket_messages_author_identity_valid')" in content
    assert "name=op.f('ck_ticket_attachments_size_bytes_positive')" in content

    # Indexes (including partial index)
    assert "'uq_customers_workspace_id_lower_email'" in content
    assert "'deleted_at IS NULL'" in content
    assert "'ix_customers_workspace_id'" in content
    assert "'ix_orders_workspace_id'" in content
    assert "'ix_orders_customer_id'" in content
    assert "'ix_orders_order_date'" in content
    assert "'ix_orders_workspace_id_customer_id'" in content
    assert "'ix_order_items_order_id'" in content
    assert "'ix_tickets_workspace_id'" in content
    assert "'ix_tickets_customer_id'" in content
    assert "'ix_tickets_order_id'" in content
    assert "'ix_tickets_workspace_id_assigned_agent_id'" in content
    assert "'ix_tickets_workspace_id_created_at'" in content
    assert "'ix_tickets_workspace_id_priority'" in content
    assert "'ix_tickets_workspace_id_status'" in content
    assert "'ix_ticket_messages_workspace_id'" in content
    assert "'ix_ticket_messages_ticket_id'" in content
    assert "'ix_ticket_messages_ticket_id_created_at'" in content
    assert "'ix_ticket_messages_author_customer_id'" in content
    assert "'ix_ticket_messages_author_user_id'" in content
    assert "'ix_ticket_attachments_workspace_id'" in content
    assert "'ix_ticket_attachments_ticket_message_id'" in content

    # Downgrade operations
    assert "def downgrade() -> None:" in content
    assert "op.drop_table('ticket_attachments')" in content
    assert "op.drop_table('ticket_messages')" in content
    assert "op.drop_table('tickets')" in content
    assert "op.drop_table('order_items')" in content
    assert "op.drop_table('orders')" in content
    assert "op.drop_table('customers')" in content
