"""Extraction-run use cases (SPEC FR-EXT, FR-UI-5; docs/M4-PLAN.md §5.3).

Start a run, load its job spec, persist the child's result after re-checking every
evidence span against the database, read it back with sensitive fields masked, and
record a human review. Field values and evidence text are never logged.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import literal_column, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    Block,
    ExtractedField,
    ExtractionRun,
    ExtractionSchema,
    Page,
    ProcessingRun,
)
from app.entities.patterns import mask_text
from app.enums import ExtractionRunStatus, FieldStatus, ReviewStatus, RunStatus, ValidationStatus
from app.errors import AppError
from app.extraction.engine import PROVIDER_VERSION, SourceBlock
from app.extraction.run import ExtractionSpec
from app.extraction.schema import FieldDef, SchemaDefinition
from app.orchestration.queue import now

READY = (RunStatus.COMPLETED, RunStatus.PARTIALLY_COMPLETED)
_UNRESOLVED = (FieldStatus.INVALID, FieldStatus.AMBIGUOUS, FieldStatus.MISSING)


class ExtractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_id: str
    provider: Literal["rule_based", "ollama"] = Field(
        default="rule_based",
        description="ollama is optional: only when the server enables it (M4-PLAN §5.4).",
    )


class ExtractionRunOut(BaseModel):
    id: str
    processing_run_id: str
    schema_id: str
    provider: str
    provider_version: str
    status: ExtractionRunStatus
    validation_status: ValidationStatus | None = Field(
        description="valid only when every required field is extracted (FR-EXT-7)."
    )
    attempts: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EvidenceOut(BaseModel):
    block_id: str
    page_number: int
    text: str = Field(description="Exactly normalized_text[start:end] of the block.")
    start: int
    end: int


class FieldOut(BaseModel):
    id: str
    path: str
    status: FieldStatus
    method: str
    value: Any = Field(description="null unless extracted, needs_review or partially_extracted.")
    raw_text: str | None
    confidence: float | None = Field(
        description="Always null for rule_based: it has no calibrated probability."
    )
    evidence: EvidenceOut | None = Field(description="null when the value is not grounded.")
    validation_errors: list[dict[str, Any]]
    candidates: list[dict[str, Any]] = Field(
        description="Competing candidates (ambiguous, invalid or several matches), with spans."
    )
    review_status: ReviewStatus
    reviewed_at: datetime | None
    sensitive: bool
    masked: bool


class ExtractionDetail(ExtractionRunOut):
    validated_output: dict[str, Any] | None = Field(
        description="Only extracted values; set only when the compiled schema accepts it."
    )
    fields: list[FieldOut]


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_status: ReviewStatus


# --- reads ---------------------------------------------------------------------------------


def _run_out(row: ExtractionRun) -> ExtractionRunOut:
    return ExtractionRunOut.model_validate(row, from_attributes=True)


def _get(session: Session, extraction_id: str) -> ExtractionRun:
    row = session.get(ExtractionRun, extraction_id)
    if row is None:
        raise AppError("not_found", "Extraction run not found.", 404)
    return row


def _processing_run(session: Session, run_id: str) -> ProcessingRun:
    run = session.get(ProcessingRun, run_id)
    if run is None:
        raise AppError("not_found", "Run not found.", 404)
    return run


def start_extraction(
    session: Session, settings: Settings, run_id: str, body: ExtractionRequest
) -> ExtractionRunOut:
    run = _processing_run(session, run_id)
    if body.provider == "ollama" and settings.llm_provider != "ollama":
        raise AppError(
            "provider_unavailable", "The local LLM provider is not enabled on this server.", 409
        )
    if session.get(ExtractionSchema, body.schema_id) is None:
        raise AppError("not_found", "Schema not found.", 404)
    if run.status not in READY:
        raise AppError(
            "run_not_ready", "Extraction needs a completed or partially completed run.", 409
        )
    # shortcut: no queue-size limit for extraction runs (each is one bounded child job);
    # add one if a client can flood the queue.
    row = ExtractionRun(
        processing_run_id=run_id,
        schema_id=body.schema_id,
        provider=body.provider,
        provider_version=(
            f"ollama/{settings.ollama_model}" if body.provider == "ollama" else PROVIDER_VERSION
        ),
        status=ExtractionRunStatus.QUEUED,
    )
    session.add(row)
    session.commit()
    return _run_out(row)


def list_extractions(session: Session, run_id: str) -> list[ExtractionRunOut]:
    _processing_run(session, run_id)
    rows = session.scalars(
        select(ExtractionRun)
        .where(ExtractionRun.processing_run_id == run_id)
        .order_by(ExtractionRun.created_at, ExtractionRun.id)
    )
    return [_run_out(r) for r in rows]


def _definition(session: Session, row: ExtractionRun) -> SchemaDefinition:
    schema = session.get_one(ExtractionSchema, row.schema_id)
    return SchemaDefinition.model_validate(schema.definition)


def _field_def(fields: list[FieldDef], path: str) -> list[FieldDef]:
    """The chain of field definitions a path runs through (array indexes ignored)."""
    chain: list[FieldDef] = []
    for name in path.replace("]", "").replace("[", ".").split("."):
        if name.isdigit() or not name:
            continue
        f = next((f for f in fields if f.name == name), None)
        if f is None:
            break
        chain.append(f)
        fields = f.fields or []
    return chain


def _mask(value: Any) -> Any:
    """Every scalar inside ``value`` replaced by its masked text."""
    if value is None:
        return None
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(v) for v in value]
    return mask_text(str(value))


def _mask_output(fields: list[FieldDef], data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    out: dict[str, Any] = {}
    for key, value in data.items():
        f = next((f for f in fields if f.name == key), None)
        if f is not None and f.sensitive:
            out[key] = _mask(value)
        elif f is not None and f.fields and isinstance(value, list):
            out[key] = [_mask_output(f.fields, v) for v in value]
        elif f is not None and f.fields:
            out[key] = _mask_output(f.fields, value)
        else:
            out[key] = value
    return out


def _field_out(
    row: ExtractedField,
    candidates: list[dict[str, Any]],
    definition: SchemaDefinition,
    reveal: bool,
) -> FieldOut:
    chain = _field_def(definition.fields, row.path)
    sensitive = any(f.sensitive for f in chain)
    hide = sensitive and not reveal
    value = _mask(row.value) if hide else row.value
    if not reveal and not hide and chain and isinstance(value, dict):
        # a partially_extracted object or row: its sensitive children are masked one by one
        value = _mask_output(chain[-1].fields or [], value)
    evidence = None
    if row.evidence_block_id is not None and row.evidence_start is not None:
        evidence = EvidenceOut(
            block_id=row.evidence_block_id,
            page_number=row.evidence_page or 0,
            text=mask_text(row.evidence_text or "") if hide else row.evidence_text or "",
            start=row.evidence_start,
            end=row.evidence_end if row.evidence_end is not None else row.evidence_start,
        )
    if hide:
        candidates = [
            c | ({"value": _mask(c["value"])} if "value" in c else {}) for c in candidates
        ]
    return FieldOut(
        id=row.id,
        path=row.path,
        status=row.status,
        method=row.method,
        value=value,
        raw_text=mask_text(row.raw_text) if hide and row.raw_text else row.raw_text,
        confidence=row.confidence,
        evidence=evidence,
        validation_errors=row.validation_errors,
        candidates=candidates,
        review_status=row.review_status,
        reviewed_at=row.reviewed_at,
        sensitive=sensitive,
        masked=hide,
    )


def get_extraction(session: Session, extraction_id: str, reveal: bool) -> ExtractionDetail:
    """Sensitive fields (``sensitive: true`` in the schema) are masked unless ``reveal``."""
    row = _get(session, extraction_id)
    definition = _definition(session, row)
    candidates = (row.raw_output or {}).get("candidates", {})
    fields = session.scalars(
        select(ExtractedField)
        .where(ExtractedField.extraction_run_id == extraction_id)
        .order_by(literal_column("extracted_fields.rowid"))  # insertion = schema order
    )
    output = row.validated_output
    if output is not None and not reveal:
        output = _mask_output(definition.fields, output)
    return ExtractionDetail(
        **_run_out(row).model_dump(),
        validated_output=output,
        fields=[_field_out(f, candidates.get(f.path, []), definition, reveal) for f in fields],
    )


def review_field(
    session: Session, extraction_id: str, field_id: str, body: ReviewRequest, reveal: bool
) -> FieldOut:
    """Accept or reject one field; values are never edited (M4-PLAN §5.3)."""
    row = _get(session, extraction_id)
    field = session.get(ExtractedField, field_id)
    if field is None or field.extraction_run_id != extraction_id:
        raise AppError("not_found", "Field not found.", 404)
    if body.review_status is ReviewStatus.ACCEPTED and field.evidence_block_id is None:
        raise AppError(
            "conflict", "A field without source evidence cannot be accepted; reject it.", 409
        )
    field.review_status = body.review_status
    field.reviewed_at = None if body.review_status is ReviewStatus.UNREVIEWED else now()
    session.commit()
    definition = _definition(session, row)
    candidates = (row.raw_output or {}).get("candidates", {}).get(field.path, [])
    return _field_out(field, candidates, definition, reveal)


# --- worker side ---------------------------------------------------------------------------


def load_spec(session: Session, row: ExtractionRun, settings: Settings) -> ExtractionSpec:
    """The job spec for the child: the stored schema and the run's normalised blocks."""
    blocks = session.execute(
        select(Block, Page.page_number)
        .join(Page, Block.page_id == Page.id)
        .where(Block.run_id == row.processing_run_id)
        .order_by(Page.page_number, Block.sequence)
    ).all()
    return ExtractionSpec(
        run_id=row.id,
        limits=settings.limits,
        provider=row.provider,
        ollama_url=settings.ollama_url if settings.llm_provider == "ollama" else None,
        ollama_model=settings.ollama_model if settings.llm_provider == "ollama" else None,
        definition=session.get_one(ExtractionSchema, row.schema_id).definition,
        blocks=tuple(
            SourceBlock(b.id, page, b.normalized_text, b.confidence, b.table_data, b.original_text)
            for b, page in blocks
        ),
    )


