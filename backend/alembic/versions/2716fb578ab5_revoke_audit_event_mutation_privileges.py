"""revoke audit event mutation privileges

Revision ID: 2716fb578ab5
Revises: 77557ca9ba20
Create Date: 2026-12-14 12:50:09.323502

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2716fb578ab5"
down_revision: str | Sequence[str] | None = "77557ca9ba20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Remove mutation privileges from the application audit-table role."""

    op.execute(
        """
        REVOKE UPDATE, DELETE, TRUNCATE
        ON TABLE public.platform_operator_audit_events
        FROM supportflow_app
        """
    )


def downgrade() -> None:
    """Restore the original UPDATE and DELETE privileges."""

    op.execute(
        """
        GRANT UPDATE, DELETE
        ON TABLE public.platform_operator_audit_events
        TO supportflow_app
        """
    )
