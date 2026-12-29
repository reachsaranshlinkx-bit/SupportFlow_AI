"""add_archive_restore_completed_event_type

Revision ID: cf16c92fba45
Revises: b0fe967a6e3e
Create Date: 2026-12-07 10:43:29.177267

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "cf16c92fba45"
down_revision: str | Sequence[str] | None = "b0fe967a6e3e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow restore_completed in archive audit event_type check constraint."""
    op.drop_constraint(
        op.f("ck_knowledge_document_upload_archive_events_event_type_valid"),
        "knowledge_document_upload_archive_events",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_archive_events_event_type_valid"),
        "knowledge_document_upload_archive_events",
        "event_type IN ('batch_prepared', 'archive_written', 'archive_verified', "
        "'purge_started', 'purge_completed', 'restore_completed', "
        "'manual_review_required', 'batch_failed')",
    )


def downgrade() -> None:
    """Restore previous archive audit event_type check constraint."""
    bind = op.get_bind()
    existing_restore_events = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM knowledge_document_upload_archive_events "
            "WHERE event_type = 'restore_completed'"
        )
    ).scalar_one()
    if existing_restore_events > 0:
        raise RuntimeError(
            "Cannot downgrade migration cf16c92fba45: restore_completed audit "
            "events exist in knowledge_document_upload_archive_events."
        )

    op.drop_constraint(
        op.f("ck_knowledge_document_upload_archive_events_event_type_valid"),
        "knowledge_document_upload_archive_events",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_upload_archive_events_event_type_valid"),
        "knowledge_document_upload_archive_events",
        "event_type IN ('batch_prepared', 'archive_written', 'archive_verified', "
        "'purge_started', 'purge_completed', 'manual_review_required', 'batch_failed')",
    )
