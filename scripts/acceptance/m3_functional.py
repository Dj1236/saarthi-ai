"""M3 final gate: functional API journey against an API started from a FRESH CLONE.

All inputs are SYNTHETIC (committed evaluation files and text written here).
Needs a fresh clone that has run ``scripts/setup.sh`` and serves the API on 127.0.0.1:8000
(``cd <fresh>/backend && uv run python -m app``).

Usage: cd <fresh>/backend && uv run python ../scripts/acceptance/m3_functional.py <fresh dir>
Output of the M3 gate run: docs/acceptance/m3-functional-<date>-<sha>.log
"""

from __future__ import annotations

import io
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

import docx
import httpx2 as httpx

API = "http://127.0.0.1:8000/api"
EN = "The invoice must be paid within thirty days of the delivery date."
HI = "इस महीने की बिजली का बिल अगले सप्ताह तक भरना होगा।"
MR = "या महिन्याचे वीज बिल पुढच्या आठवड्यापर्यंत भरावे लागेल."
NE = "यो महिनाको बिजुलीको बिल अर्को हप्तासम्म तिर्नुपर्नेछ।"
GU = "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે."
BN = "অনুগ্রহ করে আবেদনপত্রের সাথে পরিচয়পত্র জমা দিন।"
ZWJ, ZWNJ, SHY = "\u200d", "\u200c", "\u00ad"
INDIC = f"क्ष{ZWJ}ि ज़रूरत {GU}{ZWNJ}{SHY}"
failures: list[str] = []


def check(name: str, ok: bool, detail: Any = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f": {detail}" if detail else ""), flush=True)
    if not ok:
        failures.append(name)


def upload(c: httpx.Client, name: str, data: bytes) -> dict[str, Any]:
    r = c.post(f"{API}/documents", files={"file": (name, data, "application/octet-stream")})
    r.raise_for_status()
    return wait(c, r.json()["run"]["id"])


def wait(c: httpx.Client, run_id: str, timeout: float = 300) -> dict[str, Any]:
    stages: list[str] = []
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        run = c.get(f"{API}/runs/{run_id}").json()
        if not stages or stages[-1] != run["status"]:
            stages.append(run["status"])
        if run["status"] in ("completed", "partially_completed", "failed", "cancelled"):
            run["_stages"] = stages
            return run  # type: ignore[no-any-return]
        time.sleep(0.02)
    raise SystemExit(f"run {run_id} did not finish")


def blocks(c: httpx.Client, run_id: str, page: int = 1) -> list[dict[str, Any]]:
    return c.get(f"{API}/runs/{run_id}/pages/{page}").json()["blocks"]  # type: ignore[no-any-return]


def main(fresh: Path) -> None:
    with httpx.Client(timeout=60) as c:
        check("health", c.get(f"{API}/health").status_code == 200)

        run = upload(
            c,
            "langs.txt",
            "\n\n".join([EN, HI, GU, MR, NE, f"{EN} {HI}", "Total ₹500", BN]).encode(),
        )
        check("txt run completed", run["status"] == "completed", run["error_code"])
        check(
            "provenance",
            run["components"]["normalizer"] == "saarthi-norm/1"
            and run["components"]["language_detector"]["name"] == "py3langid",
        )
        check(
            "M3 stages recorded",
            {"normalize_ms", "language_model_load_ms", "detect_ms"} <= set(run["stage_timings_ms"]),
            run["stage_timings_ms"],
        )
        got = [
            (b["language"], b["script"], b["language_uncertain"], b["is_mixed"])
            for b in blocks(c, run["id"])
        ]
        want = [
            ("en", "Latn", False, False),
            ("hi", "Deva", False, False),
            ("gu", "Gujr", False, False),
            ("mr", "Deva", False, False),
            ("ne", "Deva", False, False),
            ("en", "Latn", False, True),
            ("und", "Latn", True, False),
            ("und", "Beng", True, False),
        ]
        check("AC-3.2 block languages", got == want, got)
        check(
            "gu confidence is null (by script)",
            blocks(c, run["id"])[2]["language_confidence"] is None,
        )

        doc = docx.Document()
        doc.add_paragraph(INDIC)
        buf = io.BytesIO()
        doc.save(buf)
        indic = upload(c, "indic.docx", buf.getvalue())
        [b] = blocks(c, indic["id"])
        check("AC-3.1 original byte-equal", b["original_text"].encode() == INDIC.encode())
        n = b["normalized_text"]
        check("AC-3.1 ZWJ/ZWNJ kept", n.count(ZWJ) == 1 and n.count(ZWNJ) == 1)
        check(
            "AC-3.1 nukta canonical",
            unicodedata.normalize("NFD", n) == unicodedata.normalize("NFD", INDIC.replace(SHY, ""))
            and SHY not in n,
        )

        pdf = fresh / "data" / "evaluation" / "ocr" / "hi-letter.native.pdf"
        routed = upload(c, "hi-letter.pdf", pdf.read_bytes())
        page = c.get(f"{API}/runs/{routed['id']}/pages").json()[0]
        check("AC-3.3 U+0000 page routed to OCR", page["ocr_status"] == "done", page["ocr_status"])
        check("routed page language", page["primary_language"] == "hi", page["primary_language"])

        again = c.post(f"{API}/versions/{run['document_version_id']}/runs").json()
        second = wait(c, again["id"])
        check("reprocess creates run #2", second["run_number"] == 2)
        check("reproducible content_hash", second["content_hash"] == run["content_hash"])
        check(
            "run #1 unchanged",
            c.get(f"{API}/runs/{run['id']}").json()["content_hash"] == run["content_hash"],
        )
        listed = [
            d["id"] for d in c.get(f"{API}/documents", params={"language": "hi"}).json()["items"]
        ]
        check(
            "language filter",
            indic["document_id"] not in listed and routed["document_id"] in listed,
            listed,
        )

        big = ("क्षमा " * 200000)[: 1024 * 1024 // 3].encode()
        t0 = time.monotonic()
        heavy = upload(c, "one-line.txt", big)
        check(
            "1 MiB single-line block",
            heavy["status"] == "completed",
            f"{time.monotonic() - t0:.1f} s",
        )
    print("M3 functional gate:", "FAILED " + ", ".join(failures) if failures else "PASSED")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
