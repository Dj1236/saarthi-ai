"""TXT and DOCX parsing, canonical model and atomic persistence (PR 2.3, AC-2.3.1..4)."""

from __future__ import annotations

import io
import time
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import docx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Limits, Settings
from app.db.models import Page, ProcessingRun
from app.db.session import make_engine
from app.domain import ParsedDocument
from app.enums import RunStatus
from app.main import create_app
from app.normalization.text import normalize
from app.orchestration.states import TERMINAL
from app.orchestration.worker import Worker
from app.parsers.docx import DocxParser
from app.parsers.txt import TxtParser
from app.pipeline import JobSpec, PipelineError
from app.services import documents as docs
from app.services.runs import persist_result
from tests import filegen

ZWJ, ZWNJ = "‍", "‌"
HINDI = f"क्ष{ZWJ}ि नमस्ते दुनिया"
GUJARATI = f"નમસ્તે{ZWNJ} દુનિયા"
MIXED = f"Invoice INV-7 राशि ₹500 રકમ{ZWJ}"
SHY = "\u00ad"
# U+095B (precomposed za, an NFC composition exclusion) next to an already decomposed qa.
NUKTA = "\u095b\u0930\u0942\u0930\u0924 \u0915\u093c\u0932\u092e"


def spec_for(path: Path, extension: str, **limits: Any) -> JobSpec:
    return JobSpec(
        "r",
        path,
        extension,
        "",
        path.parent,
        Limits(worker_concurrency=1, ocr_threads_per_job=1, **limits),
        ("eng",),
    )


def parse_bytes(tmp_path: Path, data: bytes, extension: str, **limits: Any) -> ParsedDocument:
    path = tmp_path / f"f.{extension}"
    path.write_bytes(data)
    parser = TxtParser() if extension == "txt" else DocxParser()
    return parser.parse(spec_for(path, extension, **limits), lambda **_: None)


def real_docx(items: list[tuple[str, Any]], title: str | None = None) -> bytes:
    d = docx.Document()
    for kind, value in items:
        if kind == "heading":
            d.add_heading(value, level=1)
        elif kind == "para":
            d.add_paragraph(value)
        elif kind == "table":
            t = d.add_table(rows=len(value), cols=len(value[0]))
            for r, row in enumerate(value):
                for c, cell in enumerate(row):
                    t.cell(r, c).text = cell
    if title:
        d.core_properties.title = title
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# --- TXT ----------------------------------------------------------------------------------


def test_txt_paragraphs_line_ranges_and_rules(tmp_path: Path) -> None:
    doc = parse_bytes(tmp_path, b"\xef\xbb\xbfone\r\ntwo  \r\n\r\n\r\nthree\rfour\n", "txt")
    blocks = doc.pages[0].blocks
    assert [b.original_text for b in blocks] == ["one\ntwo  ", "three\nfour"]
    assert [b.source_location for b in blocks] == [
        {"line_start": 1, "line_end": 2},
        {"line_start": 5, "line_end": 6},
    ]
    assert doc.warnings == [{"code": "parser_rules", "rules": ["strip_bom", "normalize_newlines"]}]
    assert {"code": "no_page_model", "detail": "plain text has no pages"} in doc.pages[0].warnings


@pytest.mark.parametrize("text", [HINDI, GUJARATI, MIXED])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_txt_round_trips_indic_code_points(tmp_path: Path, text: str, encoding: str) -> None:
    """AC-2.3.1 (TXT): every code point, including ZWJ/ZWNJ, survives exactly."""
    doc = parse_bytes(tmp_path, f"{text}\n\n{text}".encode(encoding), "txt")
    assert [b.original_text for b in doc.pages[0].blocks] == [text, text]


def test_txt_whitespace_only_is_honest_empty_page(tmp_path: Path) -> None:
    doc = parse_bytes(tmp_path, b"   \n\t\n", "txt")
    page = doc.pages[0]
    assert (page.blocks, page.text_source) == ([], "none")
    assert {"code": "no_text"} in page.warnings


def test_txt_invalid_encoding(tmp_path: Path) -> None:
    with pytest.raises(PipelineError) as exc:
        parse_bytes(tmp_path, "café".encode("latin-1"), "txt")
    assert exc.value.code == "invalid_encoding"


# --- DOCX ---------------------------------------------------------------------------------


