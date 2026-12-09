"""pages, processing_runs: inferred language columns and consistency CHECKs (M4 PR 4.2)

Revision ID: 8d4f2a6b1c93
Revises: 5c1e7a9d2b40
Create Date: 2026-12-09

docs/M4-PLAN.md §6, §8. Rows from before M4 keep NULL in both new columns: no backfill.
SQLite cannot add CHECK constraints in place, so both tables are rebuilt in batch mode.
The CHECK SQL is a literal copy of ``app.db.models.INFERENCE_CHECKS`` (migrations never
import app code); tests/test_m4_pipeline.py asserts the two stay identical.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8d4f2a6b1c93"
down_revision: str | Sequence[str] | None = "5c1e7a9d2b40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKS: dict[str, str] = {
    "inf_both_or_neither": "(inferred_language IS NULL) = (language_inference IS NULL)",
    "inf_label": (
        "inferred_language IS NULL OR inferred_language IN ('en', 'hi', 'gu', 'mr', 'ne', 'und')"
    ),
    "inf_matches": (
        "language_inference IS NULL OR (json_valid(language_inference)"
        " AND json_extract(language_inference, '$.language') = inferred_language)"
    ),
    "inf_reason": (
        "language_inference IS NULL OR (inferred_language = 'und')"
        " = (json_type(language_inference, '$.reason') = 'text')"
    ),
}
TABLES = ("pages", "processing_runs")


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table, recreate="always") as batch:
            batch.add_column(sa.Column("inferred_language", sa.String(length=8), nullable=True))
            batch.add_column(
                sa.Column("language_inference", sa.JSON(none_as_null=True), nullable=True)
            )
            for name, sql in CHECKS.items():
                batch.create_check_constraint(op.f(f"ck_{table}_{name}"), sql)
            if table == "processing_runs":
                batch.create_index(
                    op.f("ix_processing_runs_inferred_language"), ["inferred_language"]
                )


def downgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table, recreate="always") as batch:
            if table == "processing_runs":
                batch.drop_index(op.f("ix_processing_runs_inferred_language"))
            for name in CHECKS:
                batch.drop_constraint(op.f(f"ck_{table}_{name}"), type_="check")
            batch.drop_column("language_inference")
            batch.drop_column("inferred_language")
