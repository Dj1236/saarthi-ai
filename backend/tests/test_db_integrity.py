from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.db.models import Document, DocumentVersion, ExtractedField, ExtractionRun, ExtractionSchema
from app.enums import ExtractionRunStatus, FieldStatus
from tests.factories import add_block, add_document, add_run


def _field_parent(session: Session) -> tuple[str, str]:
    run = add_run(session, add_document(session))
    block = add_block(session, run)
    schema = ExtractionSchema(name="invoice", version=1, document_type="invoice", definition={})
    session.add(schema)
    session.flush()
    extraction = ExtractionRun(
        processing_run_id=run.id,
        schema_id=schema.id,
        provider="rule_based",
        provider_version="0.1.0",
        status=ExtractionRunStatus.QUEUED,
    )
    session.add(extraction)
    session.flush()
    return extraction.id, block.id


def test_foreign_keys_are_enforced(session: Session) -> None:
    session.add(
        DocumentVersion(
            document_id="missing",
            version_number=1,
            original_filename="a.pdf",
            extension="pdf",
            detected_mime="application/pdf",
            size_bytes=1,
            sha256="0" * 64,
            storage_key="k",
        )
    )
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        session.flush()


def test_delete_with_children_is_restricted(session: Session) -> None:
    version = add_document(session)
    session.commit()
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        session.execute(text("DELETE FROM documents WHERE id = :id"), {"id": version.document_id})


def test_duplicate_sha256_rejected(session: Session) -> None:
    add_document(session, seed="same")
    with pytest.raises(IntegrityError, match="UNIQUE"):
        add_document(session, seed="same")


def test_status_vocabulary_enforced_by_database(session: Session) -> None:
    run = add_run(session, add_document(session))
    session.commit()
    with pytest.raises(IntegrityError, match="CHECK"):
        session.execute(
            text("UPDATE processing_runs SET status = 'done_ish' WHERE id = :id"), {"id": run.id}
        )


def test_extracted_field_requires_evidence(session: Session) -> None:
    extraction_id, _ = _field_parent(session)
    session.add(
        ExtractedField(
            extraction_run_id=extraction_id,
            path="invoice_number",
            value="INV-1",
            status=FieldStatus.EXTRACTED,
            method="rule_based",
        )
    )
    with pytest.raises(IntegrityError, match="extracted_has_evidence"):
        session.flush()


def test_extracted_field_with_evidence_accepted(session: Session) -> None:
    extraction_id, block_id = _field_parent(session)
    session.add(
        ExtractedField(
            extraction_run_id=extraction_id,
            path="invoice_number",
            value="INV-1",
            status=FieldStatus.EXTRACTED,
            method="rule_based",
            evidence_block_id=block_id,
            evidence_page=1,
            evidence_text="INV-1",
            evidence_start=8,
            evidence_end=13,
        )
    )
    session.flush()


def test_invalid_field_cannot_store_value(session: Session) -> None:
    extraction_id, _ = _field_parent(session)
    session.add(
        ExtractedField(
            extraction_run_id=extraction_id,
            path="total",
            value=12.5,
            raw_text="12,5O",
            status=FieldStatus.INVALID,
            method="rule_based",
        )
    )
    with pytest.raises(IntegrityError, match="invalid_has_no_value"):
        session.flush()


def test_confidence_must_be_unit_interval(session: Session) -> None:
    run = add_run(session, add_document(session))
    block = add_block(session, run)
    block.confidence = 87.0  # raw Tesseract scale must be converted, not stored
    with pytest.raises(IntegrityError, match="conf_unit"):
        session.flush()


def test_datetimes_round_trip_as_utc(session: Session) -> None:
    doc = Document(display_name="d")
    session.add(doc)
    session.commit()
    session.expire_all()
    loaded = session.get(Document, doc.id)
    assert loaded is not None
    assert loaded.created_at.tzinfo is UTC


def test_naive_datetime_rejected(session: Session) -> None:
    session.add(Document(display_name="d", created_at=datetime(2026, 1, 1)))
    with pytest.raises(StatementError, match="naive datetime"):
        session.flush()
