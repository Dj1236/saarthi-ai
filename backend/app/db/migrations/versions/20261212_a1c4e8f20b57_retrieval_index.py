"""chunks, document_index and the chunks_fts FTS5 index (M5 PR 5.1)

Revision ID: a1c4e8f20b57
Revises: 3b7e9c1d5a28
Create Date: 2026-12-12

docs/SECOND_HALF_PLAN.md M5. New tables only; no first-half table changes. Existing
documents get no chunks here (migrations never import app code): the app indexes them at
startup (app/services/index.py::index_pending).

``chunks_fts`` is an external-content FTS5 table over ``chunks.text``. Chunks are never
updated, so insert and delete triggers keep it exact. ``unicode61 remove_diacritics 0``
keeps matras, nukta and virama in the token (only Latin diacritics would be affected).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c4e8f20b57"
down_revision: str | Sequence[str] | None = "3b7e9c1d5a28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UTC_DT = sa.DateTime()


def upgrade() -> None:
    op.create_table(
        "chunks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("page_id", sa.String(length=36), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("spans", sa.JSON(none_as_null=True), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("index_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", UTC_DT, nullable=False),
        sa.CheckConstraint("page_number >= 1", name=op.f("ck_chunks_page_number_positive")),
        sa.CheckConstraint("length(text) > 0", name=op.f("ck_chunks_text_not_empty")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_chunks_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["page_id"], ["pages.id"], name=op.f("fk_chunks_page_id_pages"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["processing_runs.id"],
            name=op.f("fk_chunks_run_id_processing_runs"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
        sa.UniqueConstraint("run_id", "sequence", name=op.f("uq_chunks_run_id_sequence")),
    )
    op.create_index(op.f("ix_chunks_document_id"), "chunks", ["document_id"])
    op.create_index(op.f("ix_chunks_run_id"), "chunks", ["run_id"])
    op.create_table(
        "document_index",
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("index_version", sa.String(length=32), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("indexed_at", UTC_DT, nullable=False),
        sa.CheckConstraint("chunk_count >= 0", name=op.f("ck_document_index_chunk_count_nonneg")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_index_document_id_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["processing_runs.id"],
            name=op.f("fk_document_index_run_id_processing_runs"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("document_id", name=op.f("pk_document_index")),
    )
    op.execute(
        "CREATE VIRTUAL TABLE chunks_fts USING fts5("
        "text, content='chunks', content_rowid='rowid',"
        " tokenize='unicode61 remove_diacritics 0')"
    )
    op.execute(
        "CREATE TRIGGER chunks_fts_ai AFTER INSERT ON chunks BEGIN"
        " INSERT INTO chunks_fts(rowid, text) VALUES (new.rowid, new.text); END"
    )
    op.execute(
        "CREATE TRIGGER chunks_fts_ad AFTER DELETE ON chunks BEGIN"
        " INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.rowid, old.text);"
        " END"
    )
    op.execute(
        "CREATE TRIGGER chunks_no_update BEFORE UPDATE ON chunks BEGIN"
        " SELECT RAISE(ABORT, 'chunks are immutable'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER chunks_no_update")
    op.execute("DROP TRIGGER chunks_fts_ad")
    op.execute("DROP TRIGGER chunks_fts_ai")
    op.execute("DROP TABLE chunks_fts")
    op.drop_table("document_index")
    op.drop_index(op.f("ix_chunks_run_id"), table_name="chunks")
    op.drop_index(op.f("ix_chunks_document_id"), table_name="chunks")
    op.drop_table("chunks")
