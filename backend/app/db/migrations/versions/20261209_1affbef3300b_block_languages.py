"""blocks: per-block language shares, uncertainty flag and consistency CHECKs (M3 PR 3.3)

Revision ID: 1affbef3300b
Revises: ecff915bbd8b
Create Date: 2026-12-09

M3-PLAN §5.8. Existing (M2) rows keep NULL in both new columns: no backfill. SQLite cannot
add CHECK constraints in place, so the table is rebuilt in batch mode. The CHECK SQL is a
literal copy of ``app.db.models.LANGUAGE_CHECKS`` (migrations never import app code);
tests/test_migrations.py asserts the two stay identical.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1affbef3300b"
down_revision: str | Sequence[str] | None = "ecff915bbd8b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKS: dict[str, str] = {
    "lang_both_or_neither": ("(languages IS NULL) = (language_uncertain IS NULL)"),
    "lang_uncertain_is_und": (
        "language_uncertain IS NULL OR (language IS NOT NULL AND language_uncertain = (la"
        "nguage = 'und'))"
    ),
    "lang_array": (
        "languages IS NULL OR (json_valid(languages) AND json_type(languages) = 'array' A"
        "ND json_array_length(languages) <= 5)"
    ),
    "lang_is_mixed": (
        "languages IS NULL OR is_mixed = (coalesce(json_extract(languages, '$[1].share'),"
        " 0) >= 0.2)"
    ),
    "lang_shares": (
        "languages IS NULL OR ((json_type(languages, '$[0]') IS NULL OR (json_type(langua"
        "ges, '$[0].code') = 'text' AND json_type(languages, '$[0].share') IN ('integer',"
        " 'real') AND json_extract(languages, '$[0].share') BETWEEN 0 AND 1 AND coalesce("
        "json_extract(languages, '$[1].share'), 0) <= json_extract(languages, '$[0].share"
        "'))) AND (json_type(languages, '$[1]') IS NULL OR (json_type(languages, '$[1].co"
        "de') = 'text' AND json_type(languages, '$[1].share') IN ('integer', 'real') AND "
        "json_extract(languages, '$[1].share') BETWEEN 0 AND 1 AND coalesce(json_extract("
        "languages, '$[2].share'), 0) <= json_extract(languages, '$[1].share'))) AND (jso"
        "n_type(languages, '$[2]') IS NULL OR (json_type(languages, '$[2].code') = 'text'"
        " AND json_type(languages, '$[2].share') IN ('integer', 'real') AND json_extract("
        "languages, '$[2].share') BETWEEN 0 AND 1 AND coalesce(json_extract(languages, '$"
        "[3].share'), 0) <= json_extract(languages, '$[2].share'))) AND (json_type(langua"
        "ges, '$[3]') IS NULL OR (json_type(languages, '$[3].code') = 'text' AND json_typ"
        "e(languages, '$[3].share') IN ('integer', 'real') AND json_extract(languages, '$"
        "[3].share') BETWEEN 0 AND 1 AND coalesce(json_extract(languages, '$[4].share'), "
        "0) <= json_extract(languages, '$[3].share'))) AND (json_type(languages, '$[4]') "
        "IS NULL OR (json_type(languages, '$[4].code') = 'text' AND json_type(languages, "
        "'$[4].share') IN ('integer', 'real') AND json_extract(languages, '$[4].share') B"
        "ETWEEN 0 AND 1)))"
    ),
    "lang_sum": (
        "languages IS NULL OR round(coalesce(json_extract(languages, '$[0].share'), 0) + "
        "coalesce(json_extract(languages, '$[1].share'), 0) + coalesce(json_extract(langu"
        "ages, '$[2].share'), 0) + coalesce(json_extract(languages, '$[3].share'), 0) + c"
        "oalesce(json_extract(languages, '$[4].share'), 0), 4) <= 1"
    ),
    "lang_label": (
        "languages IS NULL OR language = CASE WHEN round(coalesce(json_extract(languages,"
        " '$[0].share'), 0) + coalesce(json_extract(languages, '$[1].share'), 0) + coales"
        "ce(json_extract(languages, '$[2].share'), 0) + coalesce(json_extract(languages, "
        "'$[3].share'), 0) + coalesce(json_extract(languages, '$[4].share'), 0), 4) >= 0."
        "5 THEN json_extract(languages, '$[0].code') ELSE 'und' END"
    ),
}


def upgrade() -> None:
    with op.batch_alter_table("blocks", recreate="always") as batch:
        batch.add_column(sa.Column("languages", sa.JSON(none_as_null=True), nullable=True))
        batch.add_column(sa.Column("language_uncertain", sa.Boolean(), nullable=True))
        for name, sql in CHECKS.items():
            batch.create_check_constraint(op.f(f"ck_blocks_{name}"), sql)


def downgrade() -> None:
    with op.batch_alter_table("blocks", recreate="always") as batch:
        for name in CHECKS:
            batch.drop_constraint(op.f(f"ck_blocks_{name}"), type_="check")
        batch.drop_column("language_uncertain")
        batch.drop_column("languages")
