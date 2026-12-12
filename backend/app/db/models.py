"""Relational schema (docs/SPEC.md §5.1). Alembic owns the DDL; never call create_all.

Integrity rules enforced by the database itself, not just application code:
- foreign keys are RESTRICT (nothing cascades silently);
- status columns are CHECK-constrained to their vocabularies;
- an ``extracted`` field must reference evidence, and an ``invalid`` field has no value.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Dialect,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.enums import (
    BlockSource,
    BlockType,
    ExtractionRunStatus,
    FieldStatus,
    OcrStatus,
    ReviewStatus,
    RunStatus,
    TextSource,
    ValidationStatus,
)

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UTCDateTime(TypeDecorator[datetime]):
    """SQLite drops tzinfo; store UTC and hand back aware datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def _enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
    )


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


JSONValue = JSON(none_as_null=True)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    display_name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, onupdate=_now)

    __table_args__ = (Index(None, "created_at"),)


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="RESTRICT"))
    version_number: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(10))
    detected_mime: Mapped[str] = mapped_column(String(100))
    client_mime: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    storage_key: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    __table_args__ = (
        UniqueConstraint("document_id", "version_number"),
        CheckConstraint("version_number >= 1", name="version_positive"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("length(sha256) = 64", name="sha256_length"),
    )


# M4-PLAN §8: the inferred page/document language (rule saarthi-lang-agg/1). NULL on rows
# from before M4. The migration holds a literal copy of this SQL.
INFERENCE_CHECKS: dict[str, str] = {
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


class ProcessingRun(Base):
    __tablename__ = "processing_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_version_id: Mapped[str] = mapped_column(
        ForeignKey("document_versions.id", ondelete="RESTRICT")
    )
    run_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[RunStatus] = mapped_column(_enum(RunStatus, "run_status"), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    pipeline_version: Mapped[str] = mapped_column(String(32))
    components: Mapped[dict[str, Any]] = mapped_column(JSONValue, default=dict)
    page_count: Mapped[int | None] = mapped_column(Integer)
    primary_language: Mapped[str | None] = mapped_column(String(8))
    languages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONValue)
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    inferred_language: Mapped[str | None] = mapped_column(String(8), index=True)
    language_inference: Mapped[dict[str, Any] | None] = mapped_column(JSONValue)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONValue, default=list)
    stage_timings_ms: Mapped[dict[str, float]] = mapped_column(JSONValue, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    __table_args__ = (
        UniqueConstraint("document_version_id", "run_number"),
        CheckConstraint("run_number >= 1", name="run_number_positive"),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts", name="attempts_bounded"),
        *(CheckConstraint(sql, name=name) for name, sql in INFERENCE_CHECKS.items()),
    )


class Page(Base):
    __tablename__ = "pages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(ForeignKey("processing_runs.id", ondelete="RESTRICT"))
    page_number: Mapped[int] = mapped_column(Integer)
    width: Mapped[float | None] = mapped_column(Float)
    height: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(8))
    text_source: Mapped[TextSource] = mapped_column(_enum(TextSource, "text_source"))
    ocr_status: Mapped[OcrStatus] = mapped_column(_enum(OcrStatus, "ocr_status"))
    native_text_quality: Mapped[float | None] = mapped_column(Float)
    primary_language: Mapped[str | None] = mapped_column(String(8))
    languages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONValue)
    inferred_language: Mapped[str | None] = mapped_column(String(8))
    language_inference: Mapped[dict[str, Any] | None] = mapped_column(JSONValue)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONValue, default=list)

    __table_args__ = (
        UniqueConstraint("run_id", "page_number"),
        CheckConstraint("page_number >= 1", name="page_number_positive"),
        *(CheckConstraint(sql, name=name) for name, sql in INFERENCE_CHECKS.items()),
    )


