"""add knowledge document upload operations

Revision ID: 0bf299112fa2
Revises: 07c81d0d70ba
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0bf299112fa2"
down_revision: str | Sequence[str] | None = "07c81d0d70ba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create durable Knowledge Base document upload operations."""

    op.create_table(
        "knowledge_document_upload_operations",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("knowledge_base_id", sa.UUID(), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("document_id", sa.UUID(), nullable=True),
        sa.Column("version_id", sa.UUID(), nullable=True),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("source_file_sha256", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'prepared'"),
            nullable=False,
        ),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=128), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleaned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN "
            "('prepared', 'stored', 'completed', 'cleanup_pending', 'cleaned')",
            name=op.f("ck_knowledge_document_upload_operations_status_valid"),
        ),
        sa.CheckConstraint(
            "size_bytes > 0",
            name=op.f("ck_knowledge_document_upload_operations_size_bytes_positive"),
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name=op.f(
                "ck_knowledge_document_upload_operations_attempt_count_non_negative"
            ),
        ),
        sa.CheckConstraint(
            "source_file_sha256 IS NULL OR source_file_sha256 ~ '^[a-f0-9]{64}$'",
            name=op.f(
                "ck_knowledge_document_upload_operations_source_file_sha256_format"
            ),
        ),
        sa.CheckConstraint(
            "(status NOT IN ('stored', 'completed')) OR source_file_sha256 IS NOT NULL",
            name=op.f(
                "ck_knowledge_document_upload_operations_stored_operation_requires_checksum"
            ),
        ),
        sa.CheckConstraint(
            "(document_id IS NULL AND version_id IS NULL) OR "
            "(document_id IS NOT NULL AND version_id IS NOT NULL)",
            name=op.f(
                "ck_knowledge_document_upload_operations_document_version_reference_pair"
            ),
        ),
        sa.CheckConstraint(
            "(status != 'completed') OR "
            "(document_id IS NOT NULL AND version_id IS NOT NULL)",
            name=op.f(
                "ck_knowledge_document_upload_operations_completed_operation_requires_references"
            ),
        ),
        sa.CheckConstraint(
            "(status != 'completed') OR completed_at IS NOT NULL",
            name=op.f(
                "ck_knowledge_document_upload_operations_completed_status_requires_timestamp"
            ),
        ),
        sa.CheckConstraint(
            "(status != 'cleaned') OR cleaned_at IS NOT NULL",
            name=op.f(
                "ck_knowledge_document_upload_operations_cleaned_status_requires_timestamp"
            ),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f(
                "fk_knowledge_document_upload_operations_workspace_id_workspaces"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_knowledge_document_upload_operations_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "knowledge_base_id"],
            ["knowledge_bases.workspace_id", "knowledge_bases.id"],
            name="fk_kdoc_upload_ops_workspace_kb",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["knowledge_documents.workspace_id", "knowledge_documents.id"],
            name="fk_kdoc_upload_ops_workspace_document",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "document_id", "version_id"],
            [
                "knowledge_document_versions.workspace_id",
                "knowledge_document_versions.document_id",
                "knowledge_document_versions.id",
            ],
            name="fk_kdoc_upload_ops_workspace_document_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_knowledge_document_upload_operations"),
        ),
        sa.UniqueConstraint(
            "storage_key",
            name="uq_kdoc_upload_ops_storage_key",
        ),
    )

    op.create_index(
        "ix_kdoc_upload_ops_status_retry",
        "knowledge_document_upload_operations",
        ["status", "next_attempt_at", "created_at"],
        unique=False,
    )

    op.create_index(
        "ix_kdoc_upload_ops_workspace_created",
        "knowledge_document_upload_operations",
        ["workspace_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Remove durable Knowledge Base document upload operations."""

    op.drop_index(
        "ix_kdoc_upload_ops_workspace_created",
        table_name="knowledge_document_upload_operations",
    )

    op.drop_index(
        "ix_kdoc_upload_ops_status_retry",
        table_name="knowledge_document_upload_operations",
    )

    op.drop_table("knowledge_document_upload_operations")
