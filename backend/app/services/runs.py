"""Processing-run use cases: inspect, cancel, reprocess."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings
from app.db.models import Block, Document, DocumentVersion, Page, ProcessingRun
from app.domain import ParsedDocument
from app.enums import BlockSource, BlockType, OcrStatus, RunStatus, TextSource
from app.errors import AppError
from app.orchestration import queue
from app.services.documents import check_queue_capacity
from app.storage.objects import ObjectStore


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

NORMALIZER = "identity@m2"
_OCR_PROBLEMS = {OcrStatus.UNAVAILABLE, OcrStatus.FAILED, OcrStatus.SKIPPED_LIMIT}


def persist_result(
    session: Session, run: ProcessingRun, result: dict[str, Any]
) -> tuple[RunStatus, str | None]:
    """Store pages and blocks and decide the final status. The caller commits once, so a
    failure anywhere leaves no pages (AC-2.3.4). The child's output is validated again
    here: the parent never trusts data that crossed the process boundary."""
    doc = ParsedDocument.model_validate(result)
    run.components = {
        "parser": {"name": doc.parser, "version": doc.parser_version},
        "normalizer": NORMALIZER,
        "normalization_applied": False,  # D4: original text is stored unchanged
    }
    run.page_count = len(doc.pages)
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
                normalized_text=b.original_text,
                bbox=b.bbox,
                source_location=b.source_location,
                extraction_method=b.extraction_method,
                confidence=b.confidence,
                table_data=b.table_data,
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
    language: str | None
    script: str | None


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
