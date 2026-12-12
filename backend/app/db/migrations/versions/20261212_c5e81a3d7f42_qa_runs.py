"""qa_runs for grounded Q&A (M6 PR 6.1)

Revision ID: c5e81a3d7f42
Revises: b7d2f9a41c06
Create Date: 2026-12-12

New table only. The status list is a literal copy of models.QA_STATUSES.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e81a3d7f42"
down_revision: str | Sequence[str] | None = "b7d2f9a41c06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UTC_DT = sa.DateTime()
STATUSES = (
    "queued",
    "answering",
    "answered",
    "partially_supported",
    "insufficient_evidence",
    "conflicting_evidence",
    "model_unavailable",
    "failed",
)


def upgrade() -> None:
    op.create_table(
        "qa_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("k", sa.Integer(), nullable=False),
        sa.Column("document_filter", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("document_refs", sa.JSON(none_as_null=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("passages", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("answer", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", UTC_DT, nullable=False),
        sa.Column("started_at", UTC_DT, nullable=True),
        sa.Column("finished_at", UTC_DT, nullable=True),
        sa.CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in STATUSES) + ")",
            name=op.f("ck_qa_runs_status_known"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qa_runs")),
    )
    with op.batch_alter_table("qa_runs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_qa_runs_status"), ["status"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("qa_runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_qa_runs_status"))
    op.drop_table("qa_runs")
