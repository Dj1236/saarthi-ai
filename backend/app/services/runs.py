"""Processing-run use cases: inspect, cancel, reprocess."""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationInfo, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings
from app.db.models import Block, Document, DocumentVersion, Entity, Page, ProcessingRun
from app.domain import LanguageInference, LanguageShare, ParsedBlock, ParsedDocument
from app.entities import patterns
from app.enums import BlockSource, BlockType, OcrStatus, RunStatus, TextSource
from app.errors import AppError
from app.language import aggregate, detect
from app.normalization.text import NORMALIZER_VERSION, UNICODE_VERSION
from app.orchestration import queue
from app.services import index
from app.services.documents import check_queue_capacity
from app.storage.objects import ObjectStore

CONFIDENCE_NOTE = (
    "Uncalibrated detector score (py3langid softmax among the candidate set recorded in the"
    " run's components); not a probability: 0.5 does not mean 50% certainty. null when no"
    " model decided (Gujarati by script, short Latin runs), when the label is und, and on"
    " runs from before M3."
)
LANGUAGES_NOTE = (
    "Share of all letters assigned to each supported language, 4 decimal places, sorted by"
    " share. The rest is unassigned. [] means none was assigned; null means not evaluated"
    " (runs from before M3)."
)
INFERENCE_NOTE = (
    "Inferred from block-level evidence by rule saarthi-lang-agg/1 (docs/M4-PLAN.md §8):"
    " short lines in a supported script are neutral, so form-like pages can get a label."
    " A separate inference, not a detector output; primary_language keeps the M3 rule."
    " und when evidence is insufficient or scripts conflict; null on runs from before M4."
)
ENTITY_COUNT_NOTE = (
    "Entities found by the deterministic extractors; null when the run predates the entity"
    " stage (not computed), which is different from 0 (none found)."
)
PRIMARY_NOTE = (
    "Top language when assigned shares cover at least half of the letters, otherwise und;"
    " null on runs from before M3."
)


class RunOut(BaseModel):
    id: str
    document_id: str
    document_version_id: str
    run_number: int
    status: RunStatus
    attempts: int
    max_attempts: int
    cancel_requested: bool
    pipeline_version: str
    components: dict[str, Any]
    page_count: int | None
    primary_language: str | None = Field(description=PRIMARY_NOTE)
    languages: list[LanguageShare] | None = Field(description=LANGUAGES_NOTE)
    content_hash: str | None
    inferred_language: str | None = Field(description=INFERENCE_NOTE)
    language_inference: LanguageInference | None = Field(description=INFERENCE_NOTE)
    entity_count: int | None = Field(description=ENTITY_COUNT_NOTE)
    error_code: str | None
    error_message: str | None
    warnings: list[dict[str, Any]]
    stage_timings_ms: dict[str, float]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def _out(session: Session, run: ProcessingRun) -> RunOut:
    version = session.get_one(DocumentVersion, run.document_version_id)
    skip = ("document_id", "entity_count")
    data = {k: getattr(run, k) for k in RunOut.model_fields if k not in skip}
    count = None
    if "entity_extractor" in run.components:
        count = session.scalar(
            select(func.count()).select_from(Entity).where(Entity.run_id == run.id)
        )
    return RunOut(document_id=version.document_id, entity_count=count, **data)


def _get(session: Session, run_id: str) -> ProcessingRun:
    run = session.get(ProcessingRun, run_id)
    if run is None:
        raise AppError("not_found", "Run not found.", 404)
    return run


def get_run(session: Session, run_id: str) -> RunOut:
    return _out(session, _get(session, run_id))