def test_docx_body_order_and_table(tmp_path: Path) -> None:
    """AC-2.3.2: heading, paragraph, table, paragraph, in body order."""
    data = real_docx(
        [
            ("heading", "Summary"),
            ("para", "First paragraph."),
            ("table", [["Item", "Qty"], ["Pen", "2"]]),
            ("para", "Closing paragraph."),
        ],
        title="Synthetic report",
    )
    doc = parse_bytes(tmp_path, data, "docx")
    blocks = doc.pages[0].blocks
    assert [b.block_type for b in blocks] == ["heading", "paragraph", "table", "paragraph"]
    assert blocks[2].table_data == [["Item", "Qty"], ["Pen", "2"]]
    assert blocks[2].original_text == "Item\tQty\nPen\t2"
    indexes = [b.source_location["body_index"] for b in blocks]
    assert indexes == sorted(indexes)
    assert blocks[2].source_location | {"body_index": 0} == {
        "body_index": 0,
        "table": 0,
        "rows": 2,
        "cols": 2,
    }
    assert doc.metadata["title"] == "Synthetic report"
    assert {"code": "docx_no_page_model"} in doc.pages[0].warnings


@pytest.mark.parametrize("text", [HINDI, GUJARATI, MIXED])
def test_docx_round_trips_indic_code_points(tmp_path: Path, text: str) -> None:
    """AC-2.3.1 (DOCX)."""
    doc = parse_bytes(tmp_path, real_docx([("para", text), ("table", [[text]])]), "docx")
    assert [b.original_text for b in doc.pages[0].blocks] == [text, text]


def test_docx_unknown_body_elements_are_reported(tmp_path: Path) -> None:
    body = (
        "<w:p><w:r><w:t>kept</w:t></w:r></w:p>"
        "<w:sdt><w:sdtContent><w:p><w:r><w:t>in a content control</w:t></w:r></w:p>"
        "</w:sdtContent></w:sdt>"
    )
    doc = parse_bytes(tmp_path, filegen.raw_docx(body), "docx")
    assert [b.original_text for b in doc.pages[0].blocks] == ["kept"]
    assert {"code": "docx_unsupported_elements", "count": 1} in doc.pages[0].warnings


@pytest.mark.parametrize(
    "data",
    [
        filegen.raw_docx("<w:p><w:r><w:t>unclosed"),  # broken XML
        filegen.raw_docx("<w:p/>")[:-40],  # truncated ZIP (normally refused at upload)
        filegen.plain_zip(),  # not a Word package at all
    ],
    ids=["broken_xml", "truncated_zip", "not_docx"],
)
def test_malformed_docx(tmp_path: Path, data: bytes) -> None:
    with pytest.raises(PipelineError) as exc:
        parse_bytes(tmp_path, data, "docx")
    assert exc.value.code == "malformed_docx"


def test_docx_external_entities_are_not_resolved(tmp_path: Path) -> None:
    """XXE: a DOCTYPE entity pointing at a local file must never pull its content in."""
    secret = tmp_path / "secret.txt"
    secret.write_text("XXE-SECRET")
    xml = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file://'
        + str(secret)
        + '"><!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
    )
    data = filegen.raw_docx("<w:p><w:r><w:t>&x;&lol2;</w:t></w:r></w:p>", prolog=xml)
    try:
        doc = parse_bytes(tmp_path, data, "docx")
        text = " ".join(b.original_text for b in doc.pages[0].blocks)
    except PipelineError as exc:
        text = exc.code  # refusing the document is also safe
    assert "XXE-SECRET" not in text
    assert "lollol" not in text


def test_text_limit(tmp_path: Path) -> None:
    from app.pipeline import process

    path = tmp_path / "f.txt"
    path.write_bytes(b"x" * 50)
    with pytest.raises(PipelineError) as exc:
        process(spec_for(path, "txt", max_extracted_chars_per_document=10), lambda **_: None)
    assert exc.value.code == "text_limit_exceeded"


# --- End to end through the worker child and the API --------------------------------------


@pytest.fixture
def live(migrated: Settings) -> Iterator[TestClient]:
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client
    assert list((migrated.data_dir / "tmp").iterdir()) == []


