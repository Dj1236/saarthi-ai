"""Processing-run use cases: inspect, cancel, reprocess."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings
from app.db.models import Document, DocumentVersion, ProcessingRun
from app.enums import RunStatus
from app.errors import AppError
from app.orchestration import queue
from app.services.documents import check_queue_capacity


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
    check_queue_capacity(session, settings)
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
        session.commit()
    except IntegrityError:
        session.rollback()
        raise AppError("conflict", "Another run was queued at the same time; retry.", 409) from None
    return _out(session, run)
