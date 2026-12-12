"""M5 retrieval evaluation on the SYNTHETIC, unreviewed corpus (SECOND_HALF_PLAN M5, AC-5.8).

Starts the real API on a throwaway data dir, uploads every document of
``data/evaluation/<set>/dataset.json``, waits for processing (which indexes), then sends
every query to ``GET /api/search`` and scores the ranked passages. A passage is relevant
when it contains a relevant fact's sentence (comparison form); the truth is text, not
chunk ids, so it does not depend on the chunker.

Metrics per query kind and language: Recall@1/5/10 (share of relevant facts found in the
top k), MRR@10, nDCG@10 (binary gain), Precision@5, empty-result rate, latency p50/p95;
plus indexing time per document and database size.

    uv run --project backend python scripts/eval/run_retrieval_eval.py [--mode hybrid] [--set retrieval-heldout]
"""

# ruff: noqa: S603, S607
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))
from app.normalization.text import compare_form  # noqa: E402
from run_extract_eval import Server, _poll  # noqa: E402

RESULTS = ROOT / "docs" / "evaluation" / "results"
K = 10


def _git_sha() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()


def _pct(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"p50": None, "p95": None}
    s = sorted(values)
    return {"p50": round(statistics.median(s), 4), "p95": round(s[min(len(s) - 1, int(0.95 * len(s)))], 4)}


def ingest(c: Any, data: Path, dataset: dict[str, Any]) -> dict[str, Any]:
    timings = []
    for d in dataset["documents"]:
        t0 = time.perf_counter()
        r = c.post("/documents", files={"file": (d["file"], (data / d["file"]).read_bytes(),
                                                  "application/octet-stream")})
        r.raise_for_status()
        run = _poll(c, f"/runs/{r.json()['run']['id']}",
                    {"completed", "partially_completed", "failed", "cancelled"})
        if run["status"] not in ("completed", "partially_completed"):
            raise SystemExit(f"{d['file']}: {run['status']} {run['error_code']}")
        timings.append(time.perf_counter() - t0)
    return {"documents": len(timings), "upload_to_indexed_s": _pct(timings)}


def wait_embedded(db: Path, timeout: float = 900) -> float:
    """Seconds until every chunk has a vector (the worker embeds in the background)."""
    import sqlite3

    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        with sqlite3.connect(db) as conn:
            chunks, done = conn.execute(
                "SELECT (SELECT count(*) FROM chunks), (SELECT count(*) FROM chunk_embeddings)"
            ).fetchone()
        if chunks and done >= chunks:
            return round(time.perf_counter() - t0, 2)
        time.sleep(0.5)
    raise SystemExit("embeddings did not finish")


def score(query: dict[str, Any], results: list[dict[str, Any]], facts: dict[str, Any]) -> dict[str, Any]:
    wanted = {fid: compare_form(facts[fid]["text"]) for fid in query["relevant_facts"]}
    ranks: dict[str, int] = {}
    rel_at: list[int] = []
    for i, r in enumerate(results[:K], start=1):
        text = compare_form(r["text"])
        hit = [fid for fid, t in wanted.items() if t in text]
        rel_at.append(1 if hit else 0)
        for fid in hit:
            ranks.setdefault(fid, i)
    n = len(wanted)
    first = min(ranks.values()) if ranks else None
    dcg = sum(g / math.log2(i + 1) for i, g in enumerate(rel_at, start=1))
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(n, K) + 1))
    return {
        "id": query["id"], "kind": query["kind"], "lang": query["lang"],
        "ranks": ranks, "returned": len(results),
        **{f"recall@{k}": sum(1 for r in ranks.values() if r <= k) / n for k in (1, 5, 10)},
        "mrr": 1 / first if first else 0.0,
        "ndcg@10": dcg / ideal if ideal else 0.0,
        "precision@5": sum(rel_at[:5]) / 5,
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    keys = ("recall@1", "recall@5", "recall@10", "mrr", "ndcg@10", "precision@5")
    out = {k: round(statistics.fmean(r[k] for r in rows), 4) for k in keys}
    out["n"] = len(rows)
    out["empty"] = sum(1 for r in rows if r["returned"] == 0)
    return out


def run(set_name: str, mode: str) -> dict[str, Any]:
    data = ROOT / "data" / "evaluation" / set_name
    dataset = json.loads((data / "dataset.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="saarthi-reval-") as tmp:
        env = {"SAARTHI_EMBEDDING_PROVIDER": "ollama"} if mode == "hybrid" else {}
        server = Server(Path(tmp), env)
        try:
            ingest_stats = ingest(server.c, data, dataset)
            if mode == "hybrid":
                ingest_stats["embed_wait_s"] = wait_embedded(Path(tmp) / "saarthi.sqlite3")
            rows, latencies = [], []
            for q in dataset["queries"]:
                t0 = time.perf_counter()
                body = server.c.get("/search", params={"q": q["text"], "k": K, "mode": mode}).json()
                latencies.append(time.perf_counter() - t0)
                rows.append(score(q, body["results"], dataset["facts"]) | {"dense": body.get("dense")})
            unanswerable = []
            for q in dataset["questions"]:
                if q["kind"] == "unanswerable":
                    body = server.c.get("/search", params={"q": q["text"], "k": K, "mode": mode}).json()
                    unanswerable.append(len(body["results"]))
        finally:
            server.close()
        db_bytes = sum(p.stat().st_size for p in Path(tmp).glob("saarthi.sqlite3*"))
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[f"kind={r['kind']}"].append(r)
        groups[f"lang={r['lang']}"].append(r)
        groups[f"{r['kind']}/{r['lang']}"].append(r)
    return {
        "label": "SYNTHETIC, NOT REVIEWED, PRELIMINARY",
        "set": set_name, "seed": dataset["seed"], "mode": mode, "git_sha": _git_sha(),
        "date": dt.date.today().isoformat(), "k": K,
        "dense_states": sorted({r["dense"] for r in rows}),
        "all": aggregate(rows),
        "groups": {g: aggregate(v) for g, v in sorted(groups.items())},
        "unanswerable_queries_with_results": f"{sum(1 for n in unanswerable if n)}/{len(unanswerable)}",
        "search_latency_s": _pct(latencies),
        "ingest": ingest_stats, "db_bytes": db_bytes,
        "queries": rows,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--set", default="retrieval")
    p.add_argument("--mode", default="lexical", choices=["lexical", "hybrid"])
    args = p.parse_args()
    res = run(args.set, args.mode)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{res['date']}-{res['git_sha']}-{args.set}-{args.mode}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(out.relative_to(ROOT))
    print(json.dumps({k: res[k] for k in ("all", "search_latency_s", "ingest", "db_bytes",
                                           "unanswerable_queries_with_results")}, indent=1))
    for g, v in res["groups"].items():
        if "/" not in g:
            print(g, v)


if __name__ == "__main__":
    main()
