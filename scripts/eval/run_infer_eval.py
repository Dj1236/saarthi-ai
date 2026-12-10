"""M4 inferred-language evaluation (docs/M4-PLAN.md §8, AC-4.8) on SYNTHETIC, unreviewed data.

Runs the full pipeline (``app.pipeline.process``, Tesseract ``eng+hin+guj``) on:
- the M3 end-to-end set: every native and clean-scan PDF of ``data/evaluation/ocr``;
- the form documents of the M4 extraction set (``data/evaluation/extraction``);
- the form-like cases of M4-PLAN §8, written here as TXT.

For each document it reports the M3 document language (``primary_language``, unchanged by
M4: the "before") next to the inferred language (``saarthi-lang-agg/1``: the "after").
Writes ``docs/evaluation/results/<date>-<sha>-inferred-language.json``; ``--summary FILE``
prints the Markdown embedded in docs/evaluation/INFERRED-LANGUAGE.md.

Run from the repo root:
    uv run --project backend python scripts/eval/run_infer_eval.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Limits  # noqa: E402
from app.pipeline import JobSpec, process  # noqa: E402

OCR = ROOT / "data" / "evaluation" / "ocr"
EXTRACTION = ROOT / "data" / "evaluation" / "extraction"
RESULTS = ROOT / "docs" / "evaluation" / "results"
MIME = {"pdf": "application/pdf", "txt": "text/plain", "png": "image/png"}

HI = "कृपया इस आवेदन के साथ अपने पहचान पत्र की स्वप्रमाणित प्रति अवश्य संलग्न करें।"
EN_SHORT = ["Name: Ramesh", "City: Anand", "Ward: 12", "Phone: none", "Status: new",
            "Type: form", "Seat: A4", "Unit: two"]  # fmt: skip
BN_SHORT = ["নাম: রহিম", "ঠিকানা: ঢাকা", "পেশা: শিক্ষক", "বয়স: ৪০", "জেলা: খুলনা",
            "ধর্ম: ইসলাম", "লিঙ্গ: পুরুষ", "ভাষা: বাংলা"]  # fmt: skip
# (id, lines, expected, case, known limit)
CASES: list[tuple[str, list[str], str, str, bool]] = [
    ("bilingual-form", ["Name: रमेश कुमार शाह", "Address: गांधी नगर, अहमदाबाद", "Date: 01/02/2026",
                        HI], "hi", "bilingual form, English labels and Hindi values", False),
    ("all-short", ["नाम: रमेश", "पता: आणंद", "वार्ड: बारह", "फोन: नहीं"], "und",
     "all-short lines", False),
    ("bn-short-hi-para", [*BN_SHORT, *BN_SHORT, HI], "und",
     "short Bengali lines and one Hindi paragraph", False),
    ("latin-short-hi-para", [*EN_SHORT, *EN_SHORT, HI], "und",
     "short Latin lines around one Hindi paragraph", False),
    ("bhojpuri", ["हम काल्ह बजार गइल रहनी आ उहाँ से तरकारी कीन के ले अइनी। रउआ सभे के बहुत बहुत"
                  " धन्यवाद, हमनी के गाँव में सभे केहू ठीक बा।"], "und",
     "Bhojpuri paragraph (unsupported)", True),
]  # fmt: skip


def _inputs(tmp: Path) -> list[dict[str, Any]]:
    docs = json.loads((ROOT / "scripts/eval/documents.json").read_text())["documents"]
    out = []
    for d in docs:
        for variant in ("native", "scan-clean"):
            out.append({"id": f"{d['id']}.{variant}", "path": OCR / f"{d['id']}.{variant}.pdf",
                        "ext": "pdf", "truth": d["language"], "set": "M3 end-to-end",
                        "case": f"{d['doc_type']} {variant}", "known_limit": False})
    for d in json.loads((EXTRACTION / "dataset.json").read_text())["documents"]:
        if d["schema"] == "form" and d["format"] in ("txt", "pdf", "scan", "png"):
            out.append({"id": d["id"], "path": EXTRACTION / d["file"],
                        "ext": d["file"].rsplit(".", 1)[1], "truth": d["language"],
                        "set": "M4 forms", "case": f"form {d['format']}", "known_limit": False})
    for cid, lines, truth, case, limit in CASES:
        path = tmp / f"{cid}.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out.append({"id": cid, "path": path, "ext": "txt", "truth": truth,
                    "set": "M4-PLAN §8 cases", "case": case, "known_limit": limit})
    return out


def _judge(truth: str, pred: str | None) -> str:
    if pred in (None, "und"):
        return "correct" if truth == "und" else "abstained"
    return "correct" if pred in truth.split("+") else "wrong"


def run() -> dict[str, Any]:
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for item in _inputs(Path(tmp)):
            with tempfile.TemporaryDirectory() as scratch:
                spec = JobSpec(item["id"], item["path"], item["ext"], MIME[item["ext"]],
                               Path(scratch), Limits(worker_concurrency=1, ocr_threads_per_job=1),
                               ("eng", "hin", "guj"))
                doc = process(spec, lambda **_: None)
            inf = doc.get("language_inference") or {}
            before, after = doc.get("primary_language"), inf.get("language")
            rows.append({k: item[k] for k in ("id", "set", "case", "truth", "known_limit")} | {
                "m3": before, "inferred": after, "reason": inf.get("reason"),
                "m3_judged": _judge(item["truth"], before),
                "inferred_judged": _judge(item["truth"], after),
            })
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,  # noqa: S607
                         capture_output=True, text=True, check=True).stdout.strip()
    date = dt.date.today().isoformat()
    return {"label": "SYNTHETIC, NOT REVIEWED, PRELIMINARY: says nothing about real documents",
            "file": f"{date}-{sha}-inferred-language.json", "date": date, "git_sha": sha,
            "rule": "saarthi-lang-agg/1", "rows": rows}


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.1f}%)" if n else "0/0 (n/a)"


def render_summary(res: dict[str, Any]) -> str:
    rows = res["rows"]
    out = [f"<!-- results:{res['file']} -->",
           f"Results file: `docs/evaluation/results/{res['file']}`. Rule `{res['rule']}`."
           f" {len(rows)} documents. **{res['label']}.**", "",
           "| set | documents | M3 correct | M3 abstained (und) | M3 wrong | inferred correct"
           " | inferred abstained (und) | inferred wrong |",
           "|---|---|---|---|---|---|---|---|"]
    for name in dict.fromkeys(r["set"] for r in rows):
        grp = [r for r in rows if r["set"] == name]
        cnt = {k: {j: sum(r[f"{k}_judged"] == j for r in grp)
                   for j in ("correct", "abstained", "wrong")} for k in ("m3", "inferred")}
        out.append(f"| {name} | {len(grp)} | " + " | ".join(
            _pct(cnt[k][j], len(grp)) for k in ("m3", "inferred")
            for j in ("correct", "abstained", "wrong")) + " |")
    changed = [r for r in rows if r["m3"] != r["inferred"]]
    wrong = [r for r in rows if r["inferred_judged"] != "correct"]
    out += ["", "**Every document where the inferred value differs from M3:** " + (", ".join(
        f"`{r['id']}` ({r['truth']}: {r['m3']} → {r['inferred']})" for r in changed) or "none")
        + ".  ",
        "**Every inferred label that is not correct:** " + (", ".join(
            f"`{r['id']}` ({r['truth']} → {r['inferred']}"
            + (f", {r['reason']}" if r["reason"] else "")
            + (", known limit" if r["known_limit"] else "") + ")" for r in wrong) or "none")
        + ".", "<!-- /results -->"]
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        print(render_summary(json.loads(args.summary.read_text())), end="")
        return
    res = run()
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / res["file"]).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    print(render_summary(res), end="")


if __name__ == "__main__":
    main()
