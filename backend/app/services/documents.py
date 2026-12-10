"""Document ingestion use cases: upload, new version, list, detail."""

from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import __version__
from app.config import Settings
from app.db.models import Document, DocumentVersion, ProcessingRun
from app.enums import RunStatus
from app.errors import AppError
from app.ingestion.sniff import sniff
from app.ingestion.upload import sanitize_filename, stage_upload
from app.storage.objects import ObjectStore

TERMINAL = {
    RunStatus.COMPLETED,
    RunStatus.PARTIALLY_COMPLETED,
    RunStatus.FAILED,
    RunStatus.CANCELLED,
}


class VersionOut(BaseModel):
    id: str
    version_number: int
    original_filename: str
    extension: str
    detected_mime: str
    client_mime: str | None
    size_bytes: int
    sha256: str
    created_at: datetime


class RunSummary(BaseModel):
    id: str
    document_version_id: str
    run_number: int
    status: RunStatus
    created_at: datetime


class DocumentOut(BaseModel):
    id: str
    display_name: str
    created_at: datetime
    versions: list[VersionOut]
    latest_run: RunSummary | None


class UploadResult(BaseModel):
    duplicate: bool
    document: DocumentOut
    version: VersionOut
    run: RunSummary | None


class DocumentListItem(BaseModel):
    id: str
    display_name: str
    created_at: datetime
    latest_version: VersionOut
    latest_run_status: RunStatus | None
    # Of the latest run, for the library view (M4 PR 4.5); null before it has finished.
    page_count: int | None = None
    primary_language: str | None = None
    inferred_language: str | None = None


class DocumentPage(BaseModel):
    items: list[DocumentListItem]
    next_cursor: str | None


def _version_out(v: DocumentVersion) -> VersionOut:
    return VersionOut.model_validate(v, from_attributes=True)


def _latest_run(session: Session, document_id: str) -> ProcessingRun | None:
    return session.scalars(
        select(ProcessingRun)
        .join(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(ProcessingRun.created_at.desc(), ProcessingRun.run_number.desc())
        .limit(1)
    ).first()


def get_document(session: Session, document_id: str) -> DocumentOut:
    doc = session.get(Document, document_id)
    if doc is None:
        raise AppError("not_found", "Document not found.", 404)
    versions = session.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_number)
    ).all()
    run = _latest_run(session, document_id)
    return DocumentOut(
        id=doc.id,
        display_name=doc.display_name,
        created_at=doc.created_at,
        versions=[_version_out(v) for v in versions],
        latest_run=RunSummary.model_validate(run, from_attributes=True) if run else None,
    )


def _queue_run(session: Session, settings: Settings, version: DocumentVersion) -> ProcessingRun:
    run = ProcessingRun(
        document_version_id=version.id,
        run_number=1,
        status=RunStatus.QUEUED,
        max_attempts=settings.limits.job_max_attempts,
        pipeline_version=__version__,
    )
    session.add(run)
    return run


def check_queue_capacity(session: Session, settings: Settings, *, including_new: int = 0) -> None:
    """Call while holding the DB write lock (after an INSERT), or concurrent requests can
    all pass. ``including_new``: runs this transaction has already added to the count."""
    pending = session.scalar(
        select(func.count()).select_from(ProcessingRun).where(ProcessingRun.status.not_in(TERMINAL))
    )
    if (pending or 0) - including_new >= settings.limits.max_queued_jobs:
        raise AppError("queue_full", "Processing queue is full; try again later.", 503)


def _existing_version(session: Session, sha256: str) -> DocumentVersion | None:
    return session.scalars(select(DocumentVersion).where(DocumentVersion.sha256 == sha256)).first()


def _duplicate_result(session: Session, existing: DocumentVersion) -> UploadResult:
    return UploadResult(
        duplicate=True,
        document=get_document(session, existing.document_id),
        version=_version_out(existing),
        run=None,
    )


def _identical_version(existing: DocumentVersion) -> AppError:
    return AppError(
        "conflict",
        "This file is identical to an existing version.",
        409,
        {"document_id": existing.document_id, "version_id": existing.id},
    )


def _next_version_number(session: Session, document_id: str) -> int:
    latest = session.scalar(
        select(func.max(DocumentVersion.version_number)).where(
            DocumentVersion.document_id == document_id
        )
    )
    return 1 + (latest or 0)


