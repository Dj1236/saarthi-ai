"""OCR adapter and image parser (PR 2.5, AC-2.5.1..5).

Fixtures in tests/fixtures/ocr are SYNTHETIC: rendered by scripts/fixtures/ocr_fixtures.mjs
from the text in ``*.truth.txt`` with the committed Noto fonts. Tests that need the real
engine skip when Tesseract is absent, except in CI (SAARTHI_REQUIRE_TESSERACT=1).
"""

from __future__ import annotations

import difflib
import io
import os
import shutil
import stat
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
from app.ocr import tesseract
from app.ocr.base import OcrError
from app.ocr.tesseract import TesseractEngine, parse_tsv
from app.orchestration.states import TERMINAL
from app.parsers.image import ImageParser
from app.parsers.pdf import PdfParser
from app.pipeline import JobSpec, PipelineError
from tests import filegen

FIXTURES = Path(__file__).parent / "fixtures" / "ocr"
MISSING = "saarthi-test-missing-tesseract"


def needs_tesseract() -> None:
    if shutil.which("tesseract") is None:
        if os.environ.get("SAARTHI_REQUIRE_TESSERACT") == "1":
            pytest.fail("tesseract required but not installed")
        pytest.skip("tesseract not installed on this machine")


def fake_tesseract(tmp_path: Path, action: str) -> str:
    """A stand-in CLI: answers the probe, then runs ``action`` for the OCR call."""
    script = tmp_path / "fake-tesseract"
    script.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  --version) echo 'tesseract 5.0.0';;\n"
        "  --list-langs) echo 'List of available languages in \"x\" (1):'; echo eng;;\n"
        f"  *) echo $$ > '{tmp_path}/ocr.pid'; {action};;\n"
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def spec_for(
    tmp_path: Path,
    data: bytes,
    ext: str,
    mime: str,
    *,
    cmd: str = "tesseract",
    langs: tuple[str, ...] = ("eng", "hin", "guj"),
    **limits: Any,
) -> JobSpec:
    path = tmp_path / f"input.{ext}"
    path.write_bytes(data)
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    return JobSpec(
        "r",
        path,
        ext,
        mime,
        scratch,
        Limits(worker_concurrency=1, ocr_threads_per_job=1, **limits),
        langs,
        tesseract_cmd=cmd,
    )


def parse_image(tmp_path: Path, data: bytes, mime: str = "image/png", **kw: Any) -> ParsedDocument:
    ext = "png" if mime == "image/png" else "jpg"
    return ImageParser().parse(spec_for(tmp_path, data, ext, mime, **kw), lambda **_: None)


def parse_pdf(tmp_path: Path, data: bytes, **kw: Any) -> ParsedDocument:
    spec = spec_for(tmp_path, data, "pdf", "application/pdf", **kw)
    return PdfParser().parse(spec, lambda **_: None)


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, " ".join(a.split()), " ".join(b.split())).ratio()


def page_text(doc: ParsedDocument, n: int = 1) -> str:
    return "\n".join(b.original_text for b in doc.pages[n - 1].blocks)


# --- TSV parsing -----------------------------------------------------------------------

TSV = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    "1\t1\t0\t0\t0\t0\t0\t0\t500\t200\t-1\t\n"
    "4\t1\t1\t1\t1\t0\t10\t20\t300\t30\t-1\t\n"
    "5\t1\t1\t1\t1\t1\t10\t20\t100\t30\t96.5\tTotal\n"
    "5\t1\t1\t1\t1\t2\t120\t22\t90\t28\t-1\t500\n"
    "5\t1\t1\t1\t1\t3\t220\t22\t90\t28\t50\t \n"
    "5\t1\t1\t1\t2\t1\t10\t60\t80\t30\tbad\tskip\n"
    "5\t1\t2\t1\t1\t1\t10\t100\t50\t30\t-1\tनमस्ते\n"
    "5\t1\t2\t1\t1\t1\t10\t100\n"
)


