"""harden upload operation leases and manual review

Revision ID: 4c9e2d81f3a7
Revises: 0bf299112fa2
Create Date: 2026-12-02

Retention and deletion note:
    Changes workspace, knowledge-base, document, and version foreign keys on
    ``knowledge_document_upload_operations`` from ``ON DELETE CASCADE`` to
    ``ON DELETE RESTRICT``. Physical parent deletion is intentionally rejected
    while upload operation ledger rows remain so unfinished cleanup work is
    never silently deleted before storage reconciliation. Resolved records must
    be archived/purged explicitly by a future retention workflow prior to any
    physical parent deletion.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4c9e2d81f3a7"
down_revision: str | Sequence[str] | None = "0bf299112fa2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add upload/recovery lease columns, MANUAL_REVIEW status, and RESTRICT FKs."""

    op.add_column(
        "knowledge_document_upload_operations",
        sa.Column("upload_lease_token", sa.UUID(), nullable=True),
    )
    op.add_column(
        "knowledge_document_upload_operations",
        sa.Column(
            "upload_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "knowledge_document_upload_operations",
        sa.Column("recovery_lease_token", sa.UUID(), nullable=True),
    )
    op.add_column(
        "knowledge_document_upload_operations",
        sa.Column(
            "recovery_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_status_valid"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_status_valid"),
        "knowledge_document_upload_operations",
        "status IN ('prepared', 'stored', 'completed', 'cleanup_pending', 'cleaned', 'manual_review')",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_manual_review_has_no_retry"),
        "knowledge_document_upload_operations",
        "(status != 'manual_review') OR next_attempt_at IS NULL",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_upload_lease_pair"),
        "knowledge_document_upload_operations",
        "(upload_lease_token IS NULL) = (upload_lease_expires_at IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_recovery_lease_pair"),
        "knowledge_document_upload_operations",
        "(recovery_lease_token IS NULL) = (recovery_lease_expires_at IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_exclusive_active_leases"),
        "knowledge_document_upload_operations",
        "upload_lease_token IS NULL OR recovery_lease_token IS NULL",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_terminal_status_clears_leases"),
        "knowledge_document_upload_operations",
        "(status NOT IN ('completed', 'cleaned', 'manual_review')) OR "
        "(upload_lease_token IS NULL AND upload_lease_expires_at IS NULL AND "
        "recovery_lease_token IS NULL AND recovery_lease_expires_at IS NULL)",
    )

    op.drop_constraint(
        op.f("fk_knowledge_document_upload_operations_workspace_id_workspaces"),
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f("fk_knowledge_document_upload_operations_workspace_id_workspaces"),
        "knowledge_document_upload_operations",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint(
        "fk_kdoc_upload_ops_workspace_kb",
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_kdoc_upload_ops_workspace_kb",
        "knowledge_document_upload_operations",
        "knowledge_bases",
        ["workspace_id", "knowledge_base_id"],
        ["workspace_id", "id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint(
        "fk_kdoc_upload_ops_workspace_document",
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_kdoc_upload_ops_workspace_document",
        "knowledge_document_upload_operations",
        "knowledge_documents",
        ["workspace_id", "document_id"],
        ["workspace_id", "id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint(
        "fk_kdoc_upload_ops_workspace_document_version",
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_kdoc_upload_ops_workspace_document_version",
        "knowledge_document_upload_operations",
        "knowledge_document_versions",
        ["workspace_id", "document_id", "version_id"],
        ["workspace_id", "document_id", "id"],
        ondelete="RESTRICT",
    )

    op.create_index(
        "ix_kdoc_upload_ops_recovery_claim",
        "knowledge_document_upload_operations",
        [
            "status",
            "recovery_lease_expires_at",
            "next_attempt_at",
            "upload_lease_expires_at",
            "created_at",
        ],
        unique=False,
        postgresql_where=sa.text("status IN ('prepared', 'stored', 'cleanup_pending')"),
    )
    op.create_index(
        "ix_kdoc_versions_storage_key",
        "knowledge_document_versions",
        ["storage_key"],
        unique=False,
        postgresql_where=sa.text("storage_key IS NOT NULL"),
    )


def downgrade() -> None:
    """Revert lease columns, MANUAL_REVIEW status, and RESTRICT FKs safely."""

    bind = op.get_bind()
    manual_review_count = bind.execute(
        sa.text(
            "SELECT count(*) FROM knowledge_document_upload_operations "
            "WHERE status = 'manual_review'"
        )
    ).scalar_one()
    if manual_review_count:
        raise RuntimeError(
            f"Cannot downgrade revision 4c9e2d81f3a7 while {manual_review_count} "
            "knowledge_document_upload_operations record(s) remain in "
            "'manual_review' status. Explicitly resolve or requeue them before downgrading."
        )

    op.drop_index(
        "ix_kdoc_versions_storage_key",
        table_name="knowledge_document_versions",
    )
    op.drop_index(
        "ix_kdoc_upload_ops_recovery_claim",
        table_name="knowledge_document_upload_operations",
    )

    op.drop_constraint(
        "fk_kdoc_upload_ops_workspace_document_version",
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_kdoc_upload_ops_workspace_document_version",
        "knowledge_document_upload_operations",
        "knowledge_document_versions",
        ["workspace_id", "document_id", "version_id"],
        ["workspace_id", "document_id", "id"],
        ondelete="CASCADE",
    )

    op.drop_constraint(
        "fk_kdoc_upload_ops_workspace_document",
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_kdoc_upload_ops_workspace_document",
        "knowledge_document_upload_operations",
        "knowledge_documents",
        ["workspace_id", "document_id"],
        ["workspace_id", "id"],
        ondelete="CASCADE",
    )

    op.drop_constraint(
        "fk_kdoc_upload_ops_workspace_kb",
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_kdoc_upload_ops_workspace_kb",
        "knowledge_document_upload_operations",
        "knowledge_bases",
        ["workspace_id", "knowledge_base_id"],
        ["workspace_id", "id"],
        ondelete="CASCADE",
    )

    op.drop_constraint(
        op.f("fk_knowledge_document_upload_operations_workspace_id_workspaces"),
        "knowledge_document_upload_operations",
        type_="foreignkey",
    )
    op.create_foreign_key(
        op.f("fk_knowledge_document_upload_operations_workspace_id_workspaces"),
        "knowledge_document_upload_operations",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_terminal_status_clears_leases"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_exclusive_active_leases"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_recovery_lease_pair"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_upload_lease_pair"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_manual_review_has_no_retry"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_operations_status_valid"),
        "knowledge_document_upload_operations",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_operations_status_valid"),
        "knowledge_document_upload_operations",
        "status IN ('prepared', 'stored', 'completed', 'cleanup_pending', 'cleaned')",
    )

    op.drop_column("knowledge_document_upload_operations", "recovery_lease_expires_at")
    op.drop_column("knowledge_document_upload_operations", "recovery_lease_token")
    op.drop_column("knowledge_document_upload_operations", "upload_lease_expires_at")
    op.drop_column("knowledge_document_upload_operations", "upload_lease_token")
