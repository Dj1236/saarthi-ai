"""Hard delete of a document and everything derived from it (SECOND_HALF_PLAN G-4, AC-5.3).

Every foreign key is RESTRICT, so rows are deleted child-first in one transaction, which
also holds SQLite's write lock: the worker cannot claim one of the document's runs in the
meantime. A document with a job in progress is refused (409), never interrupted.

Stored bytes and previews go after the commit. The object is removed under the write lock
only if no row references it any more (an identical upload may have arrived after the
commit); a crash before that leaves an orphan that startup reconciliation removes.
"""

from __future__ import annotations

import logging
import shutil

from pydantic import BaseModel
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import (
    Block,
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentIndex,
    DocumentVersion,
    Entity,
    ExtractedField,
    ExtractionRun,
    Page,
    ProcessingRun,
)
from app.errors import AppError
from app.orchestration.states import ACTIVE, EXTRACTION_ACTIVE
from app.services import qa
from app.storage.objects import ObjectStore

log = logging.getLogger("saarthi.deletion")


class DeleteResult(BaseModel):
    document_id: str
    versions: int
    runs: int
    chunks: int


def delete_document(session: Session, settings: Settings, document_id: str) -> DeleteResult:
    # A no-op write takes the write lock first, so the checks below cannot race a claim.
    session.execute(text("UPDATE documents SET id = id WHERE id = :id"), {"id": document_id})
    if session.get(Document, document_id) is None:
        session.rollback()
        raise AppError("not_found", "Document not found.", 404)
    versions = session.scalars(
        select(DocumentVersion).where(DocumentVersion.document_id == document_id)
    ).all()
    version_ids = [v.id for v in versions]
    runs = session.scalars(
        select(ProcessingRun).where(ProcessingRun.document_version_id.in_(version_ids))
    ).all()
    run_ids = [r.id for r in runs]
    extraction_ids = list(
        session.scalars(
            select(ExtractionRun.id).where(ExtractionRun.processing_run_id.in_(run_ids))
        )
    )
    busy = any(r.status in ACTIVE for r in runs) or session.scalar(
        select(ExtractionRun.id).where(
            ExtractionRun.id.in_(extraction_ids), ExtractionRun.status.in_(EXTRACTION_ACTIVE)
        )
    )
    if busy:
        session.rollback()
        raise AppError("conflict", "A job for this document is still running; retry later.", 409)

    chunks = session.scalar(
        select(DocumentIndex.chunk_count).where(DocumentIndex.document_id == document_id)
    )
    session.execute(
        delete(ExtractedField).where(ExtractedField.extraction_run_id.in_(extraction_ids))
    )
    session.execute(delete(ExtractionRun).where(ExtractionRun.id.in_(extraction_ids)))
    qa.delete_for_document(session, document_id)
    session.execute(delete(DocumentIndex).where(DocumentIndex.document_id == document_id))
    old = select(Chunk.id).where(Chunk.document_id == document_id)
    session.execute(delete(ChunkEmbedding).where(ChunkEmbedding.chunk_id.in_(old)))
    session.execute(delete(Chunk).where(Chunk.document_id == document_id))
    session.execute(delete(Entity).where(Entity.run_id.in_(run_ids)))
    session.execute(delete(Block).where(Block.run_id.in_(run_ids)))
    session.execute(delete(Page).where(Page.run_id.in_(run_ids)))
    session.execute(delete(ProcessingRun).where(ProcessingRun.id.in_(run_ids)))
    session.execute(delete(DocumentVersion).where(DocumentVersion.id.in_(version_ids)))
    session.execute(delete(Document).where(Document.id == document_id))
    session.commit()

    store = ObjectStore(settings.data_dir)
    for run_id in run_ids:
        shutil.rmtree(store.derived_dir(run_id), ignore_errors=True)
    _remove_objects(session, store, [v.storage_key for v in versions])
    log.info("document_deleted", extra={"document_id": document_id, "runs": len(run_ids)})
    return DeleteResult(
        document_id=document_id, versions=len(version_ids), runs=len(run_ids), chunks=chunks or 0
    )


def _remove_objects(session: Session, store: ObjectStore, keys: list[str]) -> None:
    try:
        session.execute(text("UPDATE document_versions SET id = id WHERE 0"))
        referenced = set(
            session.scalars(
                select(DocumentVersion.storage_key).where(DocumentVersion.storage_key.in_(keys))
            )
        )
        for key in keys:
            if key not in referenced:
                store.path_for(key).unlink(missing_ok=True)
    except Exception:  # rows are gone already; an orphan is reclaimed at startup
        log.exception("object_removal_failed")
    finally:
        session.rollback()
