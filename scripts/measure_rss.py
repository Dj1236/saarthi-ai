"""Peak resident memory (RSS) of the job child and of Tesseract (PR 2.7, docs/LIMITS.md).

Every input is SYNTHETIC. Each run goes through the real ``run_child`` spawn child, the
same code path the worker uses, with ``app.pipeline.process`` wrapped by ``measured``.
Inside the job child, after parsing, the wrapper reads the kernel's peak counters:

- ``getrusage(RUSAGE_SELF).ru_maxrss``: peak RSS of the job child itself.
- ``getrusage(RUSAGE_CHILDREN).ru_maxrss``: peak RSS of the **largest** single process
  the child waited for, that is the largest Tesseract run. It is a maximum, not a sum.

These are kernel high-water marks, so a short peak cannot be missed between samples.
Tesseract runs one page at a time and the job child waits for it, so the job's process
tree never holds more than ``self + tesseract`` at once; that sum is reported as an upper
bound, not as a measured simultaneous value. Resident, not virtual, memory is measured.

Run from the repo root:
    uv run --project backend python scripts/measure_rss.py [--runs 3]
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import platform
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(Path(__file__).parent)]

from app.config import Limits, Settings  # noqa: E402
from app.orchestration.runner import run_child  # noqa: E402
from app.pipeline import JobSpec, Report  # noqa: E402

DATA = ROOT / "data/evaluation/ocr"
OUT = ROOT / "docs/measurements"
MIB = 1024 * 1024


def _maxrss(who: int) -> int:
    value = resource.getrusage(who).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024  # Linux reports KiB


def measured(spec: JobSpec, report: Report) -> dict[str, Any]:
    """Runs inside the job child: the real pipeline, then the kernel peak counters."""
    from app.pipeline import process

    before = _maxrss(resource.RUSAGE_SELF)
    doc = process(spec, report)
    after_process = _maxrss(resource.RUSAGE_SELF)
    extract_s, fields = _extract(doc)
    return {
        "child_baseline_bytes": before,
        "child_process_peak_bytes": after_process,
        "child_peak_bytes": _maxrss(resource.RUSAGE_SELF),
        "extract_seconds": extract_s,
        "extract_fields": fields,
        "tesseract_peak_bytes": _maxrss(resource.RUSAGE_CHILDREN),
        "pages": len(doc["pages"]),
        "ocr_pages": sum(1 for p in doc["pages"] if p["ocr_status"] == "done"),
        "ocr_statuses": sorted({p["ocr_status"] for p in doc["pages"]}),
    }


def _a4_scan_pdf(pages: int) -> bytes:
    """A multi-page grayscale 300 DPI A4 'scan' built from the committed eval PNGs."""
    from PIL import Image

    sources = sorted(DATA.glob("*.png"))
    sheets = []
    for i in range(pages):
        sheet = Image.new("L", (2480, 3508), 255)
        with Image.open(sources[i % len(sources)]) as src:
            sheet.paste(src.convert("L"), (0, 0))
        sheets.append(sheet)
    buf = io.BytesIO()
    sheets[0].save(buf, "PDF", resolution=300, save_all=True, append_images=sheets[1:])
    return buf.getvalue()


def _large_png(limits: Limits) -> bytes:
    """A PNG just under ``max_image_pixels``, tiled from the eval PNGs (worst case)."""
    from PIL import Image

    width = 7000
    height = limits.max_image_pixels // width
    canvas = Image.new("L", (width, height), 255)
    sources = sorted(DATA.glob("*.png"))
    x = y = 0
    for i in range(10_000):
        with Image.open(sources[i % len(sources)]) as src:
            tile = src.convert("L")
        if x + tile.width > width:
            x, y = 0, y + tile.height
        if y + tile.height > height:
            break
        canvas.paste(tile, (x, y))
        x += tile.width
    buf = io.BytesIO()
    canvas.save(buf, "PNG")
    return buf.getvalue()


def _docx(paragraphs: int) -> bytes:
    import docx

    document = docx.Document()
    for i in range(paragraphs):
        document.add_paragraph(f"SYNTHETIC paragraph {i}: कुल राशि ₹500 / કુલ રકમ ₹500 / total.")
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def _extract(doc: dict[str, Any]) -> tuple[float, int]:
    """M4: the rule-based invoice extraction over the parsed blocks, in this same child. The
    worker runs it as a separate job, so the peak measured here is an upper bound for it."""
    import importlib.util

    from app.extraction.engine import SourceBlock, extract_rule_based
    from app.extraction.schema import SchemaDefinition

    seed = next((ROOT / "backend/app/db/migrations/versions").glob("*_seed_extraction_schemas.py"))
    loader = importlib.util.spec_from_file_location("seed", seed)
    assert loader and loader.loader
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    invoice = next(d for d in module.SEEDS.values() if d["name"] == "invoice")
    blocks = [
        SourceBlock(f"{p['page_number']}-{i}", p["page_number"], b["normalized_text"] or "",
                    b["confidence"], b["table_data"], b["original_text"])
        for p in doc["pages"] for i, b in enumerate(p["blocks"])
    ]  # fmt: skip
    t0 = time.perf_counter()
    out = extract_rule_based(SchemaDefinition.model_validate(invoice), blocks)
    return round(time.perf_counter() - t0, 3), len(out["fields"])


def _docx_table(rows: int) -> bytes:
    import docx

    document = docx.Document()
    document.add_paragraph("SYNTHETIC invoice, table-heavy. Invoice No: INV-0001")
    table = document.add_table(rows=rows + 1, cols=3)
    for c, head in enumerate(["Description", "Qty", "Amount"]):
        table.cell(0, c).text = head
    for r in range(1, rows + 1):
        for c, cell in enumerate((f"Item {r} / वस्तु {r}", str(r % 9 + 1), f"{r * 10}.00")):
            table.cell(r, c).text = cell
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def inputs(limits: Limits) -> list[tuple[str, str, str, bytes]]:
    """(name, extension, detected MIME, bytes). All SYNTHETIC."""
    line = "SYNTHETIC line: invoice total 500 INR / कुल राशि ५०० / કુલ રકમ ૫૦૦\n"
    return [
        ("txt-1mib", "txt", "text/plain", (line * (MIB // len(line.encode()) + 1)).encode()),
        (
            "docx-2000-paragraphs",
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            _docx(2000),
        ),
        (
            "docx-table-500-rows",
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            _docx_table(500),
        ),
        ("pdf-native-en", "pdf", "application/pdf", (DATA / "en-report.native.pdf").read_bytes()),
        (
            "pdf-native-hi (routed to OCR)",
            "pdf",
            "application/pdf",
            (DATA / "hi-report.native.pdf").read_bytes(),
        ),
        (
            "pdf-scan-clean-en+gu",
            "pdf",
            "application/pdf",
            (DATA / "en-gu-invoice.scan-clean.pdf").read_bytes(),
        ),
        (
            "pdf-scan-degraded-hi",
            "pdf",
            "application/pdf",
            (DATA / "hi-letter.scan-degraded.pdf").read_bytes(),
        ),
        ("pdf-scan-a4-300dpi-50-pages", "pdf", "application/pdf", _a4_scan_pdf(50)),
        ("png-gu", "png", "image/png", (DATA / "gu-form.png").read_bytes()),
        ("jpeg-en+hi", "jpg", "image/jpeg", (DATA / "en-hi-invoice.jpg").read_bytes()),
        ("png-40mp-limit", "png", "image/png", _large_png(limits)),
    ]


def _git_sha() -> str:
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607 - dev tool only
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail on any failed run, a job bound at or above the 2 GiB RLIMIT_AS, a 50-page"
        " peak at or above NFR-3's 1.5 GB, or a 50-page run at or above the 120 s base timeout",
    )
    args = parser.parse_args()
    settings = Settings()
    limits = Limits(ocr_threads_per_job=2)
    tess = subprocess.run(  # noqa: S603 - fixed argv
        [settings.tesseract_cmd, "--version"], capture_output=True, text=True, check=True
    ).stdout.splitlines()[0]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for name, ext, mime, data in inputs(limits):
            path = Path(tmp) / f"input.{ext}"
            path.write_bytes(data)
            for run in range(1, args.runs + 1):
                scratch = Path(tmp) / f"job-{run}"
                scratch.mkdir()
                spec = JobSpec(
                    run_id=f"rss-{run}",
                    file_path=path,
                    extension=ext,
                    detected_mime=mime,
                    scratch_dir=scratch,
                    limits=limits,
                    ocr_languages=tuple(settings.ocr_languages),
                    tesseract_cmd=settings.tesseract_cmd,
                    tessdata_prefix=settings.tessdata_prefix,
                )
                t0 = time.perf_counter()
                outcome = run_child(
                    spec,
                    "measure_rss:measured",
                    timeout_for=limits.job_timeout_seconds,
                    should_cancel=lambda: False,
                    stopping=lambda: False,
                    on_progress=lambda _p: None,
                )
                row = {
                    "input": name,
                    "bytes": len(data),
                    "run": run,
                    "outcome": outcome.kind,
                    "seconds": round(time.perf_counter() - t0, 2),
                }
                row.update(outcome.data if outcome.kind == "result" else {"data": outcome.data})
                rows.append(row)
                print(json.dumps(row), flush=True)
                shutil.rmtree(scratch)
    result = {
        "note": "SYNTHETIC inputs. Kernel ru_maxrss high-water marks; see scripts/measure_rss.py",
        "date": dt.date.today().isoformat(),
        "commit": _git_sha(),
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": platform.python_version(),
        "tesseract": tess,
        "ocr_languages": settings.ocr_languages,
        "ocr_threads_per_job": limits.ocr_threads_per_job,
        "ocr_render_dpi": limits.ocr_render_dpi,
        "runs_per_input": args.runs,
        "rows": rows,
    }
    OUT.mkdir(exist_ok=True)
    target = OUT / f"rss-{result['date']}-{result['commit']}.json"
    target.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {target.relative_to(ROOT)}")
    if args.check:
        problems = check(rows, limits)
        for p in problems:
            print(f"GATE FAILED: {p}")
        if problems:
            sys.exit(1)
        print("gate passed")


def check(rows: list[dict[str, Any]], limits: Limits) -> list[str]:
    problems = []
    for r in rows:
        if r["outcome"] != "result":
            problems.append(f"{r['input']} run {r['run']}: {r['outcome']} {r.get('data')}")
            continue
        bound = r["child_peak_bytes"] + (r.get("tesseract_peak_bytes") or 0)
        if bound >= limits.child_memory_limit_bytes:
            problems.append(f"{r['input']}: job bound {bound} B >= RLIMIT_AS")
        if "50-pages" in r["input"]:
            if bound >= 1.5e9:
                problems.append(f"{r['input']}: peak {bound} B >= 1.5 GB (NFR-3)")
            if r["seconds"] >= limits.job_timeout_base_seconds:
                problems.append(f"{r['input']}: {r['seconds']} s >= base timeout")
    return problems


if __name__ == "__main__":
    main()
