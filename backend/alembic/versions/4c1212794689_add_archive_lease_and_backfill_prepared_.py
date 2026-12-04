"""add archive lease and backfill prepared events

Revision ID: 4c1212794689
Revises: c48a927cce68
Create Date: 2026-12-04 14:22:24.963244

Legacy archive-key compatibility note:
    Existing ``archive_key`` values (including legacy nested keys such as
    ``knowledge-upload-archives/v1/<batch_id>/records.jsonl``) are intentionally
    preserved untouched by this migration. Rewriting keys in-place without
    storage inspection could orphan or misidentify written artifacts; instead,
    legacy keys fail closed under strict LocalStorage validation until reviewed.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4c1212794689"
down_revision: str | Sequence[str] | None = "c48a927cce68"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add archive lease columns/constraints/index and backfill prepared events."""
    op.add_column(
        "knowledge_document_upload_archive_batches",
        sa.Column("archive_lease_token", sa.UUID(), nullable=True),
    )
    op.add_column(
        "knowledge_document_upload_archive_batches",
        sa.Column(
            "archive_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_archive_batches_archive_lease_pair"),
        "knowledge_document_upload_archive_batches",
        "(archive_lease_token IS NULL) = (archive_lease_expires_at IS NULL)",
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

    op.execute(
        """
        INSERT INTO knowledge_document_upload_archive_events (
            batch_id,
            operation_id,
            actor_user_id,
            event_type,
            details,
            created_at
        )
        SELECT
            b.id,
            NULL,
            b.created_by_user_id,
            'batch_prepared',
            jsonb_build_object(
                'archive_key', b.archive_key,
                'format_version', b.format_version,
                'item_count', b.item_count,
                'completed_item_count', b.completed_item_count,
                'cleaned_item_count', b.cleaned_item_count,
                'backfilled', true
            ),
            b.created_at
        FROM knowledge_document_upload_archive_batches AS b
        WHERE NOT EXISTS (
            SELECT 1
            FROM knowledge_document_upload_archive_events AS e
            WHERE e.batch_id = b.id
              AND e.event_type = 'batch_prepared'
        );
        """
    )


def downgrade() -> None:
    """Remove archive lease index, constraint, and columns."""
    op.drop_index(
        "ix_kdoc_upload_archive_batches_claim",
        table_name="knowledge_document_upload_archive_batches",
        postgresql_where=sa.text(
            "status IN ('prepared', 'archive_written', 'verified')"
        ),
    )
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_archive_batches_archive_lease_pair"),
        "knowledge_document_upload_archive_batches",
        type_="check",
    )
    op.drop_column(
        "knowledge_document_upload_archive_batches",
        "archive_lease_expires_at",
    )
    op.drop_column(
        "knowledge_document_upload_archive_batches",
        "archive_lease_token",
    )
