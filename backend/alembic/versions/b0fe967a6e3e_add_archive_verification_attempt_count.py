"""add archive verification attempt count

Revision ID: b0fe967a6e3e
Revises: abb01aadac8e
Create Date: 2026-12-04 17:05:08.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b0fe967a6e3e"
down_revision: str | Sequence[str] | None = "abb01aadac8e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add verification_attempt_count column and non-negative check constraint."""
    op.add_column(
        "knowledge_document_upload_archive_batches",
        sa.Column(
            "verification_attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f(
            "ck_knowledge_document_upload_archive_batches_verification_attempt_count_non_negative"
        ),
        "knowledge_document_upload_archive_batches",
        "verification_attempt_count >= 0",
    )


def downgrade() -> None:
    """Remove verification_attempt_count constraint and column."""
    op.drop_constraint(
        op.f(
            "ck_knowledge_document_upload_archive_batches_verification_attempt_count_non_negative"
        ),
        "knowledge_document_upload_archive_batches",
        type_="check",
    )
    op.drop_column(
        "knowledge_document_upload_archive_batches",
        "verification_attempt_count",
    )
