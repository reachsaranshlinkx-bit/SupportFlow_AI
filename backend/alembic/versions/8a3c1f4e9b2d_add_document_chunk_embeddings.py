"""add document chunk embeddings

Revision ID: 8a3c1f4e9b2d
Revises: 59e679fd085f
Create Date: 2026-12-23 18:50:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8a3c1f4e9b2d"
down_revision: str | Sequence[str] | None = "59e679fd085f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _require_vector_extension(bind: sa.Connection) -> None:
    """Verify the pgvector extension is already installed without modifying extensions."""
    has_vector = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
    ).scalar_one()
    if not has_vector:
        raise RuntimeError(
            "PostgreSQL 'vector' extension is not installed in the target database. "
            "Provision the extension before running this migration."
        )


def upgrade() -> None:
    """Upgrade schema with nullable chunk embeddings and partial HNSW index."""
    _require_vector_extension(op.get_bind())

    op.add_column(
        "document_chunks",
        sa.Column("embedding", Vector(1536), nullable=True),
    )
    op.add_column(
        "document_chunks",
        sa.Column("embedding_model", sa.String(length=128), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_document_chunks_embedding_metadata_paired"),
        "document_chunks",
        "(embedding IS NULL) = (embedding_model IS NULL)",
    )
    op.create_index(
        "ix_document_chunks_embedding_hnsw",
        "document_chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_where=sa.text("embedding IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema by removing only objects introduced by this migration."""
    op.drop_index(
        "ix_document_chunks_embedding_hnsw",
        table_name="document_chunks",
    )
    op.drop_constraint(
        op.f("ck_document_chunks_embedding_metadata_paired"),
        "document_chunks",
        type_="check",
    )
    op.drop_column("document_chunks", "embedding_model")
    op.drop_column("document_chunks", "embedding")
