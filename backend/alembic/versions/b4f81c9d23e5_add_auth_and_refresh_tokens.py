"""add_auth_and_refresh_tokens

Revision ID: b4f81c9d23e5
Revises: a6a859a6737c
Create Date: 2026-11-12 17:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b4f81c9d23e5'
down_revision: Union[str, Sequence[str], None] = 'a6a859a6737c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Deliberately unusable password hash for backfilling pre-existing user records
UNUSABLE_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=1$unusable_password_hash_placeholder"


def upgrade() -> None:
    """Upgrade schema to include auth credentials and refresh token storage."""
    # 1. Alter table users (backward-compatible three-step migration for existing data)
    # Step 1a: Add hashed_password as nullable
    op.add_column('users', sa.Column('hashed_password', sa.String(length=255), nullable=True))

    # Step 1b: Backfill existing users with unusable password hash
    users_table = sa.table('users', sa.column('hashed_password', sa.String))
    op.execute(
        users_table.update()
        .where(users_table.c.hashed_password.is_(None))
        .values(hashed_password=UNUSABLE_PASSWORD_HASH)
    )

    # Step 1c: Alter column to NOT NULL (now that all rows have non-null values)
    op.alter_column('users', 'hashed_password', nullable=False)

    # Step 1d: Add remaining user columns and check constraints
    op.add_column('users', sa.Column('is_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('users', sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f('ck_users_hashed_password_not_empty'),
        'users',
        'length(trim(hashed_password)) > 0',
    )

    # 2. Alter table workspace_memberships
    op.add_column('workspace_memberships', sa.Column('invited_by_id', sa.UUID(), nullable=True))
    op.create_foreign_key(
        op.f('fk_workspace_memberships_invited_by_id_users'),
        'workspace_memberships',
        'users',
        ['invited_by_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_index(
        'ix_workspace_memberships_invited_by_id',
        'workspace_memberships',
        ['invited_by_id'],
        unique=False,
    )

    # 3. Create table refresh_tokens
    op.create_table(
        'refresh_tokens',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('family_id', sa.UUID(), nullable=False),
        sa.Column('is_revoked', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('user_agent', sa.String(length=512), nullable=True),
        sa.Column('ip_address', sa.String(length=45), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('length(trim(token_hash)) = 64', name=op.f('ck_refresh_tokens_token_hash_length')),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_refresh_tokens_user_id_users'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_refresh_tokens')),
        sa.UniqueConstraint('token_hash', name=op.f('uq_refresh_tokens_token_hash')),
    )
    op.create_index('ix_refresh_tokens_family_id', 'refresh_tokens', ['family_id'], unique=False)
    op.create_index('ix_refresh_tokens_user_id', 'refresh_tokens', ['user_id'], unique=False)
    op.create_index(
        'ix_refresh_tokens_user_id_active',
        'refresh_tokens',
        ['user_id', 'is_revoked', 'expires_at'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema reverting auth additions."""
    # 1. Drop refresh_tokens table and indexes
    op.drop_index('ix_refresh_tokens_user_id_active', table_name='refresh_tokens')
    op.drop_index('ix_refresh_tokens_user_id', table_name='refresh_tokens')
    op.drop_index('ix_refresh_tokens_family_id', table_name='refresh_tokens')
    op.drop_table('refresh_tokens')

    # 2. Revert workspace_memberships alterations
    op.drop_index('ix_workspace_memberships_invited_by_id', table_name='workspace_memberships')
    op.drop_constraint(op.f('fk_workspace_memberships_invited_by_id_users'), 'workspace_memberships', type_='foreignkey')
    op.drop_column('workspace_memberships', 'invited_by_id')

    # 3. Revert users alterations
    op.drop_constraint(op.f('ck_users_hashed_password_not_empty'), 'users', type_='check')
    op.drop_column('users', 'last_login_at')
    op.drop_column('users', 'is_verified')
    op.drop_column('users', 'hashed_password')
