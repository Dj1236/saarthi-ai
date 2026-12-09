"""extracted_fields: nullable value; unresolved fields have none; review dates match (M4 PR 4.3)

Revision ID: 3b7e9c1d5a28
Revises: 8d4f2a6b1c93
Create Date: 2026-12-09

docs/M4-PLAN.md §6. ``value`` was NOT NULL in M1, which contradicted the M1 CHECK
``invalid_has_no_value``: a missing, ambiguous or invalid field has no value, so the column
becomes nullable. The table is empty before M4 PR 4.3, so no data is changed.
SQLite cannot add CHECK constraints in place, so the table is rebuilt in batch mode.
The CHECK SQL is a literal copy of ``app.db.models.REVIEW_CHECKS``; tests/test_extraction.py
asserts the two stay identical.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3b7e9c1d5a28"
down_revision: str | Sequence[str] | None = "8d4f2a6b1c93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKS: dict[str, str] = {
    "unresolved_has_no_value": "status NOT IN ('ambiguous', 'missing') OR value IS NULL",
    "reviewed_at_matches": "(review_status = 'unreviewed') = (reviewed_at IS NULL)",
}


def upgrade() -> None:
    with op.batch_alter_table("extracted_fields", recreate="always") as batch:
        batch.alter_column("value", existing_type=sa.JSON(none_as_null=True), nullable=True)
        for name, sql in CHECKS.items():
            batch.create_check_constraint(op.f(f"ck_extracted_fields_{name}"), sql)


def downgrade() -> None:
    with op.batch_alter_table("extracted_fields", recreate="always") as batch:
        for name in CHECKS:
            batch.drop_constraint(op.f(f"ck_extracted_fields_{name}"), type_="check")
        batch.alter_column("value", existing_type=sa.JSON(none_as_null=True), nullable=False)
