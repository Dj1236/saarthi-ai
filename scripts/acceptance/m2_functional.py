"""M2 final gate: functional API journey against servers started from the FRESH CLONE.

All inputs are SYNTHETIC (committed evaluation set + generated files).
Needs a fresh clone that has run ``scripts/setup.sh`` and is serving ``scripts/dev.sh``
(API on 127.0.0.1:8000). It starts four more API instances on ports 8001-8005, each with
its own data dir under <gate dir>, to test timeout, queue cap, missing Tesseract, the OCR
page cap, and a hard kill followed by a restart.

Usage: cd <fresh>/backend && .venv/bin/python <this file> <fresh dir> <gate dir>
Output of the M2 gate run: docs/acceptance/m2-functional-2026-12-08-1c5e1ec.log
"""

# ruff: noqa: S603, S607 - gate tool: fixed argv lists (pgrep, ps, kill, lsof, python), no shell
from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx2 as httpx

FRESH, GATE = Path(sys.argv[1]), Path(sys.argv[2])
sys.path[:0] = [str(FRESH / "backend"), str(FRESH / "scripts/eval")]
from metrics import char_errors, rate  # noqa: E402

from tests import filegen  # noqa: E402

DATA = FRESH / "data/evaluation/ocr"
PY = FRESH / "backend/.venv/bin/python"
RESULTS: list[tuple[str, bool, str]] = []
TERMINAL = {"completed", "partially_completed", "failed", "cancelled"}


