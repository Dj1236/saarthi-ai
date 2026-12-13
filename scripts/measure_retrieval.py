"""Retrieval cost at a larger synthetic scale (M7 performance; closes the AC-5.8 gaps).

Starts the real API on a throwaway data dir and measures, on this machine:
- DB size right after migrations (baseline) and after ingesting N documents, so growth
  per page is measured against an empty database;
- upload-to-indexed time per document (processing + indexing, through the API);
- re-index time per page (``POST /api/documents/{id}/index``: chunking + FTS writes only);
- lexical search latency p50/p95 over the corpus queries at that scale;
- peak RSS of the API process (``ps``; includes the worker threads, not the job children).

Documents are the M5 corpus repeated with a unique header line per copy, so dedupe does
not collapse them. Every input is SYNTHETIC.

    uv run --project backend python scripts/measure_retrieval.py [--copies 10]
"""

# ruff: noqa: S603, S607
from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
from run_extract_eval import Server, _poll  # noqa: E402

DONE = {"completed", "partially_completed", "failed", "cancelled"}


def _pct(values: list[float]) -> dict[str, float]:
    s = sorted(values)
    return {"p50": round(statistics.median(s), 4), "p95": round(s[min(len(s) - 1, int(0.95 * len(s)))], 4),
            "n": len(s)}


def _db_bytes(d: Path) -> int:
    return sum(p.stat().st_size for p in d.glob("saarthi.sqlite3*"))


def _rss_kib(pid: int) -> int:
    return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True,
                              check=True).stdout.strip())


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--copies", type=int, default=10)
    args = p.parse_args()
    data = ROOT / "data" / "evaluation" / "retrieval"
    dataset = json.loads((data / "dataset.json").read_text(encoding="utf-8"))
    txt = [d for d in dataset["documents"] if d["file"].endswith(".txt")]
    with tempfile.TemporaryDirectory(prefix="saarthi-mret-") as tmp:
        d = Path(tmp)
        server = Server(d, {})
        try:
            base = _db_bytes(d)
            rss = [_rss_kib(server.proc.pid)]
            ingest, ids, pages, per_doc = [], [], 0, {}
            for copy in range(args.copies):
                for doc in txt:
                    body = f"Copy {copy} of {doc['file']}\n\n" + (data / doc["file"]).read_text(encoding="utf-8")
                    t0 = time.perf_counter()
                    r = server.c.post("/documents", files={"file": (f"c{copy}-{doc['file']}", body.encode(),
                                                                   "text/plain")})
                    r.raise_for_status()
                    run = _poll(server.c, f"/runs/{r.json()['run']['id']}", DONE)
                    ingest.append(time.perf_counter() - t0)
                    assert run["status"] == "completed", run
                    ids.append(r.json()["document"]["id"])
                    pages += run["page_count"]
                    per_doc[ids[-1]] = run["page_count"]
                rss.append(_rss_kib(server.proc.pid))
            time.sleep(1)  # let WAL settle before sizing
            grown = _db_bytes(d)
            reindex = []
            for doc_id in ids[: min(len(ids), 100)]:
                t0 = time.perf_counter()
                status = server.c.post(f"/documents/{doc_id}/index").json()
                reindex.append((time.perf_counter() - t0) / per_doc[doc_id])
                assert status["status"] == "indexed"
            chunks = sum(server.c.get(f"/documents/{i}/index").json()["chunk_count"] for i in ids)
            latency = []
            for q in dataset["queries"]:
                t0 = time.perf_counter()
                server.c.get("/search", params={"q": q["text"], "k": 10}).raise_for_status()
                latency.append(time.perf_counter() - t0)
            rss.append(_rss_kib(server.proc.pid))
        finally:
            server.close()
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.strip()
    res = {
        "label": "SYNTHETIC", "date": dt.date.today().isoformat(), "git_sha": sha,
        "documents": len(ids), "pages": pages, "chunks": chunks,
        "db_bytes_baseline": base, "db_bytes_after": grown,
        "db_growth_per_page_bytes": round((grown - base) / pages),
        "upload_to_indexed_s": _pct(ingest),
        "reindex_s_per_page": _pct(reindex),
        "search_latency_s": _pct(latency),
        "api_rss_kib": {"start": rss[0], "max": max(rss), "end": rss[-1]},
    }
    out = ROOT / "docs" / "measurements" / f"retrieval-{res['date']}-{sha}.json"
    out.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(out.relative_to(ROOT))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
