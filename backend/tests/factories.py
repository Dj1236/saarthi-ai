"""Minimal valid rows for DB-level tests."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Block, Document, DocumentVersion, Page, ProcessingRun
from app.enums import BlockSource, BlockType, OcrStatus, RunStatus, TextSource


def add_document(session: Session, name: str = "doc.pdf", seed: str = "x") -> DocumentVersion:
    doc = Document(display_name=name)
    session.add(doc)
    session.flush()
    version = DocumentVersion(
        document_id=doc.id,
        version_number=1,
        original_filename=name,
        extension="pdf",
        detected_mime="application/pdf",
        size_bytes=10,
        sha256=hashlib.sha256(seed.encode()).hexdigest(),
        storage_key=f"objects/{seed}",
    )
    session.add(version)
    session.flush()
    return version


def add_run(session: Session, version: DocumentVersion, **kw: Any) -> ProcessingRun:
    run = ProcessingRun(
        document_version_id=version.id,
        run_number=kw.pop("run_number", 1),
        status=kw.pop("status", RunStatus.QUEUED),
        max_attempts=2,
        pipeline_version="0.1.0",
        **kw,
    )
    session.add(run)
    session.flush()
    return run


def add_page(session: Session, run: ProcessingRun) -> Page:
    page = Page(
        run_id=run.id,
        page_number=1,
        text_source=TextSource.NATIVE,
        ocr_status=OcrStatus.NOT_NEEDED,
    )
    session.add(page)
    session.flush()
    return page


def add_block(session: Session, run: ProcessingRun, text: str = "Invoice INV-1") -> Block:
    page = add_page(session, run)
    block = Block(
        page_id=page.id,
        run_id=run.id,
        sequence=0,
        block_type=BlockType.PARAGRAPH,
        original_text=text,
        normalized_text=text,
        extraction_method=BlockSource.NATIVE_PDF,
    )
    session.add(block)
    session.flush()
    return block
