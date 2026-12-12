"""chunk_embeddings for hybrid search (M5 PR 5.2)

Revision ID: b7d2f9a41c06
Revises: a1c4e8f20b57
Create Date: 2026-12-12

New table only. Vectors are filled by the worker when the embedding provider is enabled.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7d2f9a41c06"
down_revision: str | Sequence[str] | None = "a1c4e8f20b57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chunk_embeddings",
        sa.Column("chunk_id", sa.String(length=36), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint(
            "length(vector) = dim * 4", name=op.f("ck_chunk_embeddings_vector_size")
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunks.id"],
            name=op.f("fk_chunk_embeddings_chunk_id_chunks"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("chunk_id", "model", name=op.f("pk_chunk_embeddings")),
    )


def downgrade() -> None:
    op.drop_table("chunk_embeddings")