def test_tsv_words_grouped_into_lines_with_real_confidence() -> None:
    lines = parse_tsv(TSV)
    assert [line.text for line in lines] == ["Total 500", "नमस्ते"]
    first = lines[0]
    assert first.bbox == (10, 20, 210, 50)
    assert [w.confidence for w in first.words] == [0.965, None]  # -1 is "no confidence"
    assert first.confidence == pytest.approx(0.965)  # mean of known confidences only
    assert lines[1].confidence is None  # never invented


def test_tsv_empty_or_header_only() -> None:
    assert parse_tsv("") == []
    assert parse_tsv(TSV.splitlines()[0]) == []


# --- Engine invocation -----------------------------------------------------------------


def test_engine_unavailable_when_binary_missing() -> None:
    with pytest.raises(OcrError) as exc:
        TesseractEngine(MISSING, timeout=5, threads=1).recognize(b"x", ["eng"], None)
    assert exc.value.code == "unavailable"


@pytest.mark.parametrize("langs", [[], ["eng;rm"], ["../x"], ["a" * 33]])
def test_engine_rejects_odd_language_names(langs: list[str]) -> None:
    with pytest.raises(OcrError):
        TesseractEngine("tesseract", timeout=5, threads=1).recognize(b"x", langs, None)


def test_engine_failure_exit_code(tmp_path: Path) -> None:
    cmd = fake_tesseract(tmp_path, "cat >/dev/null; exit 1")
    with pytest.raises(OcrError) as exc:
        TesseractEngine(cmd, timeout=5, threads=1).recognize(b"png", ["eng"], None)
    assert exc.value.code == "failed"


def test_engine_output_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tesseract, "MAX_TSV_BYTES", 1000)
    cmd = fake_tesseract(tmp_path, "exec yes")
    with pytest.raises(OcrError) as exc:
        TesseractEngine(cmd, timeout=5, threads=1).recognize(b"png", ["eng"], None)
    assert exc.value.code == "failed"


def assert_dead(pid_file: Path) -> None:
    pid = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise AssertionError(f"OCR process {pid} still running")


def test_engine_timeout_kills_process(tmp_path: Path) -> None:
    cmd = fake_tesseract(tmp_path, "exec sleep 30")
    start = time.monotonic()
    with pytest.raises(OcrError) as exc:
        TesseractEngine(cmd, timeout=1, threads=1).recognize(b"png", ["eng"], None)
    assert exc.value.code == "timeout"
    assert time.monotonic() - start < 5
    assert_dead(tmp_path / "ocr.pid")


def test_engine_passes_thread_limit_and_reads_stdin(tmp_path: Path) -> None:
    cmd = fake_tesseract(
        tmp_path, f'echo "$OMP_THREAD_LIMIT $*" > "{tmp_path}/argv"; cat > "{tmp_path}/stdin"'
    )
    engine = TesseractEngine(cmd, timeout=5, threads=2)
    assert engine.recognize(b"PNGDATA", ["eng", "hin"], 300) == []
    assert (tmp_path / "argv").read_text().split() == (
        ["2", "stdin", "stdout", "-l", "eng+hin", "--psm", "3", "--dpi", "300", "tsv"]
    )
    assert (tmp_path / "stdin").read_bytes() == b"PNGDATA"


# --- Image parser ----------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["en", "hi", "gu"])
@pytest.mark.parametrize("ext", ["png", "jpg"])
def test_image_ocr_blocks_boxes_and_confidence(tmp_path: Path, lang: str, ext: str) -> None:
    """AC-2.5.1 on SYNTHETIC clean renders. Quality is measured properly in PR 2.6."""
    needs_tesseract()
    mime = "image/png" if ext == "png" else "image/jpeg"
    doc = parse_image(tmp_path, (FIXTURES / f"{lang}.{ext}").read_bytes(), mime)
    page = doc.pages[0]
    assert (page.text_source, page.ocr_status, page.unit) == ("ocr", "done", "px")
    assert page.blocks
    for block in page.blocks:
        assert block.extraction_method == "ocr_tesseract"
        assert block.block_type == "line"
        assert block.bbox is not None
        assert 0 <= block.bbox[0] < block.bbox[2] <= page.width
        assert block.confidence is not None
        assert 0 < block.confidence <= 1
        assert block.source_location["words"]
    truth = (FIXTURES / f"{lang}.truth.txt").read_text()
    assert similarity(page_text(doc), truth) > 0.9
    assert sorted(p.name for p in (tmp_path / "scratch").rglob("*")) == ["derived", "page-1.png"]


