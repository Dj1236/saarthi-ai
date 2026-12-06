"""Dashboard statistics computed from the database (no cached or sample values)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Document, DocumentVersion, ProcessingRun
from app.enums import RunStatus

RECENT_LIMIT = 5


class RecentDocument(BaseModel):
    id: str
    display_name: str
    created_at: datetime
    latest_run_status: RunStatus | None


class Stats(BaseModel):
    documents: int
    versions: int
    runs_by_status: dict[RunStatus, int]
    recent_documents: list[RecentDocument]


def compute_stats(session: Session) -> Stats:
    documents = session.scalar(select(func.count()).select_from(Document)) or 0
    versions = session.scalar(select(func.count()).select_from(DocumentVersion)) or 0
    by_status = select(ProcessingRun.status, func.count()).group_by(ProcessingRun.status)
    counts: dict[RunStatus, int] = {status: n for status, n in session.execute(by_status).all()}  # noqa: C416
    runs_by_status = {status: counts.get(status, 0) for status in RunStatus}

    # Most recently created run across all versions of each document.
    latest_status = (
        select(ProcessingRun.status)
        .join(DocumentVersion, ProcessingRun.document_version_id == DocumentVersion.id)
        .where(DocumentVersion.document_id == Document.id)
        .order_by(ProcessingRun.created_at.desc())
        .limit(1)
        .correlate(Document)
        .scalar_subquery()
    )
    rows = session.execute(
        select(Document.id, Document.display_name, Document.created_at, latest_status)
        .order_by(Document.created_at.desc())
        .limit(RECENT_LIMIT)
    ).all()
    recent = [
        RecentDocument(id=r[0], display_name=r[1], created_at=r[2], latest_run_status=r[3])
        for r in rows
    ]
    return Stats(
        documents=documents,
        versions=versions,
        runs_by_status=runs_by_status,
        recent_documents=recent,
    )
