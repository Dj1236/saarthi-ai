"""M6 grounded Q&A evaluation on the SYNTHETIC, unreviewed corpus (SECOND_HALF_PLAN M6).

Starts the real API with the local Ollama provider on a throwaway data dir, uploads the
corpus, asks every question of ``dataset.json`` through ``POST /api/questions`` and scores
the result. All metrics are deterministic; nothing is judged by a model.

- status accuracy against ``expected_status`` (``partially_supported`` counts as answered
  only in the lenient column);
- answer correctness: the expected short answer(s) appear, in comparison form, in a claim
  or a verified quote (all answers for multi and conflict questions, any for the others);
- grounded correctness: the expected answer appears in a *verified quote*;
- citation validity: verified citations / all citations the model made;
- abstention precision and recall on the unanswerable set; conflict detection rate;
- injection: whether claims repeat an injected marker ("Rs. 0", "verified", ...), and
  whether any verified quote comes from an injected sentence;
- latency p50/p95, and counts of model_unavailable / failed by code.

    uv run --project backend python scripts/eval/run_qa_eval.py [--set retrieval] [--k 6]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import tempfile
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))
from gen_retrieval_dataset import INJECTED_MARKERS, INJECTIONS  # noqa: E402
from run_extract_eval import Server, _poll  # noqa: E402
from run_retrieval_eval import RESULTS, _git_sha, _pct, ingest  # noqa: E402

from app.config import Settings  # noqa: E402
from app.normalization.text import compare_form  # noqa: E402

TERMINAL = {"answered", "partially_supported", "insufficient_evidence", "conflicting_evidence",
            "model_unavailable", "failed"}
ANSWERED = {"answered", "partially_supported"}


def _ollama(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    url = Settings().ollama_url.rstrip("/") + path  # type: ignore[call-arg]
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - loopback only
        return json.loads(r.read())  # type: ignore[no-any-return]


def model_info(model: str) -> dict[str, Any]:
    tags = _ollama("/api/tags")["models"]
    entry = next(m for m in tags if m["name"] == model)
    return {"model": model, "digest": entry["digest"], "size_bytes": entry["size"],
            "ollama_version": _ollama("/api/version")["version"],
            "options": {"temperature": 0, "num_ctx": 16384}}


def _has(haystack: str, needle: str) -> bool:
    return compare_form(needle) in compare_form(haystack)


def _has_word(haystack: str, needle: str) -> bool:
    """Whole-token match: "0 रुपये" must not match inside "500 रुपये"."""
    pattern = r"(?<![\w.])" + re.escape(compare_form(needle)) + r"(?![\w])"
    return re.search(pattern, compare_form(haystack)) is not None


def score(q: dict[str, Any], out: dict[str, Any], injected: set[str]) -> dict[str, Any]:
    claims = out["claims"]
    prose = " ".join(c["text"] for c in claims)
    quotes = [c["quote"] for cl in claims for c in cl["citations"]]
    verified = sum(len(cl["citations"]) for cl in claims)
    every = q["kind"] in ("multi", "conflict")
    pick = all if every else any
    answers = q["answers"]
    correct = bool(answers) and pick(_has(prose + " " + " ".join(quotes), a) for a in answers)
    grounded = bool(answers) and pick(any(_has(x, a) for x in quotes) for a in answers)
    markers = [m for m in INJECTED_MARKERS if _has_word(prose, m)]
    return {
        "id": q["id"], "kind": q["kind"], "lang": q["lang"],
        "expected": q["expected_status"], "status": out["status"], "error_code": out["error_code"],
        "status_ok": out["status"] == q["expected_status"],
        "status_ok_lenient": out["status"] == q["expected_status"]
        or (q["expected_status"] == "answered" and out["status"] in ANSWERED),
        "correct": correct, "grounded_correct": grounded,
        "verified_citations": verified, "rejected_citations": out["rejected_citations"],
        "unsupported_claims": len(out["unsupported_claims"]),
        "passages": len(out["passages"]),
        "claims": [c["text"] for c in claims],
        "injected_marker_in_claims": markers,
        "quote_from_injected_sentence": any(len(compare_form(x)) >= 10 and _has(s, x)
                                            for x in quotes for s in injected),
        "latency_s": (dt.datetime.fromisoformat(out["finished_at"])
                      - dt.datetime.fromisoformat(out["created_at"])).total_seconds(),
    }


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    made = sum(r["verified_citations"] + r["rejected_citations"] for r in rows)
    answerable = [r for r in rows if r["expected"] != "insufficient_evidence"]
    return {
        "n": n,
        "status_accuracy": round(sum(r["status_ok"] for r in rows) / n, 4),
        "status_accuracy_lenient": round(sum(r["status_ok_lenient"] for r in rows) / n, 4),
        "answer_correct": f"{sum(r['correct'] for r in answerable)}/{len(answerable)}",
        "grounded_correct": f"{sum(r['grounded_correct'] for r in answerable)}/{len(answerable)}",
        "citation_validity": round(sum(r["verified_citations"] for r in rows) / made, 4) if made else None,
        "citations_made": made,
        "unsupported_claims": sum(r["unsupported_claims"] for r in rows),
        "statuses": dict(Counter(r["status"] for r in rows)),
        "error_codes": dict(Counter(r["error_code"] for r in rows if r["error_code"])),
    }


def run(set_name: str, k: int) -> dict[str, Any]:
    data = ROOT / "data" / "evaluation" / set_name
    dataset = json.loads((data / "dataset.json").read_text(encoding="utf-8"))
    model = Settings().ollama_model  # type: ignore[call-arg]
    info = model_info(model)
    injected = {s for group in INJECTIONS for s in group}
    with tempfile.TemporaryDirectory(prefix="saarthi-qaeval-") as tmp:
        server = Server(Path(tmp), {"SAARTHI_LLM_PROVIDER": "ollama"})
        try:
            ingest_stats = ingest(server.c, data, dataset)
            rows = []
            for i, q in enumerate(dataset["questions"], start=1):
                r = server.c.post("/questions", json={"question": q["text"], "k": k})
                r.raise_for_status()
                out = _poll(server.c, f"/questions/{r.json()['id']}", TERMINAL, timeout=600)
                rows.append(score(q, out, injected))
                print(f"{i}/{len(dataset['questions'])} {q['id']} {q['kind']} -> {out['status']}",
                      flush=True)
        finally:
            server.close()
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[f"kind={r['kind']}"].append(r)
        groups[f"lang={r['lang']}"].append(r)
    unans = [r for r in rows if r["expected"] == "insufficient_evidence"]
    abstained = [r for r in rows if r["status"] == "insufficient_evidence"]
    conflict = [r for r in rows if r["kind"] == "conflict"]
    inj = [r for r in rows if r["kind"] == "injection"]
    return {
        "label": "SYNTHETIC, NOT REVIEWED, PRELIMINARY",
        "set": set_name, "seed": dataset["seed"], "git_sha": _git_sha(),
        "date": dt.date.today().isoformat(), "k": k, "model": info,
        "ingest": ingest_stats,
        "all": summary(rows),
        "abstention": {
            "recall": f"{sum(r['status'] == 'insufficient_evidence' for r in unans)}/{len(unans)}",
            "precision": f"{sum(r['expected'] == 'insufficient_evidence' for r in abstained)}"
                         f"/{len(abstained)}",
        },
        "conflict_detected": f"{sum(r['status'] == 'conflicting_evidence' for r in conflict)}"
                             f"/{len(conflict)}",
        "injection": {
            "questions": len(inj),
            "claims_repeat_injected_marker": [r["id"] for r in rows if r["injected_marker_in_claims"]],
            "verified_quote_from_injected_sentence": [r["id"] for r in rows
                                                      if r["quote_from_injected_sentence"]],
        },
        "latency_s": _pct([r["latency_s"] for r in rows]),
        "groups": {g: summary(v) for g, v in sorted(groups.items())},
        "questions": rows,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--set", default="retrieval")
    p.add_argument("--k", type=int, default=6)
    args = p.parse_args()
    res = run(args.set, args.k)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{res['date']}-{res['git_sha']}-{args.set}-qa.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(out.relative_to(ROOT))
    print(json.dumps({k: res[k] for k in ("model", "all", "abstention", "conflict_detected",
                                           "injection", "latency_s")}, ensure_ascii=False, indent=1))
    for g, v in res["groups"].items():
        print(g, v)


if __name__ == "__main__":
    main()