def test_exif_orientation_applied_before_ocr(tmp_path: Path) -> None:
    needs_tesseract()
    with Image.open(FIXTURES / "en.png") as src:
        upright = src.convert("RGB")
    # Stored rotated; EXIF orientation 6 tells viewers to rotate it back upright.
    stored = upright.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    stored.save(buf, "JPEG", quality=95, exif=exif)
    doc = parse_image(tmp_path, buf.getvalue(), "image/jpeg")
    page = doc.pages[0]
    assert (page.width, page.height) == (upright.width, upright.height)
    assert similarity(page_text(doc), (FIXTURES / "en.truth.txt").read_text()) > 0.9


def test_image_over_pixel_limit(tmp_path: Path) -> None:
    data = (FIXTURES / "en.png").read_bytes()
    with pytest.raises(PipelineError) as exc:
        parse_image(tmp_path, data, cmd=MISSING, max_image_pixels=1000)
    assert exc.value.code == "image_too_large"


def test_malformed_image(tmp_path: Path) -> None:
    with pytest.raises(PipelineError) as exc:
        parse_image(tmp_path, b"\x89PNG\r\n\x1a\n" + b"\0" * 64, cmd=MISSING)
    assert exc.value.code == "malformed_image"


def test_image_without_engine_is_unavailable_not_empty(tmp_path: Path) -> None:
    doc = parse_image(tmp_path, (FIXTURES / "en.png").read_bytes(), cmd=MISSING)
    page = doc.pages[0]
    assert (page.text_source, page.ocr_status, page.blocks) == ("none", "unavailable", [])


# --- Scanned PDFs ----------------------------------------------------------------------

SCAN = (FIXTURES / "en.png").read_bytes()
NATIVE_NATIVE_SCAN = filegen.make_pdf(
    [
        {"paragraphs": [["Native page one with enough text to be trusted."]]},
        {"paragraphs": [["Native page two with enough text to be trusted."]]},
        {"image": SCAN},
    ]
)


def test_scanned_pdf_page_is_ocred(tmp_path: Path) -> None:
    """AC-2.5.2."""
    needs_tesseract()
    doc = parse_pdf(tmp_path, NATIVE_NATIVE_SCAN)
    assert [p.text_source for p in doc.pages] == ["native", "native", "ocr"]
    assert [p.ocr_status for p in doc.pages] == ["not_needed", "not_needed", "done"]
    scanned = doc.pages[2]
    assert similarity(page_text(doc, 3), (FIXTURES / "en.truth.txt").read_text()) > 0.9
    for block in scanned.blocks:  # boxes in PDF points, inside the page
        assert block.bbox is not None
        assert 0 <= block.bbox[0] < block.bbox[2] <= scanned.width
        assert 0 <= block.bbox[1] < block.bbox[3] <= scanned.height
    # AC-2.5.5: only the previews are left in scratch; OCR used stdin/stdout.
    assert sorted(p.name for p in (tmp_path / "scratch" / "derived").iterdir()) == [
        "page-1.png",
        "page-2.png",
        "page-3.png",
    ]
    assert [p.name for p in (tmp_path / "scratch").iterdir()] == ["derived"]


def test_native_and_ocr_text_on_one_page_is_mixed(tmp_path: Path) -> None:
    needs_tesseract()
    doc = parse_pdf(tmp_path, filegen.make_pdf([{"paragraphs": [["Short"]], "image": SCAN}]))
    page = doc.pages[0]
    assert (page.text_source, page.ocr_status) == ("mixed", "done")
    assert {b.extraction_method for b in page.blocks} == {"native_pdf", "ocr_tesseract"}


def test_ocr_page_budget(tmp_path: Path) -> None:
    needs_tesseract()
    doc = parse_pdf(
        tmp_path,
        filegen.make_pdf([{"image": SCAN}, {"image": SCAN}]),
        max_ocr_pages_per_document=1,
    )
    assert [p.ocr_status for p in doc.pages] == ["done", "skipped_limit"]
    assert {"code": "ocr_page_limit"} in doc.pages[1].warnings


