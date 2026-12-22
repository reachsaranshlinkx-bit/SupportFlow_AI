"""add operator management permission

Revision ID: 77557ca9ba20
Revises: bbdce7e96984
Create Date: 2026-12-12 11:48:25.617321

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "77557ca9ba20"
down_revision: str | Sequence[str] | None = "bbdce7e96984"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_platform_operator_grants_permission_valid"),
        "platform_operator_grants",
        type_="check",
    )

    op.create_check_constraint(
        op.f("ck_platform_operator_grants_permission_valid"),
        "platform_operator_grants",
        "permission IN "
        "('knowledge_archive:purge_preview', "
        "'knowledge_archive:purge_execute', "
        "'knowledge_archive:purge_approve', "
        "'platform:operators_manage')",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM platform_operator_grants
                WHERE permission = 'platform:operators_manage'
            ) THEN
                RAISE EXCEPTION
                    'Cannot downgrade while operator-management grants exist';
            END IF;
        END
        $$;
        """
    )

    op.drop_constraint(
        op.f("ck_platform_operator_grants_permission_valid"),
        "platform_operator_grants",
        type_="check",
    )

    op.create_check_constraint(
        op.f("ck_platform_operator_grants_permission_valid"),
        "platform_operator_grants",
        "permission IN "
        "('knowledge_archive:purge_preview', "
        "'knowledge_archive:purge_execute', "
        "'knowledge_archive:purge_approve')",
    )