def check(name: str, ok: bool, detail: object = "") -> bool:
    RESULTS.append((name, bool(ok), str(detail)))
    print(
        ("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True
    )
    return bool(ok)


def upload(
    c: httpx.Client,
    name: str,
    data: bytes,
    mime: str = "application/octet-stream",
    path: str = "/api/documents",
) -> httpx.Response:
    return c.post(path, files={"file": (name, data, mime)})


def wait(c: httpx.Client, run_id: str, timeout: float = 120) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        run = c.get(f"/api/runs/{run_id}").json()
        if run["status"] in TERMINAL:
            return run
        time.sleep(0.2)
    raise AssertionError(f"run {run_id} did not finish")


def wait_status(c: httpx.Client, run_id: str, statuses: set[str], timeout: float = 60) -> str:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        s = c.get(f"/api/runs/{run_id}").json()["status"]
        if s in statuses:
            return s
        time.sleep(0.05)
    return "timeout"


def a4_scan_pdf(pages: int) -> bytes:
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


def docx_bytes() -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph("SYNTHETIC agreement between Example Traders and Sample Co.")
    d.add_paragraph("कृत्रिम दस्तावेज़: कुल राशि ₹५०० है।")
    d.add_paragraph("કૃત્રિમ દસ્તાવેજ: કુલ રકમ ₹૫૦૦ છે.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Item", "Amount"
    t.cell(1, 0).text, t.cell(1, 1).text = "Widget", "500"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def tesseract_pids() -> list[str]:
    r = subprocess.run(["pgrep", "-x", "tesseract"], capture_output=True, text=True)
    return r.stdout.split()


def spawn_children(api_pid: int) -> list[str]:
    r = subprocess.run(["pgrep", "-f", "spawn_main"], capture_output=True, text=True)
    out = []
    for pid in r.stdout.split():
        ppid = subprocess.run(["ps", "-o", "ppid=", "-p", pid], capture_output=True, text=True)
        if ppid.stdout.strip() == str(api_pid):
            out.append(pid)
    return out


def all_spawn_children() -> list[str]:
    r = subprocess.run(["pgrep", "-f", "multiprocessing.spawn"], capture_output=True, text=True)
    return [
        p
        for p in r.stdout.split()
        if "resource_tracker"
        not in subprocess.run(
            ["ps", "-o", "command=", "-p", p], capture_output=True, text=True
        ).stdout
    ]


class Server:
    def __init__(self, port: int, name: str, env: dict[str, str]) -> None:
        self.port, self.dir = port, GATE / name
        self.env = {
            **os.environ,
            "SAARTHI_DATA_DIR": str(self.dir),
            "SAARTHI_PORT": str(port),
            **env,
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [PY, "-m", "alembic", "upgrade", "head"],
            cwd=FRESH / "backend",
            env=self.env,
            check=True,
            capture_output=True,
        )
        self.proc: subprocess.Popen | None = None

    def start(self) -> httpx.Client:
        log = open(self.dir / "server.log", "ab")  # noqa: SIM115
        self.proc = subprocess.Popen(
            [PY, "-m", "app"],
            cwd=FRESH / "backend",
            env=self.env,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        c = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=60)
        for _ in range(100):
            try:
                if c.get("/api/health").status_code in (200, 503):
                    return c
            except httpx.TransportError:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def stop(self, sig: int = signal.SIGTERM) -> None:
        if self.proc is None:
            raise RuntimeError("server not started")
        self.proc.send_signal(sig)
        self.proc.wait(30)


def db_consistency(name: str, data_dir: Path) -> None:
    db = sqlite3.connect(data_dir / "saarthi.sqlite3")
    check(
        f"{name}: sqlite integrity_check",
        db.execute("PRAGMA integrity_check").fetchone()[0] == "ok",
    )
    check(
        f"{name}: foreign_key_check empty", db.execute("PRAGMA foreign_key_check").fetchall() == []
    )
    active = db.execute(
        "SELECT count(*) FROM processing_runs WHERE status NOT IN "
        "('completed','partially_completed','failed','cancelled')"
    ).fetchone()[0]
    check(f"{name}: no run left in an active state", active == 0, active)
    bad = db.execute(
        "SELECT count(*) FROM blocks b JOIN pages p ON p.id=b.page_id WHERE b.run_id != p.run_id"
    ).fetchone()[0]
    check(f"{name}: every block's run matches its page's run", bad == 0, bad)
    keys = [r[0] for r in db.execute("SELECT storage_key FROM document_versions")]
    missing = [k for k in keys if not (data_dir / "storage" / k).is_file()]
    check(f"{name}: every version's object exists on disk", not missing, f"{len(keys)} versions")
    objs = {
        str(p.relative_to(data_dir / "storage"))
        for p in (data_dir / "storage/objects").rglob("*")
        if p.is_file()
    }
    check(f"{name}: no unreferenced objects", objs <= set(keys), len(objs - set(keys)))
    leftovers = list((data_dir / "tmp").iterdir()) if (data_dir / "tmp").exists() else []
    check(f"{name}: var/tmp empty", not leftovers, [p.name for p in leftovers])
    failed_pages = db.execute(
        "SELECT count(*) FROM pages p JOIN processing_runs r ON r.id=p.run_id "
        "WHERE r.status='failed' AND r.error_code NOT IN ('ocr_unavailable','ocr_failed')"
    ).fetchone()[0]
    check(
        f"{name}: runs that failed with an error have no pages (one transaction per run)",
        failed_pages == 0,
    )


# ---------------------------------------------------------------------------------------------
def formats(c: httpx.Client) -> None:
    txt = (
        "SYNTHETIC notice for testing.\nInvoice INV-2026-001 total 500 INR.\n\n"
        "कृत्रिम सूचना: कुल राशि ५०० रुपये।\n\nકૃત્રિમ સૂચના: કુલ રકમ ૫૦૦ રૂપિયા.\n"
    ).encode()
    cases = [
        # name, file name, bytes, mime, expected text_source, truth id or None
        ("TXT en+hi+gu", "notice.txt", txt, "text/plain", "native", None),
        (
            "DOCX en+hi+gu + table",
            "agreement.docx",
            docx_bytes(),
            "application/octet-stream",
            "native",
            None,
        ),
        (
            "native PDF en",
            "en-report.pdf",
            (DATA / "en-report.native.pdf").read_bytes(),
            "application/pdf",
            "native",
            "en-report",
        ),
        (
            "native PDF hi (garbled layer, routed to OCR)",
            "hi-report.pdf",
            (DATA / "hi-report.native.pdf").read_bytes(),
            "application/pdf",
            "mixed",
            "hi-report",
        ),
        (
            "native PDF gu (garbled layer, routed to OCR)",
            "gu-invoice.pdf",
            (DATA / "gu-invoice.native.pdf").read_bytes(),
            "application/pdf",
            "mixed",
            "gu-invoice",
        ),
        (
            "scanned PDF en clean",
            "en-letter-scan.pdf",
            (DATA / "en-letter.scan-clean.pdf").read_bytes(),
            "application/pdf",
            "ocr",
            "en-letter",
        ),
        (
            "scanned PDF hi degraded",
            "hi-form-scan.pdf",
            (DATA / "hi-form.scan-degraded.pdf").read_bytes(),
            "application/pdf",
            "ocr",
            "hi-form",
        ),
        (
            "scanned PDF gu clean",
            "gu-report-scan.pdf",
            (DATA / "gu-report.scan-clean.pdf").read_bytes(),
            "application/pdf",
            "ocr",
            "gu-report",
        ),
        (
            "PNG hi",
            "hi-letter.png",
            (DATA / "hi-letter.png").read_bytes(),
            "image/png",
            "ocr",
            "hi-letter",
        ),
        (
            "PNG gu",
            "gu-form.png",
            (DATA / "gu-form.png").read_bytes(),
            "image/png",
            "ocr",
            "gu-form",
        ),
        (
            "JPEG en+gu",
            "en-gu-invoice.jpg",
            (DATA / "en-gu-invoice.jpg").read_bytes(),
            "image/jpeg",
            "ocr",
            "en-gu-invoice",
        ),
        (
            "JPEG en+hi",
            "en-hi-letter.jpg",
            (DATA / "en-hi-letter.jpg").read_bytes(),
            "image/jpeg",
            "ocr",
            "en-hi-letter",
        ),
    ]
    for label, fname, data, mime, source, truth in cases:
        r = upload(c, fname, data, mime)
        if not check(f"{label}: upload 201", r.status_code == 201, r.status_code):
            continue
        body = r.json()
        check(
            f"{label}: run queued with the response",
            body["run"]["status"] == "queued"
            and body["version"]["sha256"] == hashlib.sha256(data).hexdigest(),
        )
        run = wait(c, body["run"]["id"])
        check(f"{label}: final status", run["status"] == "completed", run["status"])
        comp = run["components"]
        check(
            f"{label}: parser metadata + identity normaliser (D4)",
            comp["parser"]["name"]
            and comp["parser"]["version"]
            and comp["normalizer"] == "identity@m2"
            and comp["normalization_applied"] is False,
            comp["parser"],
        )
        pages = c.get(f"/api/runs/{run['id']}/pages").json()
        p1 = pages[0]
        check(
            f"{label}: page text_source / ocr_status",
            p1["text_source"] == source,
            f"{p1['text_source']}/{p1['ocr_status']}/q={p1['native_text_quality']}",
        )
        detail = c.get(f"/api/runs/{run['id']}/pages/1").json()
        blocks = detail["blocks"]
        methods = sorted({b["extraction_method"] for b in blocks})
        prov_ok = all(
            b["source_location"] and b["original_text"] == b["normalized_text"] for b in blocks
        )
        ocr_blocks = [b for b in blocks if b["extraction_method"] == "ocr_tesseract"]
        conf_ok = all(b["confidence"] is None or 0 <= b["confidence"] <= 1 for b in ocr_blocks)
        bbox_ok = (
            all(b["bbox"] and len(b["bbox"]) == 4 for b in blocks)
            if mime != "text/plain" and not fname.endswith(".docx")
            else True
        )
        words_ok = all(
            "words" in b["source_location"] and "page" in b["source_location"] for b in ocr_blocks
        )
        check(
            f"{label}: blocks with provenance",
            blocks
            and prov_ok
            and conf_ok
            and bbox_ok
            and words_ok
            and all(b["language"] is None for b in blocks),
            f"{len(blocks)} blocks, methods={methods}, unit={p1['unit']}",
        )
        image = c.get(f"/api/runs/{run['id']}/pages/1/image")
        want = 200 if mime in ("application/pdf", "image/png", "image/jpeg") else 404
        check(
            f"{label}: page image {want}",
            image.status_code == want
            and (want == 404 or image.content[:8] == b"\x89PNG\r\n\x1a\n"),
        )
        if truth:
            ref = "\n".join(json.loads((DATA / f"{truth}.truth.json").read_text())["lines"])
            use = ocr_blocks if ocr_blocks else blocks
            pred = "\n".join(b["original_text"] for b in use)
            e, n = char_errors(pred, ref)
            check(
                f"{label}: CER of {'OCR' if ocr_blocks else 'native'} text vs truth "
                "(informational)",
                True,
                f"{rate(e, n):.1%}",
            )


def lifecycle(c: httpx.Client) -> None:
    a = b"SYNTHETIC lifecycle doc v1\n"
    r1 = upload(c, "life.txt", a, "text/plain")
    doc_id, run1 = r1.json()["document"]["id"], r1.json()["run"]["id"]
    wait(c, run1)
    r2 = upload(c, "again.txt", a, "text/plain")
    check(
        "duplicate: 200 + duplicate=true, same version",
        r2.status_code == 200
        and r2.json()["duplicate"] is True
        and r2.json()["version"]["id"] == r1.json()["version"]["id"],
    )
    r3 = upload(
        c,
        "life.txt",
        b"SYNTHETIC lifecycle doc v2\n",
        "text/plain",
        f"/api/documents/{doc_id}/versions",
    )
    check(
        "new version: 201, version_number 2",
        r3.status_code == 201 and r3.json()["version"]["version_number"] == 2,
        r3.status_code,
    )
    r4 = upload(c, "life.txt", a, "text/plain", f"/api/documents/{doc_id}/versions")
    check("identical version: 409", r4.status_code == 409, r4.json()["error"]["code"])
    before = c.get(f"/api/runs/{run1}/pages/1").json()
    rp = c.post(f"/api/versions/{r1.json()['version']['id']}/runs")
    check("reprocess: 202", rp.status_code == 202)
    wait(c, rp.json()["id"])
    check("reprocess: earlier run unchanged", c.get(f"/api/runs/{run1}/pages/1").json() == before)
    runs = c.get(f"/api/documents/{doc_id}/runs").json()
    check("document runs listed (3 runs)", len(runs) == 3, [x["run_number"] for x in runs])
    lst = c.get("/api/documents", params={"q": "life", "type": "txt"}).json()
    check("list/search documents", any(d["id"] == doc_id for d in lst["items"]))
    f = c.get(f"/api/documents/{doc_id}/file")
    check(
        "download original: attachment + nosniff",
        f.content in (a, b"SYNTHETIC lifecycle doc v2\n")
        and "attachment" in f.headers["content-disposition"]
        and f.headers["x-content-type-options"] == "nosniff",
    )
    done = c.post(f"/api/runs/{run1}/cancel")
    check("cancel a finished run: 409", done.status_code == 409)


def negatives(c: httpx.Client, data_dir: Path) -> None:
    before = sum(1 for p in (data_dir / "storage/objects").rglob("*") if p.is_file())
    exe = b"MZ\x90\x00" + b"\x00" * 60 + b"PE\x00\x00"
    reject = [
        ("unsupported (EXE named .pdf)", "x.pdf", exe, 415, "unsupported_file_type"),
        ("oversized (25 MiB + 1)", "big.txt", b"a" * (25 * 1024 * 1024 + 1), 413, "file_too_large"),
        ("spoofed (PDF named .png)", "x.png", filegen.MINI_PDF, 415, "extension_mismatch"),
        ("zip-bomb DOCX", "bomb.docx", filegen.zip_bomb(), 422, "archive_limits_exceeded"),
        (
            "image bomb (50k x 50k PNG header)",
            "bomb.png",
            filegen.png_header_only(50_000, 50_000),
            422,
            "image_too_large",
        ),
        (
            "macro-enabled DOCX",
            "m.docx",
            filegen.docx(main_ct=filegen.DOCM_MAIN),
            415,
            "macro_enabled_document",
        ),
        ("empty file", "e.txt", b"", 422, None),
    ]
    for label, name, data, status, code in reject:
        r = upload(c, name, data)
        got = r.json().get("error", {}).get("code")
        check(
            f"{label}: {status} {code or ''}",
            r.status_code == status and (code is None or got == code),
            f"{r.status_code} {got}",
        )
    after = sum(1 for p in (data_dir / "storage/objects").rglob("*") if p.is_file())
    check("rejected uploads stored nothing", after == before, f"{before} -> {after}")
    fail_runs = [
        (
            "malformed PDF (truncated)",
            "t.pdf",
            filegen.make_pdf([{"paragraphs": [["x" * 40]]}])[:300],
            "malformed_pdf",
        ),
        ("garbage PDF", "g.pdf", b"%PDF-1.7\n" + b"\xff" * 2000, "malformed_pdf"),
        (
            "encrypted PDF (user password)",
            "enc.pdf",
            filegen.make_pdf([{"paragraphs": [["secret"]]}], encrypted=True),
            "encrypted_pdf",
        ),
        ("corrupted DOCX", "c.docx", filegen.corrupt_docx(), None),
    ]
    for label, name, data, code in fail_runs:
        r = upload(c, name, data)
        if r.status_code != 201:
            check(
                f"{label}: rejected at upload with a structured error",
                r.status_code in (415, 422) and "code" in r.json()["error"],
                f"{r.status_code} {r.json()['error']['code']}",
            )
            continue
        run = wait(c, r.json()["run"]["id"])
        check(
            f"{label}: run failed safely",
            run["status"] == "failed" and (code is None or run["error_code"] == code),
            run["error_code"],
        )
    check("API healthy after hostile inputs", c.get("/api/health").json()["status"] == "ok")


def upload_cap(port: int) -> None:
    """Hold 4 uploads open mid-body; the 5th gets 429 before its body is read."""
    socks = []
    for _ in range(4):
        s = socket.create_connection(("127.0.0.1", port))
        s.sendall(
            b"POST /api/documents HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: multipart/form-data; boundary=XyZ\r\n"
            b"Content-Length: 1000000\r\n\r\n--XyZ\r\nContent-Disposition: form-data; "
            b'name="file"; filename="slow.txt"\r\nContent-Type: text/plain\r\n\r\nslow'
        )
        socks.append(s)
    time.sleep(0.5)
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as c:
        r = upload(c, "fifth.txt", b"SYNTHETIC fifth upload\n", "text/plain")
        check(
            "upload cap: 5th concurrent upload -> 429 too_many_uploads",
            r.status_code == 429 and r.json()["error"]["code"] == "too_many_uploads",
            r.status_code,
        )
        for s in socks:
            s.close()
        time.sleep(0.5)
        r = upload(c, "after.txt", b"SYNTHETIC after the cap\n", "text/plain")
        check(
            "upload cap: slots released after clients disconnect",
            r.status_code == 201,
            r.status_code,
        )
        wait(c, r.json()["run"]["id"])


def cancel_running(c: httpx.Client, api_pid: int, scan: bytes) -> None:
    r = upload(c, "cancel-scan.pdf", scan, "application/pdf")
    run_id = r.json()["run"]["id"]
    s = wait_status(c, run_id, {"ocr_processing"})
    kids, tess = spawn_children(api_pid), tesseract_pids()
    check(
        "cancel: job child + Tesseract running before cancel",
        s == "ocr_processing" and kids,
        f"children={len(kids)} tesseract={len(tess)}",
    )
    check("cancel: POST cancel 202", c.post(f"/api/runs/{run_id}/cancel").status_code == 202)
    run = wait(c, run_id, 30)
    time.sleep(0.5)
    check("cancel: run cancelled", run["status"] == "cancelled", run["status"])
    check(
        "cancel: job child and Tesseract gone",
        not spawn_children(api_pid) and not tesseract_pids(),
        f"children={spawn_children(api_pid)} tesseract={tesseract_pids()}",
    )


# ---------------------------------------------------------------------------------------------
def main() -> None:
    scan50 = a4_scan_pdf(50)
    dev = httpx.Client(base_url="http://127.0.0.1:8000", timeout=60)
    dev_pid = int(
        subprocess.run(
            ["lsof", "-tiTCP:8000", "-sTCP:LISTEN"], capture_output=True, text=True
        ).stdout.split()[0]
    )
    dev_dir = FRESH / "var"
    print("== A. dev server from the fresh clone (scripts/dev.sh, default settings)")
    formats(dev)
    lifecycle(dev)
    negatives(dev, dev_dir)
    upload_cap(8000)
    cancel_running(dev, dev_pid, scan50)

    print("== B. timeout: base 2 s, +1 s per OCR page, max 3 s")
    srv = Server(
        8001,
        "timeout",
        {
            "SAARTHI_LIMITS__JOB_TIMEOUT_BASE_SECONDS": "2",
            "SAARTHI_LIMITS__JOB_TIMEOUT_PER_OCR_PAGE_SECONDS": "1",
            "SAARTHI_LIMITS__JOB_TIMEOUT_MAX_SECONDS": "3",
        },
    )
    c = srv.start()
    run = wait(c, upload(c, "slow-scan.pdf", scan50, "application/pdf").json()["run"]["id"], 60)
    time.sleep(0.5)
    check(
        "timeout: killed, retried once, then failed processing_timeout",
        run["status"] == "failed"
        and run["error_code"] == "processing_timeout"
        and run["attempts"] == 2,
        f"{run['status']} {run['error_code']} attempts={run['attempts']}",
    )
    check(
        "timeout: no job child or Tesseract left",
        not spawn_children(srv.proc.pid) and not tesseract_pids(),
    )
    srv.stop()
    db_consistency("timeout instance", srv.dir)

    print("== C. queue cap: worker off, max_queued_jobs 3")
    srv = Server(
        8002, "queue", {"SAARTHI_WORKER_ENABLED": "false", "SAARTHI_LIMITS__MAX_QUEUED_JOBS": "3"}
    )
    c = srv.start()
    codes = [
        upload(c, f"{i}.txt", f"SYNTHETIC queued {i}\n".encode(), "text/plain") for i in range(5)
    ]
    check(
        "queue cap: 201 x3 then 503 queue_full",
        [r.status_code for r in codes] == [201, 201, 201, 503, 503]
        and codes[3].json()["error"]["code"] == "queue_full",
        [r.status_code for r in codes],
    )
    rp = c.post(f"/api/versions/{codes[0].json()['version']['id']}/runs")
    check("queue cap: reprocess also refused 503", rp.status_code == 503)
    srv.stop()

    print("== D. Tesseract missing: partial results")
    srv = Server(8003, "no-ocr", {"SAARTHI_TESSERACT_CMD": "saarthi-gate-missing-tesseract"})
    c = srv.start()
    h = c.get("/api/health").json()
    check(
        "no OCR: health degraded, ocr unavailable",
        h["status"] == "degraded" and h["ocr"]["status"] != "available",
        h["ocr"]["status"],
    )
    run = wait(
        c,
        upload(c, "hi.pdf", (DATA / "hi-report.native.pdf").read_bytes(), "application/pdf").json()[
            "run"
        ]["id"],
    )
    p = c.get(f"/api/runs/{run['id']}/pages").json()[0]
    check(
        "no OCR: PDF with native text -> partially_completed, page unavailable, text kept",
        run["status"] == "partially_completed"
        and p["ocr_status"] == "unavailable"
        and p["block_count"] > 0,
        f"{run['status']} {p['ocr_status']} blocks={p['block_count']}",
    )
    run = wait(
        c,
        upload(
            c, "scan.pdf", (DATA / "en-form.scan-clean.pdf").read_bytes(), "application/pdf"
        ).json()["run"]["id"],
    )
    check(
        "no OCR: scan with no text -> failed ocr_unavailable",
        run["status"] == "failed" and run["error_code"] == "ocr_unavailable",
        run["error_code"],
    )
    srv.stop()
    db_consistency("no-OCR instance", srv.dir)

    print("== E. OCR page cap 2: skipped_limit")
    srv = Server(8004, "ocr-cap", {"SAARTHI_LIMITS__MAX_OCR_PAGES_PER_DOCUMENT": "2"})
    c = srv.start()
    run = wait(c, upload(c, "five.pdf", a4_scan_pdf(5), "application/pdf").json()["run"]["id"])
    st = [p["ocr_status"] for p in c.get(f"/api/runs/{run['id']}/pages").json()]
    check(
        "OCR cap: partially_completed, pages 3-5 skipped_limit",
        run["status"] == "partially_completed" and st == ["done"] * 2 + ["skipped_limit"] * 3,
        st,
    )
    srv.stop()
    db_consistency("OCR-cap instance", srv.dir)

    print("== F. hard kill of the API mid-job, then restart")
    srv = Server(8005, "restart", {"SAARTHI_LIMITS__ORPHAN_GRACE_SECONDS": "60"})
    c = srv.start()
    run_id = upload(c, "kill-scan.pdf", scan50, "application/pdf").json()["run"]["id"]
    wait_status(c, run_id, {"ocr_processing"})
    api_pid = srv.proc.pid
    kids = spawn_children(api_pid)
    check("restart: job child running before the kill", bool(kids), kids)
    srv.stop(signal.SIGKILL)
    time.sleep(3)
    alive = [
        k for k in kids if subprocess.run(["kill", "-0", k], capture_output=True).returncode == 0
    ]
    check("restart: orphaned job child exited by itself (parent watch)", not alive, alive)
    check("restart: no Tesseract left after the kill", not tesseract_pids(), tesseract_pids())
    # Leftovers a crash could leave: staged upload, job scratch dir, orphan objects.
    tmp = srv.dir / "tmp"
    part = tmp / f"{uuid.uuid4().hex}.part"
    part.write_bytes(b"partial")
    scratch = tmp / f"job-{uuid.uuid4()}"
    scratch.mkdir()
    (scratch / "page-1.png").write_bytes(b"x")
    old = os.urandom(32)
    old_sha, new_sha = hashlib.sha256(old).hexdigest(), hashlib.sha256(b"recent").hexdigest()
    objs = srv.dir / "storage/objects"
    for sha, data in ((old_sha, old), (new_sha, b"recent")):
        (objs / sha[:2]).mkdir(exist_ok=True)
        (objs / sha[:2] / sha).write_bytes(data)
    two_hours = time.time() - 7200
    os.utime(objs / old_sha[:2] / old_sha, (two_hours, two_hours))
    c = srv.start()
    check("restart: stale .part removed", not part.exists())
    check("restart: stale job scratch dir removed", not scratch.exists())
    check("restart: old orphan object removed", not (objs / old_sha[:2] / old_sha).exists())
    check("restart: recent orphan kept (grace period)", (objs / new_sha[:2] / new_sha).exists())
    run = wait(c, run_id, 180)
    check(
        "restart: interrupted run requeued and completed on attempt 2",
        run["status"] == "completed" and run["attempts"] == 2,
        f"{run['status']} attempts={run['attempts']} pages={run.get('page_count')}",
    )
    srv.stop()
    os.remove(objs / new_sha[:2] / new_sha)  # our planted recent orphan; not app data
    db_consistency("restart instance", srv.dir)

    print("== G. dev server database")
    db_consistency("dev server", dev_dir)
    passed = sum(ok for _, ok, _ in RESULTS)
    print(f"\n{passed}/{len(RESULTS)} checks passed")
    (GATE / "functional-results.json").write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False))
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