def ingest(
    session: Session,
    settings: Settings,
    source: BinaryIO,
    filename: str | None,
    client_mime: str | None,
    document_id: str | None = None,
) -> UploadResult:
    """Validate and store an upload. ``document_id`` adds a new version to that document."""
    target: Document | None = None
    if document_id is not None:
        target = session.get(Document, document_id)
        if target is None:
            raise AppError("not_found", "Document not found.", 404)

    display_name, extension = sanitize_filename(filename)
    store = ObjectStore(settings.data_dir)
    temp_path, sha256, size = stage_upload(source, store.tmp, settings.limits.max_upload_bytes)
    created_object: Path | None = None
    try:
        kind = sniff(temp_path, extension, settings.limits)
        existing = _existing_version(session, sha256)
        if existing is not None:
            if target is not None:
                raise _identical_version(existing)
            return _duplicate_result(session, existing)
        if target is None:
            target = Document(display_name=display_name)
            session.add(target)
            session.flush()
        version = DocumentVersion(
            document_id=target.id,
            version_number=_next_version_number(session, target.id),
            original_filename=display_name,
            extension=extension,
            detected_mime=kind.mime,
            client_mime=(client_mime or "")[:100] or None,
            size_bytes=size,
            sha256=sha256,
            storage_key=store.key_for(sha256),
        )
        session.add(version)
        try:
            # The INSERT takes SQLite's single write lock, so everything up to commit is
            # serialised against other uploads.
            session.flush()
        except IntegrityError:
            session.rollback()
            existing = _existing_version(session, sha256)
            if existing is None:
                # Lost a race for the next version number of the same document.
                raise AppError(
                    "conflict", "Another version was added at the same time; retry.", 409
                ) from None
            if document_id is not None:
                raise _identical_version(existing) from None
            return _duplicate_result(session, existing)
        # Checked under the write lock taken by the INSERT above, so concurrent uploads
        # cannot all see the same count and overshoot the cap (found by the PR 2.7 soak).
        check_queue_capacity(session, settings)
        if store.put(temp_path, sha256):
            created_object = store.path_for(version.storage_key)
        run = _queue_run(session, settings, version)
        session.commit()
    except BaseException:
        # Still holding the write lock: no other upload can have referenced this object yet.
        if created_object is not None:
            created_object.unlink(missing_ok=True)
        session.rollback()
        raise
    finally:
        temp_path.unlink(missing_ok=True)
    return UploadResult(
        duplicate=False,
        document=get_document(session, target.id),
        version=_version_out(version),
        run=RunSummary.model_validate(run, from_attributes=True),
    )


def _encode_cursor(created_at: datetime, doc_id: str) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{doc_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts, doc_id = raw.split("|", 1)
        return datetime.fromisoformat(ts), doc_id
    except (ValueError, UnicodeDecodeError):
        raise AppError("validation_error", "Invalid cursor.", 422) from None


def list_documents(
    session: Session,
    *,
    q: str | None,
    file_type: str | None,
    status: RunStatus | None,
    limit: int,
    cursor: str | None,
    language: str | None = None,
    inferred_language: str | None = None,
) -> DocumentPage:
    latest_version = (
        select(func.max(DocumentVersion.version_number))
        .where(DocumentVersion.document_id == Document.id)
        .correlate(Document)
        .scalar_subquery()
    )

    def of_latest_run(column: Any) -> Any:
        return (
            select(column)
            .join(DocumentVersion)
            .where(DocumentVersion.document_id == Document.id)
            .order_by(ProcessingRun.created_at.desc(), ProcessingRun.run_number.desc())
            .limit(1)
            .correlate(Document)
            .scalar_subquery()
        )

    latest_status = of_latest_run(ProcessingRun.status)
    stmt = (
        select(
            Document,
            DocumentVersion,
            latest_status,
            of_latest_run(ProcessingRun.page_count),
            of_latest_run(ProcessingRun.primary_language),
            of_latest_run(ProcessingRun.inferred_language),
        )
        .join(
            DocumentVersion,
            and_(
                DocumentVersion.document_id == Document.id,
                DocumentVersion.version_number == latest_version,
            ),
        )
        .order_by(Document.created_at.desc(), Document.id.desc())
        .limit(limit + 1)
    )
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(Document.display_name.ilike(f"%{escaped}%", escape="\\"))
    if file_type:
        stmt = stmt.where(DocumentVersion.extension == file_type.lower())
    if status:
        stmt = stmt.where(latest_status == status)
    if language:  # FR-LANG-5: the latest run's document-level primary language
        stmt = stmt.where(of_latest_run(ProcessingRun.primary_language) == language)
    if inferred_language:  # M4-PLAN §8: a separate filter; language= keeps its M3 meaning
        stmt = stmt.where(of_latest_run(ProcessingRun.inferred_language) == inferred_language)
    if cursor:
        ts, doc_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(Document.created_at < ts, and_(Document.created_at == ts, Document.id < doc_id))
        )
    rows = session.execute(stmt).all()
    items = [
        DocumentListItem(
            id=d.id,
            display_name=d.display_name,
            created_at=d.created_at,
            latest_version=_version_out(v),
            latest_run_status=s,
            page_count=pages,
            primary_language=primary,
            inferred_language=inferred,
        )
        for d, v, s, pages, primary, inferred in rows[:limit]
    ]
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1][0]
        next_cursor = _encode_cursor(last.created_at, last.id)
    return DocumentPage(items=items, next_cursor=next_cursor)


def original_file(
    session: Session, settings: Settings, document_id: str, version: int | None
) -> tuple[Path, DocumentVersion]:
    stmt = select(DocumentVersion).where(DocumentVersion.document_id == document_id)
    stmt = (
        stmt.where(DocumentVersion.version_number == version)
        if version is not None
        else stmt.order_by(DocumentVersion.version_number.desc())
    )
    found = session.scalars(stmt.limit(1)).first()
    if found is None:
        raise AppError("not_found", "Document not found.", 404)
    return ObjectStore(settings.data_dir).path_for(found.storage_key), found