def _language_checks() -> dict[str, str]:
    """M3-PLAN §5.8 CHECKs 1-7 on blocks. The migration holds a literal copy of this SQL
    (tests/test_migrations.py compares them). Sums are rounded to 4 dp, like the shares,
    so 0.1 + 0.2 + 0.7 counts as exactly 1."""
    share = [f"json_extract(languages, '$[{i}].share')" for i in range(5)]
    total = "round(" + " + ".join(f"coalesce({s}, 0)" for s in share) + ", 4)"
    entries = []
    for i in range(5):
        entry = (
            f"json_type(languages, '$[{i}].code') = 'text'"
            f" AND json_type(languages, '$[{i}].share') IN ('integer', 'real')"
            f" AND {share[i]} BETWEEN 0 AND 1"
        )
        if i < 4:
            entry += f" AND coalesce({share[i + 1]}, 0) <= {share[i]}"
        entries.append(f"(json_type(languages, '$[{i}]') IS NULL OR ({entry}))")
    return {
        "lang_both_or_neither": "(languages IS NULL) = (language_uncertain IS NULL)",
        "lang_uncertain_is_und": (
            "language_uncertain IS NULL"
            " OR (language IS NOT NULL AND language_uncertain = (language = 'und'))"
        ),
        "lang_array": (
            "languages IS NULL OR (json_valid(languages) AND json_type(languages) = 'array'"
            " AND json_array_length(languages) <= 5)"
        ),
        "lang_is_mixed": f"languages IS NULL OR is_mixed = (coalesce({share[1]}, 0) >= 0.2)",
        "lang_shares": "languages IS NULL OR (" + " AND ".join(entries) + ")",
        "lang_sum": f"languages IS NULL OR {total} <= 1",
        "lang_label": (
            f"languages IS NULL OR language = CASE WHEN {total} >= 0.5"
            " THEN json_extract(languages, '$[0].code') ELSE 'und' END"
        ),
    }


LANGUAGE_CHECKS = _language_checks()


class Block(Base):
    __tablename__ = "blocks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id", ondelete="RESTRICT"))
    run_id: Mapped[str] = mapped_column(
        ForeignKey("processing_runs.id", ondelete="RESTRICT"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    block_type: Mapped[BlockType] = mapped_column(_enum(BlockType, "block_type"))
    original_text: Mapped[str] = mapped_column(Text)
    normalized_text: Mapped[str] = mapped_column(Text)
    bbox: Mapped[list[float] | None] = mapped_column(JSONValue)
    source_location: Mapped[dict[str, Any]] = mapped_column(JSONValue, default=dict)
    extraction_method: Mapped[BlockSource] = mapped_column(_enum(BlockSource, "block_source"))
    confidence: Mapped[float | None] = mapped_column(Float)
    script: Mapped[str | None] = mapped_column(String(16))
    language: Mapped[str | None] = mapped_column(String(8))
    language_confidence: Mapped[float | None] = mapped_column(Float)
    is_mixed: Mapped[bool] = mapped_column(default=False)
    table_data: Mapped[list[list[str | None]] | None] = mapped_column(JSONValue)
    # M3: NULL on M2 rows (not evaluated); set together on M3 rows (M3-PLAN §5.8).
    languages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONValue)
    language_uncertain: Mapped[bool | None] = mapped_column()

    __table_args__ = (
        UniqueConstraint("page_id", "sequence"),
        CheckConstraint("confidence IS NULL OR confidence BETWEEN 0 AND 1", name="conf_unit"),
        CheckConstraint(
            "language_confidence IS NULL OR language_confidence BETWEEN 0 AND 1",
            name="lang_conf_unit",
        ),
        *(CheckConstraint(sql, name=name) for name, sql in LANGUAGE_CHECKS.items()),
    )


class Entity(Base):
    __tablename__ = "entities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(ForeignKey("processing_runs.id", ondelete="RESTRICT"))
    block_id: Mapped[str] = mapped_column(ForeignKey("blocks.id", ondelete="RESTRICT"))
    entity_type: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    normalized_value: Mapped[str | None] = mapped_column(Text)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(64))
    checksum_valid: Mapped[bool | None] = mapped_column()
    sensitive: Mapped[bool] = mapped_column(default=False)

    __table_args__ = (
        Index(None, "run_id", "entity_type"),
        CheckConstraint("char_start >= 0 AND char_end >= char_start", name="span_valid"),
    )