def test_ocr_timeout_fails_only_that_page(tmp_path: Path) -> None:
    """AC-2.5.4."""
    cmd = fake_tesseract(tmp_path, "exec sleep 30")
    doc = parse_pdf(tmp_path, NATIVE_NATIVE_SCAN, cmd=cmd, ocr_page_timeout_seconds=1)
    assert [p.text_source for p in doc.pages] == ["native", "native", "none"]
    assert doc.pages[2].ocr_status == "failed"
    assert {"code": "ocr_failed", "reason": "timeout"} in doc.pages[2].warnings
    assert_dead(tmp_path / "ocr.pid")


def test_missing_languages_are_reported(tmp_path: Path) -> None:
    cmd = fake_tesseract(tmp_path, "cat >/dev/null")  # knows only eng
    doc = parse_pdf(tmp_path, filegen.make_pdf([{"image": True}]), cmd=cmd)
    assert {"code": "ocr_languages_missing", "languages": ["hin", "guj"]} in doc.warnings
    assert doc.pages[0].ocr_status == "done"


# --- End to end (worker, spawned child) --------------------------------------------------


def live_client(migrated: Settings, **update: Any) -> TestClient:
    settings = migrated.model_copy(update={"worker_enabled": True, **update})
    return TestClient(create_app(settings), raise_server_exceptions=False)


def wait_run(client: TestClient, run_id: str) -> dict[str, Any]:
    end = time.monotonic() + 60
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in TERMINAL:
            return run  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("run did not finish")


@pytest.fixture
def ocr_live(migrated: Settings) -> Iterator[TestClient]:
    limits = Limits(worker_concurrency=1, ocr_threads_per_job=1)
    with live_client(migrated, limits=limits) as client:
        yield client
    assert list((migrated.data_dir / "tmp").iterdir()) == []


def test_end_to_end_scanned_pdf_and_image(ocr_live: TestClient) -> None:
    """AC-2.5.1/2 through the API: pages, provenance and the page image."""
    needs_tesseract()
    r = ocr_live.post(
        "/api/documents", files={"file": ("s.pdf", NATIVE_NATIVE_SCAN, "application/pdf")}
    )
    run = wait_run(ocr_live, r.json()["run"]["id"])
    assert run["status"] == "completed", run
    pages = ocr_live.get(f"/api/runs/{run['id']}/pages").json()
    assert [p["text_source"] for p in pages] == ["native", "native", "ocr"]

    r = ocr_live.post(
        "/api/documents",
        files={"file": ("g.jpg", (FIXTURES / "gu.jpg").read_bytes(), "image/jpeg")},
    )
    run = wait_run(ocr_live, r.json()["run"]["id"])
    assert run["status"] == "completed", run
    page = ocr_live.get(f"/api/runs/{run['id']}/pages/1").json()
    assert page["ocr_status"] == "done"
    assert all(b["confidence"] is not None for b in page["blocks"])
    image = ocr_live.get(f"/api/runs/{run['id']}/pages/1/image")
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")


def test_job_kill_also_kills_ocr_subprocess(migrated: Settings, tmp_path: Path) -> None:
    """The job child leads a process group; a timed-out job takes Tesseract with it."""
    cmd = fake_tesseract(tmp_path, "exec sleep 60")
    limits = Limits(
        worker_concurrency=1,
        ocr_threads_per_job=1,
        job_timeout_base_seconds=3,
        job_timeout_per_ocr_page_seconds=1,
        job_max_attempts=1,
    )
    with live_client(migrated, tesseract_cmd=cmd, limits=limits) as client:
        r = client.post(
            "/api/documents", files={"file": ("s.pdf", NATIVE_NATIVE_SCAN, "application/pdf")}
        )
        run = wait_run(client, r.json()["run"]["id"])
    assert (run["status"], run["error_code"]) == ("failed", "processing_timeout")
    assert_dead(tmp_path / "ocr.pid")
