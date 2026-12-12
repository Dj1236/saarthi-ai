"""Retrieval index: build, status and startup catch-up (docs/SECOND_HALF_PLAN.md M5).

A document is indexed from ONE run: its latest ``completed`` or ``partially_completed``
processing run (SPEC FR-VER-2). Indexing runs inside the transaction that persists that
run (``services/runs.py::persist_result``), so a finished run and its chunks become
visible together, and the previous run's chunks disappear in the same commit (AC-5.2).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    Block,
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentIndex,
    DocumentVersion,
    Page,
    ProcessingRun,
)
from app.enums import RunStatus
from app.errors import AppError
from app.retrieval.chunker import CHUNKER_VERSION, BlockIn, chunk_page, select_blocks

log = logging.getLogger("saarthi.index")

DONE = (RunStatus.COMPLETED, RunStatus.PARTIALLY_COMPLETED)
IndexState = Literal["indexed", "stale", "not_indexed", "no_completed_run"]


class IndexStatus(BaseModel):
    document_id: str
    status: IndexState
    indexed_run_id: str | None
    latest_completed_run_id: str | None
    index_version: str | None
    current_index_version: str = CHUNKER_VERSION
    chunk_count: int | None
    indexed_at: datetime | None


def latest_completed_run(session: Session, document_id: str) -> ProcessingRun | None:
    return session.scalars(
        select(ProcessingRun)
        .join(DocumentVersion)
        .where(DocumentVersion.document_id == document_id, ProcessingRun.status.in_(DONE))
        .order_by(ProcessingRun.created_at.desc(), ProcessingRun.run_number.desc())
        .limit(1)
    ).first()


def _newer_completed_exists(session: Session, document_id: str, run: ProcessingRun) -> bool:
    latest = latest_completed_run(session, document_id)
    return latest is not None and latest.id != run.id and latest.created_at > run.created_at


def build_chunks(session: Session, document_id: str, run_id: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    pages = session.scalars(select(Page).where(Page.run_id == run_id).order_by(Page.page_number))
    for page in pages:
        rows = session.scalars(
            select(Block).where(Block.page_id == page.id).order_by(Block.sequence)
        ).all()
        blocks = [
            BlockIn(
                id=b.id,
                sequence=b.sequence,
                block_type=str(b.block_type),
                extraction_method=str(b.extraction_method),
                text=b.normalized_text,
                language=b.language,
            )
            for b in rows
        ]
        for out in chunk_page(select_blocks(str(page.text_source), blocks)):
            chunks.append(
                Chunk(
                    document_id=document_id,
                    run_id=run_id,
                    page_id=page.id,
                    page_number=page.page_number,
                    sequence=len(chunks),
                    text=out.text,
                    spans=[vars(s) for s in out.spans],
                    language=out.language,
                    index_version=CHUNKER_VERSION,
                )
            )
    return chunks


def index_document(
    session: Session, document_id: str, run: ProcessingRun | None = None
) -> DocumentIndex | None:
    """Replace the document's chunks with chunks of ``run`` (default: its latest completed
    run). The caller commits. Returns None when there is nothing to index."""
    if run is not None and _newer_completed_exists(session, document_id, run):
        return session.get(DocumentIndex, document_id)  # an older run finished late
    run = run or latest_completed_run(session, document_id)
    old = select(Chunk.id).where(Chunk.document_id == document_id)
    session.execute(delete(ChunkEmbedding).where(ChunkEmbedding.chunk_id.in_(old)))
    session.execute(delete(Chunk).where(Chunk.document_id == document_id))
    session.execute(delete(DocumentIndex).where(DocumentIndex.document_id == document_id))
    if run is None:
        return None
    chunks = build_chunks(session, document_id, run.id)
    session.add_all(chunks)
    row = DocumentIndex(
        document_id=document_id,
        run_id=run.id,
        index_version=CHUNKER_VERSION,
        chunk_count=len(chunks),
    )
    session.add(row)
    session.flush()
    return row


def _state(row: DocumentIndex | None, latest: ProcessingRun | None) -> IndexState:
    if latest is None:
        return "no_completed_run"
    if row is None:
        return "not_indexed"
    if row.index_version != CHUNKER_VERSION or row.run_id != latest.id:
        return "stale"
    return "indexed"


def status(session: Session, document_id: str) -> IndexStatus:
    if session.get(Document, document_id) is None:
        raise AppError("not_found", "Document not found.", 404)
    row = session.get(DocumentIndex, document_id)
    latest = latest_completed_run(session, document_id)
    return IndexStatus(
        document_id=document_id,
        status=_state(row, latest),
        indexed_run_id=row.run_id if row else None,
        latest_completed_run_id=latest.id if latest else None,
        index_version=row.index_version if row else None,
        chunk_count=row.chunk_count if row else None,
        indexed_at=row.indexed_at if row else None,
    )


def reindex(session: Session, document_id: str) -> IndexStatus:
    if session.get(Document, document_id) is None:
        raise AppError("not_found", "Document not found.", 404)
    index_document(session, document_id)
    session.commit()
    return status(session, document_id)


def pending_document_ids(session: Session) -> list[str]:
    """Documents with a completed run whose index is missing or stale."""
    candidates = session.scalars(
        select(DocumentVersion.document_id)
        .join(ProcessingRun)
        .where(ProcessingRun.status.in_(DONE))
        .distinct()
    ).all()
    return sorted(
        doc_id
        for doc_id in candidates
        if _state(session.get(DocumentIndex, doc_id), latest_completed_run(session, doc_id))
        != "indexed"
    )


def stale_count(session: Session) -> int:
    return len(pending_document_ids(session))


def index_pending(sessions: sessionmaker[Session]) -> int:
    """Startup catch-up: documents processed before M5, or under an older chunker version.
    One transaction per document; a failure is logged and never blocks startup."""
    done = 0
    try:
        with sessions() as session:
            ids = pending_document_ids(session)
        for document_id in ids:
            with sessions() as session:
                index_document(session, document_id)
                session.commit()
                done += 1
    except Exception:
        log.exception("index_pending_failed")
    log.info("index_pending", extra={"indexed": done})
    return done
