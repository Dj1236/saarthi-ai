from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.config import Settings
from app.db import migrate
from app.db.models import Base, include_name
from app.db.session import database_url

TABLES = {
    "documents",
    "document_versions",
    "processing_runs",
    "pages",
    "blocks",
    "entities",
    "extraction_schemas",
    "extraction_runs",
    "extracted_fields",
    "chunks",
    "document_index",
    "qa_runs",
}


def test_upgrade_downgrade_round_trip(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True)
    url = database_url(settings.data_dir)
    engine = create_engine(url)

    migrate.upgrade(url)
    assert set(inspect(engine).get_table_names()) >= TABLES

    migrate.downgrade(url, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}

    migrate.upgrade(url)
    assert set(inspect(engine).get_table_names()) >= TABLES
    engine.dispose()


def test_models_match_migrations(migrated: Settings) -> None:
    """Fails when a model changes without a migration (or vice versa)."""
    engine = create_engine(database_url(migrated.data_dir))
    with engine.connect() as conn:
        diff = compare_metadata(
            MigrationContext.configure(
                conn, opts={"compare_type": True, "include_name": include_name}
            ),
            Base.metadata,
        )
    engine.dispose()
    assert diff == []


def test_single_head() -> None:
    assert migrate.head_revision("sqlite://") is not None
