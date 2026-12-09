"""M3 language evaluation (docs/M3-PLAN.md §7) on the SYNTHETIC, unreviewed set.

Runs the production normaliser and detector on every row of
``data/evaluation/language/dataset.json`` and, with ``--e2e`` (needs Tesseract), the
end-to-end pipeline on the committed hi/gu native PDFs (U+0000 routing) and the OCR
dataset. Writes ``docs/evaluation/results/<date>-<sha>-language.json``. ``--summary FILE``
prints the Markdown tables that docs/evaluation/LANGUAGE.md embeds (a test keeps them equal).

Run from the repo root:
    uv run --project backend python scripts/eval/run_lang_eval.py --e2e
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.language import detect  # noqa: E402
from app.normalization.text import NORMALIZER_VERSION, normalize  # noqa: E402

DATASET = ROOT / "data" / "evaluation" / "language" / "dataset.json"
OCR = ROOT / "data" / "evaluation" / "ocr"
RESULTS = ROOT / "docs" / "evaluation" / "results"
LABELS = ["en", "hi", "gu", "mr", "ne", "und"]
BUCKETS = [("<20", 0, 19), ("20-49", 20, 49), ("50-199", 50, 199), (">=200", 200, 10**9)]
PRELIMINARY_BELOW = 100
ZWJ, ZWNJ = "\u200d", "\u200c"


def _letters(text: str) -> int:
    return sum(1 for c in text if unicodedata.category(c)[0] in "LM")


def invariant_violations(original: str, normalized: str) -> list[str]:
    """M3-PLAN §4 invariants that must hold for every row."""
    out = []
    if normalize(normalized).text != normalized:
        out.append("not_idempotent")
    if any(original.count(c) != normalized.count(c) for c in (ZWJ, ZWNJ)):
        out.append("zwj_zwnj_changed")
    nfd = unicodedata.normalize
    if _letters(nfd("NFD", original)) != _letters(nfd("NFD", normalized)):
        out.append("letters_changed")
    return out


def predict(row: dict[str, Any]) -> dict[str, Any]:
    text = row["text"]
    normalized = normalize(text).text
    r = detect.detect_block(normalized, text)
    out = {
        "id": row["id"],
        "pred": r.language,
        "confidence": r.confidence,
        "languages": [list(x) for x in r.languages],
        "is_mixed": r.is_mixed,
        "script": r.script,
        "skipped": r.skipped,
        "violations": invariant_violations(text, normalized),
    }
    if row.get("truth") in ("hi", "mr", "ne") and row["letters"] >= detect.MIN_LETTERS:
        top, best, score = detect._devanagari(normalized)
        out["devanagari"] = {"top": top, "best": best, "score": round(score, 6)}
    return out


def _stats(pairs: list[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    """n, correct, abstained, accuracy among non-abstained, coverage of supported truth."""
    judged = [(r, p) for r, p in pairs if r["truth"] is not None]
    supported = [(r, p) for r, p in judged if r["truth"] != "und"]
    labelled = [(r, p) for r, p in judged if p["pred"] != "und"]
    return {
        "n": len(pairs),
        "judged": len(judged),
        "correct": sum(r["truth"] == p["pred"] for r, p in judged),
        "abstained": sum(p["pred"] == "und" for _, p in pairs),
        "labelled": len(labelled),
        "labelled_correct": sum(r["truth"] == p["pred"] for r, p in labelled),
        "supported": len(supported),
        "supported_labelled": sum(p["pred"] != "und" for _, p in supported),
        "preliminary": len(pairs) < PRELIMINARY_BELOW,
    }


def _bucket(n: int) -> str:
    return next(name for name, lo, hi in BUCKETS if lo <= n <= hi)


def metrics(rows: list[dict[str, Any]], preds: list[dict[str, Any]]) -> dict[str, Any]:
    pairs = list(zip(rows, preds, strict=True))
    groups: dict[str, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))
    for r, p in pairs:
        groups["category"][r["category"]].append((r, p))
        groups["length"][_bucket(r["letters"])].append((r, p))
        if r["category"] in ("long", "medium", "short") and r.get("language"):
            groups["language"][r["language"]].append((r, p))
        if "pair" in r:
            groups["pair"][r["pair"]].append((r, p))
    judged = [(r, p) for r, p in pairs if r["truth"] is not None]
    confusion = {t: dict.fromkeys(LABELS, 0) for t in LABELS}
    for r, p in judged:
        confusion[r["truth"]][p["pred"]] += 1
    pr = {}
    for lang in LABELS[:-1]:
        tp = confusion[lang][lang]
        predicted = sum(confusion[t][lang] for t in LABELS)
        actual = sum(confusion[lang].values())
        pr[lang] = {"tp": tp, "predicted": predicted, "actual": actual}

    mixed = []
    for r, p in groups["category"]["mixed"]:
        got = {c: s for c, s in p["languages"]}
        truth_mixed = sum(s >= detect.MIXED_MIN_SHARE for s in r["shares"].values()) >= 2
        mixed.append(
            {
                "both_found": all(c in got for c in r["shares"]),
                "is_mixed_correct": p["is_mixed"] == truth_mixed,
                "share_error": max(abs(got.get(c, 0) - s) for c, s in r["shares"].items()),
            }
        )
    unsupported_cats = ("unsupported", "unsupported_devanagari", "corrupted",
                        "digits_symbols", "empty", "mixed_unsupported", "code_mixed_short")
    und_rows = [(r, p) for r, p in pairs
                if r["category"] in unsupported_cats and r["truth"] == "und"]
    threshold: dict[str, dict[str, int]] = {
        k: {"n": 0, "correct": 0} for k in ("score>=0.5", "score<0.5", "gate_rejected")
    }
    for r, p in pairs:
        d = p.get("devanagari")
        if not d or r["category"] not in ("long", "medium"):
            continue
        key = ("gate_rejected" if d["top"] not in detect.DEVANAGARI
               else "score>=0.5" if d["score"] >= detect.MIN_CONFIDENCE else "score<0.5")
        threshold[key]["n"] += 1
        threshold[key]["correct"] += d["best"] == r["truth"]
    return {
        "by_category": {k: _stats(v) for k, v in sorted(groups["category"].items())},
        "by_language": {k: _stats(v) for k, v in sorted(groups["language"].items())},
        "by_length": {name: _stats(groups["length"][name]) for name, *_ in BUCKETS},
        "by_pair": {k: _stats(v) for k, v in sorted(groups["pair"].items())},
        "precision_recall": pr,
        "confusion": confusion,
        "mixed": {
            "n": len(mixed),
            "both_found": sum(m["both_found"] for m in mixed),
            "is_mixed_correct": sum(m["is_mixed_correct"] for m in mixed),
            "max_share_error": round(max((m["share_error"] for m in mixed), default=0), 4),
        },
        "unsupported": {
            "n": len(und_rows),
            "und": sum(p["pred"] == "und" for _, p in und_rows),
            "wrong": [
                {"id": r["id"], "language": r.get("language"), "pred": p["pred"],
                 "known_limit": bool(r.get("known_limit"))}
                for r, p in und_rows if p["pred"] != "und"
            ],
        },
        "ambiguous": dict(sorted(Counter(
            p["pred"] for _, p in groups["category"]["ambiguous_devanagari"]).items())),
        "threshold": threshold,
        "invariant_violations": sum(len(p["violations"]) for p in preds),
    }


def end_to_end() -> dict[str, Any]:
    """The pipeline on committed files: hi/gu native PDFs (U+0000 routing) and OCR scans."""
    from app.config import Limits
    from app.domain import ParsedDocument
    from app.pipeline import JobSpec, process

    docs = json.loads((ROOT / "scripts" / "eval" / "documents.json").read_text())["documents"]
    truth = {d["id"]: d["language"] for d in docs}
    out: dict[str, Any] = {"native_hi_gu_pages": [], "ocr_scans": []}
    for name in sorted(OCR.glob("*.pdf")):
        doc_id, variant = name.name.split(".")[:2]
        if variant == "native" and truth[doc_id] in ("hi", "gu"):
            key = "native_hi_gu_pages"
        elif variant == "scan-clean":
            key = "ocr_scans"
        else:
            continue
        with tempfile.TemporaryDirectory() as scratch:  # previews land here, then vanish
            spec = JobSpec(doc_id, name, "pdf", "application/pdf", Path(scratch),
                           Limits(worker_concurrency=1, ocr_threads_per_job=1),
                           ("eng", "hin", "guj"))
            doc = ParsedDocument.model_validate(process(spec, lambda **_: None))
        expected = truth[doc_id].split("+")
        if key == "native_hi_gu_pages":
            for page in doc.pages:
                out[key].append({"doc": doc_id, "page": page.page_number, "truth": expected[0],
                                 "pred": page.primary_language,
                                 "ocr": page.ocr_status.value})
        else:
            found = [x.code for x in doc.languages or []]
            out[key].append({"doc": doc_id, "truth": truth[doc_id],
                             "pred": doc.primary_language, "languages": found,
                             "ok": all(c in found for c in expected)
                             and (len(expected) > 1 or doc.primary_language == expected[0])})
    return out


def _git_sha() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout.strip()


def run(e2e: bool) -> dict[str, Any]:
    raw = DATASET.read_bytes()
    data = json.loads(raw)
    rows = data["rows"]
    preds = [predict(r) for r in rows]
    reviewed = [i for i, r in enumerate(rows) if r["review"] != "NOT REVIEWED"]
    unreviewed = [i for i in range(len(rows)) if i not in set(reviewed)]
    date, sha = dt.date.today().isoformat(), _git_sha()
    return {
        "label": "SYNTHETIC, NOT REVIEWED, PRELIMINARY: says nothing about real documents",
        "file": f"{date}-{sha}-language.json",
        "date": date,
        "git_sha": sha,
        "dataset": {
            "path": str(DATASET.relative_to(ROOT)),
            "version": data["version"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "rows": len(rows),
            "reviewed_rows": len(reviewed),
        },
        "normalizer": NORMALIZER_VERSION,
        "components": detect.components(),
        "unreviewed": metrics([rows[i] for i in unreviewed], [preds[i] for i in unreviewed]),
        "reviewed": (metrics([rows[i] for i in reviewed], [preds[i] for i in reviewed])
                     if reviewed else None),
        "end_to_end": end_to_end() if e2e else None,
        "predictions": preds,
    }


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.1f}%)" if n else "0/0 (n/a)"


def render_summary(res: dict[str, Any]) -> str:
    m = res["unreviewed"]
    ds = res["dataset"]
    out = [
        f"<!-- results:{res['file']} -->",
        f"Results file: `docs/evaluation/results/{res['file']}`  ",
        f"Dataset: `{ds['path']}` `{ds['version']}`, SHA-256 `{ds['sha256']}`, {ds['rows']} rows,"
        f" {ds['reviewed_rows']} reviewed.  ",
        f"**{res['label']}.** Groups under {PRELIMINARY_BELOW} rows are marked *prelim*.",
        "",
        "Reviewed rows: none. All figures below are from **unreviewed** rows.",
        "",
    ]

    def table(title: str, groups: dict[str, Any]) -> None:
        out.extend([f"**{title}**", "",
                    "| group | rows | correct | abstained (und) | accuracy when labelled |"
                    " coverage of supported |", "|---|---|---|---|---|---|"])
        for k, s in groups.items():
            mark = " *prelim*" if s["preliminary"] else ""
            out.append(
                f"| {k}{mark} | {s['n']} | {_pct(s['correct'], s['judged'])} |"
                f" {_pct(s['abstained'], s['n'])} | {_pct(s['labelled_correct'], s['labelled'])} |"
                f" {_pct(s['supported_labelled'], s['supported'])} |"
            )
        out.append("")

    table("By language (long, medium and short rows)", m["by_language"])
    table("By category", m["by_category"])
    table("By length (letters)", m["by_length"])
    table("By mixed pair", m["by_pair"])
    out.extend(["**Precision and recall** (rows with a defined truth)", "",
                "| language | precision | recall |", "|---|---|---|"])
    for lang, x in m["precision_recall"].items():
        out.append(f"| {lang} | {_pct(x['tp'], x['predicted'])} | {_pct(x['tp'], x['actual'])} |")
    out.extend(["", "**Confusion matrix** (rows: truth; columns: prediction)", "",
                "| truth | " + " | ".join(LABELS) + " |", "|---" * (len(LABELS) + 1) + "|"])
    for t, row in m["confusion"].items():
        out.append(f"| {t} | " + " | ".join(str(row[p]) for p in LABELS) + " |")
    mx, un, th = m["mixed"], m["unsupported"], m["threshold"]
    out.extend([
        "",
        f"**Mixed blocks:** both languages found {_pct(mx['both_found'], mx['n'])};"
        f" `is_mixed` correct {_pct(mx['is_mixed_correct'], mx['n'])};"
        f" largest share error {mx['max_share_error']}.  ",
        f"**Unsupported, corrupted and no-language rows that are `und`:**"
        f" {_pct(un['und'], un['n'])}.  ",
        "**Wrong supported labels:** " + (", ".join(
            f"`{w['id']}` ({w['language']} → {w['pred']}"
            + (", known limit" if w["known_limit"] else "") + ")" for w in un["wrong"])
            or "none") + ".  ",
        "**Ambiguous Devanagari outcomes:** "
        + ", ".join(f"{k} {v}" for k, v in m["ambiguous"].items()) + ".  ",
        "**0.5 threshold re-measured** (hi, mr and ne long and medium rows; correct means the"
        " best of hi/mr/ne is the truth): "
        + "; ".join(f"{k} {_pct(v['correct'], v['n'])}" for k, v in th.items()) + ".  ",
        f"**Normalisation invariant violations:** {m['invariant_violations']}.",
    ])
    e2e = res["end_to_end"]
    if e2e:
        pages = e2e["native_hi_gu_pages"]
        scans = e2e["ocr_scans"]
        out.extend([
            "",
            "**End to end** (the full pipeline, Tesseract `eng+hin+guj`):",
            f"- Native hi/gu PDFs, U+0000 routing: page primary language correct"
            f" {_pct(sum(p['pred'] == p['truth'] for p in pages), len(pages))}"
            f" pages; OCR status per page: "
            + ", ".join(f"{k} {v}" for k, v in sorted(Counter(p['ocr'] for p in pages).items()))
            + ".",
            f"- OCR dataset scans: document language correct (all truth languages found;"
            f" single-language documents also need the primary language)"
            f" {_pct(sum(s['ok'] for s in scans), len(scans))}. Wrong: "
            + (", ".join(f"`{s['doc']}` ({s['truth']} → {s['pred']} {s['languages']})"
                         for s in scans if not s["ok"]) or "none") + ".",
        ])
    out.append("<!-- /results -->")
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--e2e", action="store_true", help="also run the pipeline end to end")
    parser.add_argument("--summary", type=Path, help="print the Markdown for a results file")
    args = parser.parse_args()
    if args.summary:
        print(render_summary(json.loads(args.summary.read_text())), end="")
        return
    res = run(args.e2e)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / res["file"]).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    print(render_summary(res), end="")


if __name__ == "__main__":
    main()