def _verified(row: dict[str, Any], blocks: dict[str, tuple[str, int]]) -> bool:
    """FR-EXT-5, checked again in the parent: the span exists and quotes the block exactly."""
    block = blocks.get(str(row.get("evidence_block_id")))
    start, end, text = row.get("evidence_start"), row.get("evidence_end"), row.get("evidence_text")
    if block is None or not isinstance(start, int) or not isinstance(end, int):
        return False
    normalized, page = block
    return (
        0 <= start <= end <= len(normalized)
        and normalized[start:end] == text
        and row.get("evidence_page") == page
    )


def persist_extraction(session: Session, row: ExtractionRun, data: dict[str, Any]) -> None:
    """Store the child's fields in the caller's transaction. A value whose evidence does
    not check out is never ``extracted``: it drops to ``needs_review`` with no evidence."""
    blocks = {
        b.id: (b.normalized_text, page)
        for b, page in session.execute(
            select(Block, Page.page_number)
            .join(Page, Block.page_id == Page.id)
            .where(Block.run_id == row.processing_run_id)
        ).all()
    }
    downgraded = False
    candidates: dict[str, list[dict[str, Any]]] = {}
    for item in data["fields"]:
        status = FieldStatus(item["status"])
        errors = list(item.get("validation_errors") or [])
        has_evidence = item.get("evidence_block_id") is not None
        if has_evidence and not _verified(item, blocks):
            has_evidence = False
            errors.append({"loc": [], "msg": "evidence span not found", "type": "unverified"})
        if status is FieldStatus.EXTRACTED and not has_evidence:
            status, downgraded = FieldStatus.NEEDS_REVIEW, True
        if item.get("candidates"):
            candidates[item["path"]] = item["candidates"]
        session.add(
            ExtractedField(
                extraction_run_id=row.id,
                path=item["path"],
                status=status,
                method=item["method"],
                value=None if status in _UNRESOLVED else item.get("value"),
                raw_text=item.get("raw_text"),
                confidence=item.get("confidence"),
                evidence_block_id=item["evidence_block_id"] if has_evidence else None,
                evidence_page=item.get("evidence_page") if has_evidence else None,
                evidence_text=item.get("evidence_text") if has_evidence else None,
                evidence_start=item.get("evidence_start") if has_evidence else None,
                evidence_end=item.get("evidence_end") if has_evidence else None,
                validation_errors=errors,
            )
        )
    valid = data.get("validation_status") == "valid" and not downgraded
    row.validation_status = ValidationStatus.VALID if valid else ValidationStatus.PARTIAL
    row.validated_output = data.get("validated_output") if valid else None
    row.raw_output = {"candidates": candidates}
