"""add archive retry scheduling

Revision ID: abb01aadac8e
Revises: 4c1212794689
Create Date: 2026-12-04 15:50:13.304485

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "abb01aadac8e"
down_revision: str | Sequence[str] | None = "4c1212794689"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add next_attempt_at retry scheduling and update archive claiming index."""
    op.add_column(
        "knowledge_document_upload_archive_batches",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_archive_batches_manual_review_has_no_retry"),
        "knowledge_document_upload_archive_batches",
        "(status != 'manual_review') OR next_attempt_at IS NULL",
    )
    op.drop_index(
        "ix_kdoc_upload_archive_batches_claim",
        table_name="knowledge_document_upload_archive_batches",
        postgresql_where=sa.text(
            "status IN ('prepared', 'archive_written', 'verified')"
        ),
    )
    op.create_index(
        "ix_kdoc_upload_archive_batches_claim",
        "knowledge_document_upload_archive_batches",
        ["status", "archive_lease_expires_at", "next_attempt_at", "created_at"],
        unique=False,
        postgresql_where=sa.text(
            "status IN ('prepared', 'archive_written', 'verified')"
        ),
    )


def downgrade() -> None:
    """Revert next_attempt_at retry scheduling and restore claiming index."""
    op.drop_index(
        "ix_kdoc_upload_archive_batches_claim",
        table_name="knowledge_document_upload_archive_batches",
        postgresql_where=sa.text(
            "status IN ('prepared', 'archive_written', 'verified')"
        ),
    )
    op.create_index(
        "ix_kdoc_upload_archive_batches_claim",
        "knowledge_document_upload_archive_batches",
        ["status", "archive_lease_expires_at", "created_at"],
        unique=False,
        postgresql_where=sa.text(
            "status IN ('prepared', 'archive_written', 'verified')"
        ),
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_archive_batches_manual_review_has_no_retry"),
        "knowledge_document_upload_archive_batches",
        type_="check",
    )
    op.drop_column(
        "knowledge_document_upload_archive_batches",
        "next_attempt_at",
    )
