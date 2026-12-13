"""NFR-2 offline gate for the second half: upload, index, lexical and hybrid search, grounded Q&A
with every non-loopback connection refused.

All inputs are SYNTHETIC. Run it inside a macOS sandbox that denies outbound network except
loopback (the sandbox is inherited by the API server it starts); the first check proves the
sandbox is in force, so a run outside it FAILS instead of passing silently:

    sandbox-exec -f scripts/acceptance/offline.sb backend/.venv/bin/python \
        scripts/acceptance/m8_offline.py

Needs local Ollama with the approved chat and embedding models (loopback only).
Output of the M8 run: docs/acceptance/m8-offline-<date>-<sha>.log
"""

from __future__ import annotations

import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
import run_extract_eval as ev  # noqa: E402

DOC = (
    "SYNTHETIC TEST DOCUMENT\nWater Supply Notice\n"
    "The ward office will repair the pipeline on Kestrel Road.\n"
    "Water supply on Kestrel Road stops from 9 am to 4 pm on 14 March 2026.\n"
    "Residents should store water the night before.\n"
)
failures: list[str] = []


def check(name: str, ok: bool, detail: Any = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f": {detail}" if detail else ""), flush=True)
    if not ok:
        failures.append(name)


def network_refused() -> bool:
    """True when a public address cannot be reached: the sandbox (or no network) is in force."""
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
    except OSError:
        return True
    return False


def main() -> int:
    check("outbound network refused (sandbox in force)", network_refused())
    ev.PORT = 8019
    tmp = Path(tempfile.mkdtemp(prefix="saarthi-m8-offline-"))
    s = ev.Server(tmp, {"SAARTHI_LLM_PROVIDER": "ollama", "SAARTHI_EMBEDDING_PROVIDER": "ollama"})
    try:
        c = s.c
        llm = c.get("/health").json().get("llm", {})
        check("health: local model reachable over loopback", llm.get("reachable") is True, llm)
        r = c.post("/documents", files={"file": ("notice.txt", DOC.encode(), "text/plain")})
        r.raise_for_status()
        doc_id = r.json()["document"]["id"]
        run = ev._poll(c, f"/runs/{r.json()['run']['id']}",
                       {"completed", "partially_completed", "failed", "cancelled"})
        check("processing completed", run["status"] == "completed", run["status"])
        idx = c.get(f"/documents/{doc_id}/index").json()
        if idx["status"] != "indexed":
            idx = c.post(f"/documents/{doc_id}/index").json()
        check("indexed", idx["status"] == "indexed", idx["status"])
        lex = c.get("/search", params={"q": "Kestrel water supply"}).json()
        check("lexical search finds the passage", bool(lex["results"]), lex.get("reason"))
        for _ in range(120):  # the idle worker embeds new chunks in the background
            hyb = c.get("/search", params={"q": "Kestrel water supply", "mode": "hybrid"}).json()
            if hyb["dense"] != "not_built":
                break
            time.sleep(1)
        dense_ok = hyb["dense"] == "used" and bool(hyb["results"])
        check("hybrid search used local embeddings", dense_ok, hyb["dense"])
        question = "When does the water supply stop on Kestrel Road?"
        r = c.post("/questions", json={"question": question})
        r.raise_for_status()
        qa = ev._poll(c, f"/questions/{r.json()['id']}",
                      {"answered", "partially_supported", "insufficient_evidence",
                       "conflicting_evidence", "model_unavailable", "failed", "document_deleted"})
        check("grounded answer with validated citations",
              qa["status"] == "answered" and all(cl["citations"] for cl in qa["claims"]),
              f"{qa['status']} {qa.get('error_code')}")
    finally:
        s.close()
        shutil.rmtree(tmp, ignore_errors=True)
    print("M8 offline gate:", "FAILED " + ", ".join(failures) if failures else "PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
