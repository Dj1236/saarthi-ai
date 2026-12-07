"""PDF parsing (PR 2.4, AC-2.4.1..4) and page previews (D5). Fixtures are SYNTHETIC."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Limits, Settings
from app.domain import ParsedDocument
from app.main import create_app
from app.orchestration.states import TERMINAL
from app.parsers import pdf as pdf_mod
from app.parsers.pdf import PdfParser
from app.parsers.quality import needs_ocr, text_quality
from app.pipeline import JobSpec, PipelineError
from tests import filegen

NATIVE_3 = filegen.make_pdf(
    [
        {"paragraphs": [["Invoice INV-2026-001", "Date 07 Dec 2026"], ["Total due: 500 INR"]]},
        {"paragraphs": [["Page two body text for the synthetic document."]]},
        {"table": [["Item", "Qty"], ["Pen", "2"]]},
    ]
)
MIXED = filegen.make_pdf(
    [
        {"paragraphs": [["Native page one with enough text to be trusted."]]},
        {"image": True},
        {"paragraphs": [["Native page three with enough text as well."]]},
    ]
)


NO_TESSERACT = "saarthi-test-missing-tesseract"


def parse(
    tmp_path: Path, data: bytes, *, tesseract_cmd: str = NO_TESSERACT, **limits: Any
) -> ParsedDocument:
    path = tmp_path / "f.pdf"
    path.write_bytes(data)
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    spec = JobSpec(
        "r",
        path,
        "pdf",
        "application/pdf",
        scratch,
        Limits(worker_concurrency=1, ocr_threads_per_job=1, **limits),
        ("eng",),
        tesseract_cmd=tesseract_cmd,
    )
    return PdfParser().parse(spec, lambda **_: None)


def test_native_pdf_pages_blocks_and_boxes(tmp_path: Path) -> None:
    """AC-2.4.1."""
    doc = parse(tmp_path, NATIVE_3)
    assert [p.page_number for p in doc.pages] == [1, 2, 3]
    for page in doc.pages:
        assert (page.text_source, page.ocr_status, page.needs_ocr) == (
            "native",
            "not_needed",
            False,
        )
        assert (page.unit, page.width, page.height) == ("pt", 612.0, 792.0)
        assert page.blocks
        for block in page.blocks:
            assert block.bbox is not None
            assert len(block.bbox) == 4
            assert block.source_location["page"] == page.page_number
            assert block.extraction_method == "native_pdf"
    first = doc.pages[0].blocks
    assert [b.original_text for b in first] == [
        "Invoice INV-2026-001\nDate 07 Dec 2026",
        "Total due: 500 INR",
    ]
    table = doc.pages[2].blocks[0]
    assert (table.block_type, table.table_data) == ("table", [["Item", "Qty"], ["Pen", "2"]])
    assert (tmp_path / "scratch" / "derived" / "page-3.png").is_file()


def test_scanned_page_needs_ocr_and_is_not_empty(tmp_path: Path) -> None:
    """AC-2.4.2: an image-only page is routed to OCR, never reported as an empty page.
    No engine here (AC-2.5.3): the page says so instead of pretending to be empty."""
    doc = parse(tmp_path, MIXED)
    scanned = doc.pages[1]
    assert scanned.needs_ocr is True
    assert scanned.ocr_status == "unavailable"
    assert {"code": "no_text"} not in scanned.warnings
    assert [p.needs_ocr for p in doc.pages] == [False, True, False]


def test_blank_page_without_images_is_reported_as_no_text(tmp_path: Path) -> None:
    doc = parse(tmp_path, filegen.make_pdf([{}]))
    assert doc.pages[0].needs_ocr is False
    assert {"code": "no_text"} in doc.pages[0].warnings


@pytest.mark.parametrize(
    ("data", "limits", "code"),
    [
        (filegen.make_pdf([{"paragraphs": [["x"]]}], encrypted=True), {}, "encrypted_pdf"),
        (NATIVE_3[: len(NATIVE_3) // 2], {}, "malformed_pdf"),
        (NATIVE_3[:60], {}, "malformed_pdf"),
        (filegen.make_pdf([{}] * 301), {}, "too_many_pages"),
        (filegen.make_pdf([{}] * 4), {"max_pdf_pages": 3}, "too_many_pages"),
    ],
    ids=["encrypted", "truncated_half", "truncated_header", "301_pages", "over_custom_limit"],
)
def test_rejected_pdfs(tmp_path: Path, data: bytes, limits: dict[str, int], code: str) -> None:
    """AC-2.4.3."""
    with pytest.raises(PipelineError) as exc:
        parse(tmp_path, data, **limits)
    assert exc.value.code == code


def test_page_limit_checked_before_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def must_not_parse(*_: Any) -> Any:
        raise AssertionError("page parsed before the page limit was enforced")

    monkeypatch.setattr(pdf_mod, "_parse_page", must_not_parse)
    with pytest.raises(PipelineError):
        parse(tmp_path, filegen.make_pdf([{}] * 301))


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ("Clean native text that is long enough to be trusted.", False),
        ("(cid:12)(cid:7)(cid:44) (cid:9)(cid:10)(cid:11)(cid:12)(cid:13) abc", True),
        (" private use area glyphs ", True),
        ("����� replacement chars ����", True),
        # Unmapped glyphs from Chromium's Indic PDFs: few, but proof of a broken text layer.
        ("शाखा प्रबंधक \x00ामीण सहकारी ब\x00क उदयपुर और भी बहुत सारा पाठ", True),
    ],
)
def test_quality_heuristic_flags_garbled_text(text: str, flagged: bool) -> None:
    """AC-2.4.4."""
    assert needs_ocr(text, has_images=False) is flagged
    quality = text_quality(text)
    assert quality is not None
    assert (quality < 1.0) is flagged


def test_quality_of_no_text_is_unknown() -> None:
    assert text_quality("  \n ") is None
    assert needs_ocr("", has_images=True) is True  # scanned
    assert needs_ocr("", has_images=False) is False  # truly blank


def test_one_bad_page_keeps_the_others(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = pdf_mod._parse_page

    def flaky(page: Any, number: int) -> Any:
        if number == 2:
            raise ValueError("hostile page")
        return real(page, number)

    monkeypatch.setattr(pdf_mod, "_parse_page", flaky)
    doc = parse(tmp_path, NATIVE_3)
    assert [bool(p.blocks) for p in doc.pages] == [True, False, True]
    assert doc.pages[1].warnings[0] == {"code": "page_parse_failed", "exception": "ValueError"}
    assert doc.pages[1].needs_ocr is True


def test_huge_page_preview_is_downscaled_within_pixel_limits(tmp_path: Path) -> None:
    data = filegen.make_pdf([{"paragraphs": [["big page"]]}], size=(14000, 14000))
    doc = parse(tmp_path, data, max_image_pixels=1_000_000)
    assert {"code": "preview_downscaled"} in doc.pages[0].warnings
    with Image.open(tmp_path / "scratch" / "derived" / "page-1.png") as img:
        assert img.width * img.height <= 1_000_000


# --- End to end ---------------------------------------------------------------------------


@pytest.fixture
def live(migrated: Settings) -> Iterator[TestClient]:
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "tesseract_cmd": NO_TESSERACT,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client
    assert list((migrated.data_dir / "tmp").iterdir()) == []


def run_pdf(client: TestClient, data: bytes) -> dict[str, Any]:
    r = client.post("/api/documents", files={"file": ("a.pdf", data, "application/pdf")})
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    end = time.monotonic() + 60
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in TERMINAL:
            return run  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_mixed_pdf_end_to_end_with_previews(live: TestClient, migrated: Settings) -> None:
    run = run_pdf(live, MIXED)
    # AC-2.5.3: OCR engine unavailable. Native pages are kept; the run is partial.
    assert (run["status"], run["page_count"]) == ("partially_completed", 3)
    pages = live.get(f"/api/runs/{run['id']}/pages").json()
    assert [(p["text_source"], p["ocr_status"], p["has_image"]) for p in pages] == [
        ("native", "not_needed", True),
        ("none", "unavailable", True),
        ("native", "not_needed", True),
    ]
    image = live.get(f"/api/runs/{run['id']}/pages/2/image")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert image.content.startswith(b"\x89PNG")
    assert live.get(f"/api/runs/{run['id']}/pages/9/image").status_code == 404


def test_encrypted_pdf_fails_run_without_retry(live: TestClient) -> None:
    run = run_pdf(live, filegen.make_pdf([{"paragraphs": [["x"]]}], encrypted=True))
    assert (run["status"], run["error_code"], run["attempts"]) == ("failed", "encrypted_pdf", 1)
    assert live.get("/api/health").status_code == 200


def test_text_run_has_no_preview(live: TestClient) -> None:
    r = live.post("/api/documents", files={"file": ("a.txt", b"hello", "text/plain")})
    run_id = r.json()["run"]["id"]
    end = time.monotonic() + 60
    while live.get(f"/api/runs/{run_id}").json()["status"] not in TERMINAL:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert live.get(f"/api/runs/{run_id}/pages/1/image").status_code == 404
