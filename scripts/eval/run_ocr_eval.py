"""OCR evaluation runner (PR 2.6, AC-2.6.2). Every input is SYNTHETIC.

Runs the real Saarthi parsers (the same code the worker child runs) in-process over
``data/evaluation/ocr`` and writes raw per-sample results plus aggregates to
``docs/evaluation/results/<date>-<sha>.json``. ``--summary FILE`` prints the Markdown
tables for an existing results file; docs/evaluation/README.md embeds exactly that
output, and a test checks they match.

Run from the repo root:
    uv run --project backend python scripts/eval/run_ocr_eval.py
"""

from __future__ import annotations

import datetime as dt
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(Path(__file__).parent)]

from metrics import char_errors, rate, word_errors  # noqa: E402

DATA = ROOT / "data/evaluation/ocr"
COMBINED = ("eng", "hin", "guj")
ORACLE = {
    "en": ("eng",),
    "hi": ("hin",),
    "gu": ("guj",),
    "en+hi": ("eng", "hin"),
    "en+gu": ("eng", "guj"),
}
# variant -> (file suffix, extension, MIME, block source measured)
VARIANTS = {
    "native_pdf": (".native.pdf", "pdf", "application/pdf", "native_pdf"),
    "scan_clean_pdf": (".scan-clean.pdf", "pdf", "application/pdf", "ocr_tesseract"),
    "scan_degraded_pdf": (".scan-degraded.pdf", "pdf", "application/pdf", "ocr_tesseract"),
    "png": (".png", "png", "image/png", "ocr_tesseract"),
    "jpeg_q70": (".jpg", "jpg", "image/jpeg", "ocr_tesseract"),
}
LANG_ORDER = ["en", "hi", "gu", "en+hi", "en+gu"]


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed argv
        ["git", *args],  # noqa: S607 - git from PATH, dev tool only
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def run_sample(truth: dict[str, Any], variant: str, languages: tuple[str, ...]) -> dict[str, Any]:
    from app.config import Limits
    from app.parsers.registry import parser_for
    from app.pipeline import JobSpec, PipelineError

    suffix, ext, mime, source = VARIANTS[variant]
    reference = "\n".join(truth["lines"])
    row: dict[str, Any] = {
        "id": truth["id"],
        "language": truth["language"],
        "doc_type": truth["doc_type"],
        "variant": variant,
        "ocr_languages": "+".join(languages),
    }
    with tempfile.TemporaryDirectory() as scratch:
        spec = JobSpec(
            truth["id"],
            DATA / f"{truth['id']}{suffix}",
            ext,
            mime,
            Path(scratch),
            Limits(worker_concurrency=1, ocr_threads_per_job=1),
            languages,
        )
        parser = parser_for(spec)
        if parser is None:
            sys.exit(f"no parser for {spec.file_path.name}")
        start = time.perf_counter()
        try:
            doc = parser.parse(spec, lambda **_: None)
        except PipelineError as exc:
            return {**row, "error": exc.code, "seconds": time.perf_counter() - start}
        seconds = time.perf_counter() - start
    page = doc.pages[0]
    prediction = "\n".join(
        b.original_text for p in doc.pages for b in p.blocks if b.extraction_method == source
    )
    char_e, char_n = char_errors(prediction, reference)
    word_e, word_n = word_errors(prediction, reference)
    extra: dict[str, Any] = {}
    if variant == "native_pdf" and page.ocr_status == "done":
        # The page was routed to OCR as well: measure the OCR text the app also stores.
        ocr_text = "\n".join(
            b.original_text for b in page.blocks if b.extraction_method == "ocr_tesseract"
        )
        ocr_e, _ = char_errors(ocr_text, reference)
        ocr_we, _ = word_errors(ocr_text, reference)
        extra = {"routed_ocr_char_edits": ocr_e, "routed_ocr_word_edits": ocr_we}
    return {
        **row,
        "error": None,
        "seconds": round(seconds, 3),
        "text_source": page.text_source,
        "ocr_status": page.ocr_status,
        "needs_ocr": page.needs_ocr,
        "native_text_quality": page.native_text_quality,
        "char_edits": char_e,
        "ref_chars": char_n,
        "word_edits": word_e,
        "ref_words": word_n,
        "cer": rate(char_e, char_n),
        "wer": rate(word_e, word_n),
        "prediction": prediction,
        **extra,
    }


