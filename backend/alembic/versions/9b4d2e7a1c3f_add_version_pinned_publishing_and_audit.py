"""Add version-pinned publishing and durable publication audit events.

Revision ID: 9b4d2e7a1c3f
Revises: 8a3c1f4e9b2d
Create Date: 2026-12-25 08:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "9b4d2e7a1c3f"
down_revision: str | Sequence[str] | None = "8a3c1f4e9b2d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add published_version_id, revision, constraints, and publication audit table."""
    bind = op.get_bind()

    # 1. Preflight check: fail closed if any PUBLISHED document has an invalid/non-indexed current version.
    exceptional_rows = (
        bind.execute(
            sa.text(
                """
            SELECT kd.id
            FROM knowledge_documents AS kd
            LEFT JOIN knowledge_document_versions AS kdv
              ON kdv.workspace_id = kd.workspace_id
             AND kdv.document_id = kd.id
             AND kdv.id = kd.current_version_id
            WHERE kd.status = 'published'
              AND (
                kd.current_version_id IS NULL
                OR kdv.id IS NULL
                OR kdv.processing_status != 'indexed'
              )
            ORDER BY kd.id
            """
            )
        )
        .scalars()
        .all()
    )

    if exceptional_rows:
        ids_preview = ", ".join(str(row_id) for row_id in exceptional_rows[:20])
        raise RuntimeError(
            f"Preflight failed: {len(exceptional_rows)} PUBLISHED document(s) lack a valid "
            f"INDEXED current_version_id. Affected document IDs: {ids_preview}"
        )

    # 2. Add new columns to knowledge_documents.
    op.add_column(
        "knowledge_documents",
        sa.Column("published_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column(
            "published_by_user_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.add_column(
        "knowledge_documents",
        sa.Column(
            "revision",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )

    # 3. Backfill published_version_id = current_version_id for valid PUBLISHED documents.
    # published_at and published_by_user_id intentionally remain NULL.
    op.execute(
        sa.text(
            """
            UPDATE knowledge_documents
            SET published_version_id = current_version_id
            WHERE status = 'published'
              AND current_version_id IS NOT NULL
            """
        )
    )

    # 4. Add foreign keys and check constraints.
    op.create_foreign_key(
        "fk_knowledge_documents_published_by_user_id",
        "knowledge_documents",
        "users",
        ["published_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_knowledge_documents_published_version",
        "knowledge_documents",
        "knowledge_document_versions",
        ["workspace_id", "id", "published_version_id"],
        ["workspace_id", "document_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "published_version_consistency",
        "knowledge_documents",
        "(status = 'published' AND published_version_id IS NOT NULL) "
        "OR (status != 'published' AND published_version_id IS NULL)",
    )
    op.create_check_constraint(
        "revision_positive",
        "knowledge_documents",
        "revision >= 1",
    )

    # 5. Create durable append-only publication audit table.
    op.create_table(
        "knowledge_document_publication_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_base_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("previous_status", sa.String(length=32), nullable=False),
        sa.Column("new_status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "event_type IN ('published', 'unpublished', 'archived', 'returned_to_draft')",
            name="ck_kdoc_pub_events_event_type",
        ),
        sa.CheckConstraint(
            "previous_status IN ('draft', 'under_review', 'published', 'archived')",
            name="ck_kdoc_pub_events_previous_status",
        ),
        sa.CheckConstraint(
            "new_status IN ('draft', 'under_review', 'published', 'archived')",
            name="ck_kdoc_pub_events_new_status",
        ),
    )
    op.create_index(
        "ix_kdoc_pub_events_ws_doc_created",
        "knowledge_document_publication_events",
        ["workspace_id", "document_id", "created_at"],
    )

    # 6. Database-level append-only protection against accidental UPDATE/DELETE.
    op.execute(
        sa.text(
            """
            CREATE OR REPLACE FUNCTION fn_prevent_kdoc_pub_event_mutation()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RAISE EXCEPTION 'knowledge_document_publication_events is append-only';
            END;
            $$;
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TRIGGER trg_kdoc_pub_events_append_only
            BEFORE UPDATE OR DELETE ON knowledge_document_publication_events
            FOR EACH ROW
            EXECUTE FUNCTION fn_prevent_kdoc_pub_event_mutation();
            """
        )
    )


def downgrade() -> None:
    """Remove publication audit table, trigger, constraints, and columns."""
    op.execute(
        sa.text(
            "DROP TRIGGER IF EXISTS trg_kdoc_pub_events_append_only "
            "ON knowledge_document_publication_events;"
        )
    )
    op.execute(sa.text("DROP FUNCTION IF EXISTS fn_prevent_kdoc_pub_event_mutation();"))
    op.drop_index(
        "ix_kdoc_pub_events_ws_doc_created",
        table_name="knowledge_document_publication_events",
    )
    op.drop_table("knowledge_document_publication_events")

    # Remove both the incorrectly prefixed names from the first
    # deployment and the correctly generated names from future upgrades.
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE constraint_name text;
            BEGIN
                FOR constraint_name IN
                    SELECT conname
                    FROM pg_constraint
                    WHERE conrelid = 'public.knowledge_documents'::regclass
                      AND contype = 'c'
                      AND conname IN (
                          'ck_knowledge_documents_published_version_consistency',
                          'ck_knowledge_documents_revision_positive',
                          'ck_knowledge_documents_ck_knowledge_documents_published_5725',
                          'ck_knowledge_documents_ck_knowledge_documents_revision_positive'
                      )
                LOOP
                    EXECUTE format(
                        'ALTER TABLE public.knowledge_documents DROP CONSTRAINT %I',
                        constraint_name
                    );
                END LOOP;
            END;
            $$;
            """
        )
    )

    op.drop_constraint(
        "fk_knowledge_documents_published_version",
        "knowledge_documents",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_knowledge_documents_published_by_user_id",
        "knowledge_documents",
        type_="foreignkey",
    )
    op.drop_column("knowledge_documents", "revision")
    op.drop_column("knowledge_documents", "published_by_user_id")
    op.drop_column("knowledge_documents", "published_at")
    op.drop_column("knowledge_documents", "published_version_id")