def list_runs(session: Session, document_id: str) -> list[RunOut]:
    if session.get(Document, document_id) is None:
        raise AppError("not_found", "Document not found.", 404)
    runs = session.scalars(
        select(ProcessingRun)
        .join(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(ProcessingRun.created_at, ProcessingRun.run_number)
    ).all()
    return [_out(session, r) for r in runs]


def cancel_run(session: Session, run_id: str) -> RunOut:
    _get(session, run_id)
    if not queue.request_cancel(session, run_id):
        raise AppError("conflict", "Run has already finished.", 409)
    session.expire_all()
    return get_run(session, run_id)


def reprocess(session: Session, settings: Settings, version_id: str) -> RunOut:
    """Queue a new run for a version. Earlier runs are never modified (AC-2.2.7)."""
    if session.get(DocumentVersion, version_id) is None:
        raise AppError("not_found", "Version not found.", 404)
    latest = session.scalar(
        select(func.max(ProcessingRun.run_number)).where(
            ProcessingRun.document_version_id == version_id
        )
    )
    run = ProcessingRun(
        document_version_id=version_id,
        run_number=1 + (latest or 0),
        status=RunStatus.QUEUED,
        max_attempts=settings.limits.job_max_attempts,
        pipeline_version=__version__,
    )
    session.add(run)
    try:
        session.flush()  # takes the write lock, so the capacity check below is race-free
        check_queue_capacity(session, settings, including_new=1)
        session.commit()
    except AppError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise AppError("conflict", "Another run was queued at the same time; retry.", 409) from None
    return _out(session, run)


# --- Persistence (runs in the worker thread, inside the run's single transaction) --------

_OCR_PROBLEMS = {OcrStatus.UNAVAILABLE, OcrStatus.FAILED, OcrStatus.SKIPPED_LIMIT}


def _pairs(languages: list[LanguageShare] | None) -> list[tuple[str, float]]:
    return [(x.code, x.share) for x in languages or []]


def _languages(languages: list[LanguageShare] | None) -> list[dict[str, Any]] | None:
    return None if languages is None else [x.model_dump() for x in languages]


def _check_inference(inference: LanguageInference | None) -> None:
    if inference is None:
        raise ValueError("language inference is missing")
    pairs = _pairs(inference.languages)
    detect.check_languages(detect.label(pairs), pairs)  # shares well-formed
    if (inference.reason is None) != (inference.language != detect.UND):
        raise ValueError("language inference: reason does not match the label")
    if inference.reason is None and inference.language != detect.label(pairs):
        raise ValueError("language inference: label does not match its shares")


def _check_entities(block: ParsedBlock) -> None:
    text = block.normalized_text or ""
    for e in block.entities or []:
        if e.entity_type not in patterns.TYPES:
            raise ValueError("entity: unknown type")
        if not 0 <= e.start < e.end <= len(text) or text[e.start : e.end] != e.text:
            raise ValueError("entity: span does not match the block text")


def _check_analysis(doc: ParsedDocument) -> None:
    """Re-check every label against its shares (M3-PLAN §5.8), the inferred language and
    every entity span (M4-PLAN §7). Raises ValueError."""
    detect.check_languages(doc.primary_language, _pairs(doc.languages))
    _check_inference(doc.language_inference)
    if not doc.entities_extracted:
        raise ValueError("entities were not extracted")
    for page in doc.pages:
        detect.check_languages(page.primary_language, _pairs(page.languages))
        _check_inference(page.language_inference)
        for b in page.blocks:
            if b.entities is None:
                raise ValueError("block entities are missing")
            _check_entities(b)
            if b.normalized_text is None or b.languages is None or b.script is None:
                raise ValueError("block was not analysed")
            detect.check_languages(b.language, _pairs(b.languages))
            if b.language_uncertain != (b.language == detect.UND):
                raise ValueError("language_uncertain does not match language")
            if b.language_uncertain and b.language_confidence is not None:
                raise ValueError("an und block has no language confidence")


def _store_inference(row: ProcessingRun | Page, inference: LanguageInference | None) -> None:
    row.inferred_language = None if inference is None else inference.language
    row.language_inference = None if inference is None else inference.model_dump(mode="json")


def _entity(run_id: str, block_id: str, e: Any) -> Entity:
    """Sensitive values are stored masked only: the raw value already exists once, in the
    block text, and ``reveal`` re-derives it from there (M4-PLAN §5.1)."""
    sensitive = e.entity_type in patterns.SENSITIVE
    return Entity(
        run_id=run_id,
        block_id=block_id,
        entity_type=e.entity_type,
        text=patterns.mask(e.entity_type, e.text),
        normalized_value=patterns.mask(e.entity_type, e.normalized_value),
        char_start=e.start,
        char_end=e.end,
        method=e.method,
        checksum_valid=e.checksum_valid,
        sensitive=sensitive,
    )


def content_hash(doc: ParsedDocument) -> str:
    """SHA-256 over page number, block sequence and normalized text (M3-PLAN §5.6)."""
    digest = hashlib.sha256()
    for page in doc.pages:
        for i, b in enumerate(page.blocks):
            digest.update(f"{page.page_number}\x1f{i}\x1f{b.normalized_text}\x1e".encode())
    return digest.hexdigest()


def persist_result(
    session: Session, run: ProcessingRun, result: dict[str, Any]
) -> tuple[RunStatus, str | None]:
    """Store pages and blocks and decide the final status. The caller commits once, so a
    failure anywhere leaves no pages (AC-2.3.4). The child's output is validated again
    here: the parent never trusts data that crossed the process boundary."""
    doc = ParsedDocument.model_validate(result)
    if not doc.analysed:
        raise ValueError("pipeline result was not normalised and language-checked")
    _check_analysis(doc)
    run.components = {
        "parser": {"name": doc.parser, "version": doc.parser_version},
        "normalizer": NORMALIZER_VERSION,
        "normalization_applied": True,
        "unicode_version": UNICODE_VERSION,
        **detect.components(),
        "language_inference": aggregate.RULE,
        "entity_extractor": patterns.EXTRACTOR_VERSION,
    }
    run.page_count = len(doc.pages)
    run.primary_language = doc.primary_language
    run.languages = _languages(doc.languages)
    run.content_hash = content_hash(doc)
    _store_inference(run, doc.language_inference)
    run.stage_timings_ms = {**run.stage_timings_ms, **doc.timings_ms}
    run.warnings = [
        *doc.warnings,
        *([{"code": "metadata", **doc.metadata}] if doc.metadata else []),
    ]
    for parsed in doc.pages:
        page = Page(
            run_id=run.id,
            page_number=parsed.page_number,
            width=parsed.width,
            height=parsed.height,
            unit=parsed.unit,
            text_source=parsed.text_source,
            ocr_status=parsed.ocr_status,
            native_text_quality=parsed.native_text_quality,
            primary_language=parsed.primary_language,
            languages=_languages(parsed.languages),
            warnings=parsed.warnings,
        )
        _store_inference(page, parsed.language_inference)
        session.add(page)
        session.flush()
        blocks = [
            Block(
                page_id=page.id,
                run_id=run.id,
                sequence=i,
                block_type=b.block_type,
                original_text=b.original_text,
                normalized_text=b.normalized_text,
                bbox=b.bbox,
                source_location=b.source_location,
                extraction_method=b.extraction_method,
                confidence=b.confidence,
                table_data=b.table_data,
                script=b.script,
                language=b.language,
                language_confidence=b.language_confidence,
                languages=_languages(b.languages),
                language_uncertain=b.language_uncertain,
                is_mixed=bool(detect.is_mixed(_pairs(b.languages))),
            )
            for i, b in enumerate(parsed.blocks)
        ]
        session.add_all(blocks)
        session.flush()
        session.add_all(
            _entity(run.id, block.id, e)
            for block, parsed_block in zip(blocks, parsed.blocks, strict=True)
            for e in parsed_block.entities or []
        )
    session.flush()
    has_text = any(p.blocks for p in doc.pages)
    problems = [p.ocr_status for p in doc.pages if p.ocr_status in _OCR_PROBLEMS]
    if problems and not has_text:
        code = "ocr_unavailable" if OcrStatus.UNAVAILABLE in problems else "ocr_failed"
        return RunStatus.FAILED, code
    status = RunStatus.PARTIALLY_COMPLETED if problems else RunStatus.COMPLETED
    # M5: index in the same transaction, so the run and its chunks commit together.
    version = session.get_one(DocumentVersion, run.document_version_id)
    index.index_document(session, version.document_id, run)
    return status, None


# --- Pages API ------------------------------------------------------------------------------


class PageOut(BaseModel):
    page_number: int
    width: float | None
    height: float | None
    unit: str | None
    text_source: TextSource
    ocr_status: OcrStatus
    native_text_quality: float | None
    primary_language: str | None = Field(description=PRIMARY_NOTE)
    languages: list[LanguageShare] | None = Field(description=LANGUAGES_NOTE)
    inferred_language: str | None = Field(description=INFERENCE_NOTE)
    language_inference: LanguageInference | None = Field(description=INFERENCE_NOTE)
    warnings: list[dict[str, Any]]
    block_count: int
    has_image: bool


class BlockOut(BaseModel):
    id: str
    sequence: int
    block_type: BlockType
    original_text: str
    normalized_text: str
    bbox: list[float] | None
    source_location: dict[str, Any]
    extraction_method: BlockSource
    confidence: float | None
    table_data: list[list[str | None]] | None
    script: str | None = Field(
        description="ISO 15924 code of the script with most letters (Zyyy: no letters)."
    )
    language: str | None = Field(
        description="en, hi, gu, mr or ne; und when undetermined; null before M3."
    )
    language_confidence: float | None = Field(description=CONFIDENCE_NOTE)
    languages: list[LanguageShare] | None = Field(description=LANGUAGES_NOTE)
    language_uncertain: bool | None = Field(
        description="true when language is und; null when not evaluated (before M3)."
    )
    is_mixed: bool | None = Field(
        description="Derived: two languages each have a share of at least 0.2; null when"
        " languages is null."
    )

    @field_validator("is_mixed", mode="after")
    @classmethod
    def _derive_mixed(cls, _: bool | None, info: ValidationInfo) -> bool | None:
        languages = info.data.get("languages")
        return None if languages is None else detect.is_mixed(_pairs(languages))


class PageDetail(PageOut):
    blocks: list[BlockOut]


def _page_out(session: Session, page: Page, preview: Path | None = None) -> PageOut:
    count = session.scalar(select(func.count()).select_from(Block).where(Block.page_id == page.id))
    return PageOut(
        **{
            k: getattr(page, k)
            for k in PageOut.model_fields
            if k not in ("block_count", "has_image")
        },
        block_count=count or 0,
        has_image=preview.is_file() if preview else False,
    )


def list_pages(session: Session, settings: Settings, run_id: str) -> list[PageOut]:
    store = ObjectStore(settings.data_dir)
    _get(session, run_id)
    pages = session.scalars(
        select(Page).where(Page.run_id == run_id).order_by(Page.page_number)
    ).all()
    return [_page_out(session, p, store.preview_path(run_id, p.page_number)) for p in pages]


def get_page(session: Session, settings: Settings, run_id: str, page_number: int) -> PageDetail:
    store = ObjectStore(settings.data_dir)
    _get(session, run_id)
    page = session.scalars(
        select(Page).where(Page.run_id == run_id, Page.page_number == page_number)
    ).first()
    if page is None:
        raise AppError("not_found", "Page not found.", 404)
    blocks = session.scalars(
        select(Block).where(Block.page_id == page.id).order_by(Block.sequence)
    ).all()
    return PageDetail(
        **_page_out(session, page, store.preview_path(run_id, page_number)).model_dump(),
        blocks=[BlockOut.model_validate(b, from_attributes=True) for b in blocks],
    )


def page_image(session: Session, settings: Settings, run_id: str, page_number: int) -> Path:
    get_page(session, settings, run_id, page_number)  # 404s for unknown run or page
    path = ObjectStore(settings.data_dir).preview_path(run_id, page_number)
    if not path.is_file():
        raise AppError("not_found", "No preview for this page.", 404)
    return path


# --- Entities API (M4-PLAN §5.1; SPEC FR-ENT-2, FR-ENT-3) ------------------------------------


class EntityOut(BaseModel):
    id: str
    block_id: str
    page_number: int
    entity_type: str
    text: str = Field(description="As found in the block; masked when sensitive and not revealed.")
    normalized_value: str | None = Field(description="Masked when sensitive and not revealed.")
    char_start: int = Field(description="Span start in the block's normalized_text.")
    char_end: int
    method: str = Field(description="regex, label (anchored on a label) or heuristic.")
    checksum_valid: bool | None = Field(
        description="Format checksum (GSTIN mod-36, Aadhaar-like Verhoeff). true means only"
        " that the number is well-formed: it is not identity or authenticity verification."
        " null where no checksum is defined."
    )
    sensitive: bool
    masked: bool


def list_entities(
    session: Session, run_id: str, entity_type: str | None, reveal: bool
) -> list[EntityOut]:
    _get(session, run_id)
    query = (
        select(Entity, Block.normalized_text, Page.page_number)
        .join(Block, Entity.block_id == Block.id)
        .join(Page, Block.page_id == Page.id)
        .where(Entity.run_id == run_id)
        .order_by(Page.page_number, Block.sequence, Entity.char_start)
    )
    if entity_type is not None:
        query = query.where(Entity.entity_type == entity_type)
    out = []
    for entity, block_text, page_number in session.execute(query).all():
        text, value = entity.text, entity.normalized_value
        if entity.sensitive and reveal:
            raw = block_text[entity.char_start : entity.char_end]
            hit = next(
                (h for h in patterns.find_entities(raw) if h.entity_type == entity.entity_type),
                None,
            )
            text, value = raw, hit.normalized_value if hit else None
        out.append(
            EntityOut(
                id=entity.id,
                block_id=entity.block_id,
                page_number=page_number,
                entity_type=entity.entity_type,
                text=text,
                normalized_value=value,
                char_start=entity.char_start,
                char_end=entity.char_end,
                method=entity.method,
                checksum_valid=entity.checksum_valid,
                sensitive=entity.sensitive,
                masked=entity.sensitive and not reveal,
            )
        )
    return out
