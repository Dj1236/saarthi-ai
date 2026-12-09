"""DB-backed job queue: atomic claim, cancellation and restart recovery (FR-JOB-2..4).

Processing runs and extraction runs (M4) share it; processing runs are claimed first.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import ExtractionRun, ProcessingRun
from app.enums import ExtractionRunStatus, RunStatus, ValidationStatus
from app.orchestration.states import ACTIVE, EXTRACTION_ACTIVE, TERMINAL


def now() -> datetime:
    return datetime.now(UTC)


def claim(session: Session) -> str | None:
    """Claim the oldest queued run. One UPDATE statement: SQLite's write lock makes the
    select-and-update atomic, so two worker threads can never claim the same run."""
    oldest = (
        select(ProcessingRun.id)
        .where(
            ProcessingRun.status == RunStatus.QUEUED,
            ProcessingRun.cancel_requested.is_(False),
            ProcessingRun.attempts < ProcessingRun.max_attempts,
        )
        .order_by(ProcessingRun.created_at, ProcessingRun.id)
        .limit(1)
        .scalar_subquery()
    )
    run_id = session.execute(
        update(ProcessingRun)
        .where(ProcessingRun.id == oldest, ProcessingRun.status == RunStatus.QUEUED)
        .values(
            status=RunStatus.VALIDATING,
            attempts=ProcessingRun.attempts + 1,
            started_at=now(),
            finished_at=None,
            error_code=None,
            error_message=None,
        )
        .returning(ProcessingRun.id)
    ).scalar_one_or_none()
    session.commit()
    return run_id


def claim_extraction(session: Session, max_attempts: int) -> str | None:
    """``claim`` for extraction runs: the oldest queued one moves to ``extracting``."""
    oldest = (
        select(ExtractionRun.id)
        .where(
            ExtractionRun.status == ExtractionRunStatus.QUEUED,
            ExtractionRun.attempts < max_attempts,
        )
        .order_by(ExtractionRun.created_at, ExtractionRun.id)
        .limit(1)
        .scalar_subquery()
    )
    run_id = session.execute(
        update(ExtractionRun)
        .where(ExtractionRun.id == oldest, ExtractionRun.status == ExtractionRunStatus.QUEUED)
        .values(
            status=ExtractionRunStatus.EXTRACTING,
            attempts=ExtractionRun.attempts + 1,
            started_at=now(),
            finished_at=None,
            error_code=None,
            error_message=None,
        )
        .returning(ExtractionRun.id)
    ).scalar_one_or_none()
    session.commit()
    return run_id


def request_cancel(session: Session, run_id: str) -> bool:
    """Cancel a queued run at once, or flag an active one for the worker.

    Returns False if the run was already terminal.
    """
    cancelled = session.execute(
        update(ProcessingRun)
        .where(ProcessingRun.id == run_id, ProcessingRun.status == RunStatus.QUEUED)
        .values(
            status=RunStatus.CANCELLED,
            cancel_requested=True,
            error_code="cancelled",
            error_message="Cancelled before processing started.",
            finished_at=now(),
        )
        .returning(ProcessingRun.id)
    ).first()
    if not cancelled:
        cancelled = session.execute(
            update(ProcessingRun)
            .where(ProcessingRun.id == run_id, ProcessingRun.status.not_in(TERMINAL))
            .values(cancel_requested=True)
            .returning(ProcessingRun.id)
        ).first()
    session.commit()
    return cancelled is not None


def recover(session: Session, max_extraction_attempts: int = 2) -> dict[str, int]:
    """Called once at worker start: runs left active by a dead process are requeued,
    failed once their attempts are used up, or cancelled if that was requested."""
    counts = {"requeued": 0, "failed": 0, "cancelled": 0}
    for ext in session.scalars(
        select(ExtractionRun).where(ExtractionRun.status.in_(EXTRACTION_ACTIVE))
    ):
        if ext.attempts >= max_extraction_attempts:
            ext.status, ext.error_code = ExtractionRunStatus.FAILED, "worker_crashed"
            ext.validation_status = ValidationStatus.FAILED
            ext.error_message = "Extraction was interrupted and no attempts remain."
            ext.finished_at = now()
            counts["failed"] += 1
        else:
            ext.status = ExtractionRunStatus.QUEUED
            counts["requeued"] += 1
    for run in session.scalars(select(ProcessingRun).where(ProcessingRun.status.in_(ACTIVE))):
        if run.cancel_requested:
            run.status, run.error_code = RunStatus.CANCELLED, "cancelled"
            run.error_message = "Cancelled."
            run.finished_at = now()
            counts["cancelled"] += 1
        elif run.attempts >= run.max_attempts:
            run.status, run.error_code = RunStatus.FAILED, "worker_crashed"
            run.error_message = "Processing was interrupted and no attempts remain."
            run.finished_at = now()
            counts["failed"] += 1
        else:
            run.status = RunStatus.QUEUED
            counts["requeued"] += 1
    session.commit()
    return counts
