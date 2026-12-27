"""revoke publication audit event mutation privileges

Revision ID: c3e8a1b4d9f2
Revises: 9b4d2e7a1c3f
Create Date: 2026-12-26 19:08:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3e8a1b4d9f2"
down_revision: str | Sequence[str] | None = "9b4d2e7a1c3f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Remove mutation privileges from the application publication-audit role."""

    op.execute(
        """
        REVOKE UPDATE, DELETE, TRUNCATE
        ON TABLE public.knowledge_document_publication_events
        FROM supportflow_app
        """
    )


def downgrade() -> None:
    """Restore the original UPDATE and DELETE privileges."""

    op.execute(
        """
        GRANT UPDATE, DELETE
        ON TABLE public.knowledge_document_publication_events
        TO supportflow_app
        """
    )