def process_upload(client: TestClient, name: str, data: bytes) -> dict[str, Any]:
    r = client.post("/api/documents", files={"file": (name, data, "application/octet-stream")})
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    end = time.monotonic() + 60
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in TERMINAL:
            return run  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("run did not finish")


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("hi.txt", f"{HINDI}\n\n{MIXED}".encode(), [HINDI, MIXED]),
        ("gu.docx", real_docx([("para", GUJARATI), ("para", MIXED)]), [GUJARATI, MIXED]),
        ("nukta.txt", f"{NUKTA}{SHY}".encode(), [f"{NUKTA}{SHY}"]),
    ],
)
def test_end_to_end_round_trip_and_provenance(
    live: TestClient, name: str, data: bytes, expected: list[str]
) -> None:
    """AC-2.3.1 / SPEC AC-2.1 (TXT, DOCX) and AC-3.1 through the real child and the API."""
    run = process_upload(live, name, data)
    assert (run["status"], run["page_count"]) == ("completed", 1)
    assert run["components"]["normalizer"] == "saarthi-norm/1"
    assert run["components"]["normalization_applied"] is True
    assert run["components"]["language_detector"]["name"] == "py3langid"
    pages = live.get(f"/api/runs/{run['id']}/pages").json()
    assert [(p["page_number"], p["block_count"], p["text_source"]) for p in pages] == [
        (1, len(expected), "native")
    ]
    page = live.get(f"/api/runs/{run['id']}/pages/1").json()
    originals = [b["original_text"] for b in page["blocks"]]
    assert [o.encode() for o in originals] == [e.encode() for e in expected]  # byte-equal
    for b in page["blocks"]:
        original, normalized = b["original_text"], b["normalized_text"]
        assert normalized == normalize(original).text
        for mark in (ZWJ, ZWNJ):  # kept by code point
            assert normalized.count(mark) == original.count(mark)
        # Canonically equivalent to the source apart from the removed soft hyphen.
        nfd = unicodedata.normalize
        assert nfd("NFD", normalized) == nfd("NFD", original.replace(SHY, ""))
        assert SHY not in normalized
    assert all(b["source_location"] for b in page["blocks"])
    assert live.get(f"/api/runs/{run['id']}/pages/2").status_code == 404


def test_malformed_docx_fails_run_and_keeps_document(live: TestClient) -> None:
    """AC-2.3.3."""
    data = filegen.raw_docx("<w:p><w:r><w:t>unclosed")
    run = process_upload(live, "bad.docx", data)
    assert (run["status"], run["error_code"], run["attempts"]) == ("failed", "malformed_docx", 1)
    assert live.get(f"/api/documents/{run['document_id']}").status_code == 200
    assert live.get(f"/api/runs/{run['id']}/pages").json() == []


def test_persistence_is_atomic(migrated: Settings, session: Session) -> None:
    """AC-2.3.4: a failure after pages were flushed leaves zero pages."""
    result = docs.ingest(session, migrated, io.BytesIO(b"a\n\nb\n\nc"), "a.txt", None)
    assert result.run is not None
    run_id = result.run.id
    flushed: list[int] = []

    def fail_after_flush(s: Session, run: ProcessingRun, data: dict[str, Any]) -> Any:
        persist_result(s, run, data)
        flushed.append(s.scalar(select(func.count()).select_from(Page)) or 0)
        raise RuntimeError("injected failure part-way through persistence")

    engine = make_engine(migrated.data_dir)
    settings = migrated.model_copy(
        update={"limits": Limits(worker_concurrency=1, ocr_threads_per_job=1)}
    )
    worker = Worker(
        sessionmaker(engine, expire_on_commit=False),
        settings,
        persist=fail_after_flush,
        poll_seconds=0.05,
    )
    worker.start()
    try:
        status: Callable[[], RunStatus] = lambda: (  # noqa: E731
            session.expire_all() or session.get_one(ProcessingRun, run_id).status
        )
        end = time.monotonic() + 60
        while status() not in TERMINAL and time.monotonic() < end:
            time.sleep(0.05)
    finally:
        worker.stop()
        engine.dispose()
    assert flushed == [1]  # pages really were written inside the transaction
    assert session.scalar(select(func.count()).select_from(Page)) == 0
    run = session.get_one(ProcessingRun, run_id)
    assert (run.status, run.error_code) == (RunStatus.FAILED, "internal_error")


def test_pages_of_unknown_run_is_404(client: TestClient) -> None:
    assert client.get("/api/runs/nope/pages").status_code == 404
    assert client.get("/api/runs/nope/pages/1").status_code == 404
    assert client.get("/api/runs/nope/pages/0").status_code == 422