def aggregate(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for s in samples:
        config = "combined" if s["ocr_languages"] == "+".join(COMBINED) else "oracle"
        groups.setdefault((s["language"], s["variant"], config), []).append(s)
    out = []
    for (language, variant, config), rows in groups.items():
        ok = [r for r in rows if r["error"] is None]
        chars = sum(r["ref_chars"] for r in ok)
        words = sum(r["ref_words"] for r in ok)
        routed = [r for r in ok if "routed_ocr_char_edits" in r]
        routed_chars = sum(r["ref_chars"] for r in routed)
        routed_words = sum(r["ref_words"] for r in routed)
        out.append(
            {
                "language": language,
                "variant": variant,
                "config": config,
                "n": len(rows),
                "failures": len(rows) - len(ok),
                "cer": round(sum(r["char_edits"] for r in ok) / chars, 4) if chars else None,
                "wer": round(sum(r["word_edits"] for r in ok) / words, 4) if words else None,
                "routed_to_ocr": sum(1 for r in ok if r["needs_ocr"]),
                "routed_ocr_cer": round(
                    sum(r["routed_ocr_char_edits"] for r in routed) / routed_chars, 4
                )
                if routed_chars
                else None,
                "routed_ocr_wer": round(
                    sum(r["routed_ocr_word_edits"] for r in routed) / routed_words, 4
                )
                if routed_words
                else None,
                "median_seconds": round(statistics.median(r["seconds"] for r in rows), 3),
                "max_seconds": round(max(r["seconds"] for r in rows), 3),
            }
        )
    key = {v: i for i, v in enumerate(VARIANTS)}
    return sorted(
        out, key=lambda a: (LANG_ORDER.index(a["language"]), key[a["variant"]], a["config"])
    )


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def render_summary(results: dict[str, Any]) -> str:
    env = results["environment"]
    lines = [
        f"Results file: `docs/evaluation/results/{results['file']}`  ",
        f"Run: {env['date']} at commit `{env['git_sha']}` on {env['machine']}, "
        f"Tesseract {env['tesseract']}. {results['sample_count']} samples, "
        "all SYNTHETIC. **Preliminary** (n < 100).",
        "",
        "| Language | Source | OCR languages | n | Failures | CER | WER "
        "| Routed to OCR | Median s | Max s |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for a in results["aggregates"]:
        langs = "—" if a["variant"] == "native_pdf" else a["config"]
        lines.append(
            f"| {a['language']} | {a['variant']} | {langs} | {a['n']} | {a['failures']} "
            f"| {_pct(a['cer'])} | {_pct(a['wer'])} | {a['routed_to_ocr']} "
            f"| {a['median_seconds']:.2f} | {a['max_seconds']:.2f} |"
        )
    routed = [
        a
        for a in results["aggregates"]
        if a["variant"] == "native_pdf" and a.get("routed_ocr_cer") is not None
    ]
    if routed:
        lines += [
            "",
            "Native PDFs whose pages were routed to OCR: the OCR text stored next to the "
            "native text (combined OCR languages).",
            "",
            "| Language | Routed / n | Native CER | OCR CER | Native WER | OCR WER |",
            "|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {a['language']} | {a['routed_to_ocr']}/{a['n']} | {_pct(a['cer'])} "
            f"| {_pct(a['routed_ocr_cer'])} | {_pct(a['wer'])} | {_pct(a['routed_ocr_wer'])} |"
            for a in routed
        ]
    return "\n".join(lines) + "\n"


def main() -> None:
    from app.ocr.tesseract import probe

    found = probe("tesseract", list(COMBINED))
    if found.status != "available":
        sys.exit(f"tesseract with eng+hin+guj is required: {found}")
    truths = [json.loads(p.read_text("utf-8")) for p in sorted(DATA.glob("*.truth.json"))]
    samples = []
    for truth in truths:
        for variant in VARIANTS:
            oracle = ORACLE[truth["language"]]
            for languages in [COMBINED] if variant == "native_pdf" else [COMBINED, oracle]:
                samples.append(run_sample(truth, variant, languages))
                print(f"{truth['id']:<16} {variant:<18} {'+'.join(languages):<12}", file=sys.stderr)
    sha = _git("rev-parse", "--short", "HEAD")
    today = dt.date.today().isoformat()
    name = f"{today}-{sha}.json"
    results = {
        "file": name,
        "synthetic": True,
        "environment": {
            "date": today,
            "git_sha": sha,
            "git_dirty": bool(_git("status", "--porcelain")),
            "machine": f"{platform.system()} {platform.machine()}",
            "python": platform.python_version(),
            "tesseract": found.version,
            "pdfplumber": version("pdfplumber"),
            "pypdfium2": version("pypdfium2"),
            "pillow": version("pillow"),
        },
        "metric_definitions": "see docs/evaluation/METRICS.md",
        "sample_count": len(samples),
        "aggregates": aggregate(samples),
        "samples": samples,
    }
    out = ROOT / "docs/evaluation/results" / name
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(render_summary(results))
    print(f"wrote {out}", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--summary":
        print(render_summary(json.loads(Path(sys.argv[2]).read_text("utf-8"))), end="")
    else:
        main()