class ExtractionSchema(Base):
    __tablename__ = "extraction_schemas"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer)
    document_type: Mapped[str] = mapped_column(String(100))
    definition: Mapped[dict[str, Any]] = mapped_column(JSONValue)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    __table_args__ = (
        UniqueConstraint("name", "version"),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    processing_run_id: Mapped[str] = mapped_column(
        ForeignKey("processing_runs.id", ondelete="RESTRICT"), index=True
    )
    schema_id: Mapped[str] = mapped_column(ForeignKey("extraction_schemas.id", ondelete="RESTRICT"))
    provider: Mapped[str] = mapped_column(String(32))
    provider_version: Mapped[str] = mapped_column(String(100))
    status: Mapped[ExtractionRunStatus] = mapped_column(
        _enum(ExtractionRunStatus, "extraction_run_status"), index=True
    )
    validation_status: Mapped[ValidationStatus | None] = mapped_column(
        _enum(ValidationStatus, "validation_status")
    )
    validated_output: Mapped[dict[str, Any] | None] = mapped_column(JSONValue)
    raw_output: Mapped[dict[str, Any] | None] = mapped_column(JSONValue)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# Literal copy in migration 20261209_3b7e9c1d5a28 (migrations never import app code).
REVIEW_CHECKS: dict[str, str] = {
    "unresolved_has_no_value": "status NOT IN ('ambiguous', 'missing') OR value IS NULL",
    "reviewed_at_matches": "(review_status = 'unreviewed') = (reviewed_at IS NULL)",
}


class ExtractedField(Base):
    __tablename__ = "extracted_fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    extraction_run_id: Mapped[str] = mapped_column(
        ForeignKey("extraction_runs.id", ondelete="RESTRICT")
    )
    path: Mapped[str] = mapped_column(String(255))
    value: Mapped[Any | None] = mapped_column(JSONValue, nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[FieldStatus] = mapped_column(_enum(FieldStatus, "field_status"))
    method: Mapped[str] = mapped_column(String(100))
    confidence: Mapped[float | None] = mapped_column(Float)
    evidence_block_id: Mapped[str | None] = mapped_column(
        ForeignKey("blocks.id", ondelete="RESTRICT")
    )
    evidence_page: Mapped[int | None] = mapped_column(Integer)
    evidence_text: Mapped[str | None] = mapped_column(Text)
    evidence_start: Mapped[int | None] = mapped_column(Integer)
    evidence_end: Mapped[int | None] = mapped_column(Integer)
    validation_errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONValue, default=list)
    review_status: Mapped[ReviewStatus] = mapped_column(
        _enum(ReviewStatus, "review_status"), default=ReviewStatus.UNREVIEWED
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    __table_args__ = (
        UniqueConstraint("extraction_run_id", "path"),
        # FR-EXT-5: nothing is "extracted" without evidence from a real block.
        CheckConstraint(
            "status != 'extracted' OR (evidence_block_id IS NOT NULL "
            "AND evidence_start IS NOT NULL AND evidence_end IS NOT NULL)",
            name="extracted_has_evidence",
        ),
        # FR-EXT-6: invalid values never enter the value column.
        CheckConstraint("status != 'invalid' OR value IS NULL", name="invalid_has_no_value"),
        # M4-PLAN §6: unresolved fields carry no value; a review is dated exactly when made.
        *(CheckConstraint(sql, name=name) for name, sql in REVIEW_CHECKS.items()),
        CheckConstraint(
            "evidence_start IS NULL OR (evidence_start >= 0 AND evidence_end >= evidence_start)",
            name="evidence_span_valid",
        ),
        CheckConstraint("confidence IS NULL OR confidence BETWEEN 0 AND 1", name="conf_unit"),
    )


# --- M5: retrieval index (docs/SECOND_HALF_PLAN.md) ----------------------------------------
# The FTS5 table ``chunks_fts`` (external content over ``chunks``) and its triggers are
# created by migration 20261212_a1c4e8f20b57; SQLAlchemy has no model for virtual tables.
FTS_TABLE_PREFIX = "chunks_fts"


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Alembic autogenerate filter: the FTS5 virtual table and its shadow tables are
    migration-owned DDL with no model, so they are not schema drift."""
    return not (type_ == "table" and (name or "").startswith(FTS_TABLE_PREFIX))


class Chunk(Base):
    """A passage of one page of one processing run; immutable once written."""

    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("processing_runs.id", ondelete="RESTRICT"), index=True
    )
    page_id: Mapped[str] = mapped_column(ForeignKey("pages.id", ondelete="RESTRICT"))
    page_number: Mapped[int] = mapped_column(Integer)
    sequence: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    # [{block_id, block_start, block_end, chunk_start}] (app/retrieval/chunker.py)
    spans: Mapped[list[dict[str, Any]]] = mapped_column(JSONValue)
    language: Mapped[str | None] = mapped_column(String(8))
    index_version: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    __table_args__ = (
        UniqueConstraint("run_id", "sequence"),
        CheckConstraint("page_number >= 1", name="page_number_positive"),
        CheckConstraint("length(text) > 0", name="text_not_empty"),
    )


class DocumentIndex(Base):
    """Which run of a document is indexed, by which chunker version. Search uses only
    chunks of this run at the current version, so a stale index is never used silently."""

    __tablename__ = "document_index"

    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), primary_key=True
    )
    run_id: Mapped[str] = mapped_column(ForeignKey("processing_runs.id", ondelete="RESTRICT"))
    index_version: Mapped[str] = mapped_column(String(32))
    chunk_count: Mapped[int] = mapped_column(Integer)
    indexed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    __table_args__ = (CheckConstraint("chunk_count >= 0", name="chunk_count_nonneg"),)


class ChunkEmbedding(Base):
    """Dense vector of one chunk (M5 hybrid search): float32 little-endian, L2-normalised."""

    __tablename__ = "chunk_embeddings"

    chunk_id: Mapped[str] = mapped_column(
        ForeignKey("chunks.id", ondelete="RESTRICT"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String(64), primary_key=True)
    dim: Mapped[int] = mapped_column(Integer)
    vector: Mapped[bytes] = mapped_column(LargeBinary)

    __table_args__ = (CheckConstraint("length(vector) = dim * 4", name="vector_size"),)


# Literal copy in the qa_runs migration (migrations never import app code).
QA_STATUSES = (
    "queued",
    "answering",
    "answered",
    "partially_supported",
    "insufficient_evidence",
    "conflicting_evidence",
    "model_unavailable",
    "failed",
)


class QaRun(Base):
    """One question (M6). ``passages`` is the retrieved evidence as shown to the model;
    ``answer`` holds only code-validated citations. ``document_refs`` lists every document
    the row mentions, so deleting a document can delete its Q&A rows."""

    __tablename__ = "qa_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    question: Mapped[str] = mapped_column(Text)
    k: Mapped[int] = mapped_column(Integer)
    document_filter: Mapped[list[str] | None] = mapped_column(JSONValue)
    document_refs: Mapped[list[str]] = mapped_column(JSONValue, default=list)
    status: Mapped[str] = mapped_column(String(32), index=True)
    model: Mapped[str | None] = mapped_column(String(100))
    passages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONValue)
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSONValue)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    __table_args__ = (
        CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in QA_STATUSES) + ")", name="status_known"
        ),
    )
