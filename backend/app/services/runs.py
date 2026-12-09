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
from app.db.models import Block, Document, DocumentVersion, Page, ProcessingRun
from app.domain import LanguageShare, ParsedDocument
from app.enums import BlockSource, BlockType, OcrStatus, RunStatus, TextSource
from app.errors import AppError
from app.language import detect
from app.normalization.text import NORMALIZER_VERSION, UNICODE_VERSION
from app.orchestration import queue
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
    error_code: str | None
    error_message: str | None
    warnings: list[dict[str, Any]]
    stage_timings_ms: dict[str, float]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def _out(session: Session, run: ProcessingRun) -> RunOut:
    version = session.get_one(DocumentVersion, run.document_version_id)
    data = {k: getattr(run, k) for k in RunOut.model_fields if k != "document_id"}
    return RunOut(document_id=version.document_id, **data)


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


def _check_analysis(doc: ParsedDocument) -> None:
    """Re-check every label against its shares (M3-PLAN §5.8). Raises ValueError."""
    detect.check_languages(doc.primary_language, _pairs(doc.languages))
    for page in doc.pages:
        detect.check_languages(page.primary_language, _pairs(page.languages))
        for b in page.blocks:
            if b.normalized_text is None or b.languages is None or b.script is None:
                raise ValueError("block was not analysed")
            detect.check_languages(b.language, _pairs(b.languages))
            if b.language_uncertain != (b.language == detect.UND):
                raise ValueError("language_uncertain does not match language")
            if b.language_uncertain and b.language_confidence is not None:
                raise ValueError("an und block has no language confidence")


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
    }
    run.page_count = len(doc.pages)
    run.primary_language = doc.primary_language
    run.languages = _languages(doc.languages)
    run.content_hash = content_hash(doc)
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
        session.add(page)
        session.flush()
        session.add_all(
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
        )
    session.flush()
    has_text = any(p.blocks for p in doc.pages)
    problems = [p.ocr_status for p in doc.pages if p.ocr_status in _OCR_PROBLEMS]
    if problems and not has_text:
        code = "ocr_unavailable" if OcrStatus.UNAVAILABLE in problems else "ocr_failed"
        return RunStatus.FAILED, code
    if problems:
        return RunStatus.PARTIALLY_COMPLETED, None
    return RunStatus.COMPLETED, None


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
