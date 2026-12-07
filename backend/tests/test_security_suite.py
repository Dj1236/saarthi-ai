"""Consolidated security suite (PR 2.7): one end-to-end test per SECURITY.md threat
T1-T8 and T16, through the real API and, where processing matters, the spawned worker.

Deeper per-threat tests live next to the code they cover (test_ingestion*.py,
test_parsers_*.py, test_hardening.py); this file is the threat-model checklist.
Every fixture is SYNTHETIC.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Limits, Settings
from app.main import create_app
from app.orchestration.states import TERMINAL
from tests import filegen

EXE = b"MZ\x90\x00" + b"\x00" * 60 + b"PE\x00\x00"


def post(client: TestClient, name: str, data: bytes, mime: str = "application/octet-stream") -> Any:
    return client.post("/api/documents", files={"file": (name, data, mime)})


def code(r: Any) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def stored(settings: Settings) -> list[str]:
    root = settings.data_dir / "storage" / "objects"
    return sorted(p.name for p in root.rglob("*") if p.is_file())


@pytest.fixture
def live(migrated: Settings) -> Iterator[TestClient]:
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


def finish(client: TestClient, r: Any) -> dict[str, Any]:
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    end = time.monotonic() + 60
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in TERMINAL:
            return run  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_t1_path_traversal_filename(client: TestClient, migrated: Settings) -> None:
    r = post(client, "..%2F../../etc/passwd.txt", b"synthetic text", "text/plain")
    assert r.status_code == 201
    body = r.json()
    assert "/" not in body["document"]["display_name"]
    assert stored(migrated) == [body["version"]["sha256"]]  # stored by hash only
    assert not (migrated.data_dir.parent / "passwd.txt").exists()


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("invoice.pdf", EXE, "unsupported_file_type"),
        ("notes.txt", EXE, "unsupported_file_type"),
        ("report.txt", filegen.MINI_PDF, "extension_mismatch"),
        ("scan.png", filegen.image("JPEG"), "extension_mismatch"),
    ],
)
def test_t2_mime_and_extension_spoofing(
    client: TestClient, migrated: Settings, name: str, data: bytes, expected: str
) -> None:
    assert code(post(client, name, data, "application/pdf"))[1] == expected
    assert stored(migrated) == []


def test_t3_oversized_upload(client: TestClient, migrated: Settings) -> None:
    big = b"a" * (migrated.limits.max_upload_bytes + 1)
    assert code(post(client, "big.txt", big, "text/plain")) == (413, "file_too_large")
    assert stored(migrated) == []


def test_t4_zip_bomb_docx(client: TestClient, migrated: Settings) -> None:
    status, err = code(post(client, "bomb.docx", filegen.zip_bomb()))
    assert (status, err) == (422, "archive_limits_exceeded")
    assert stored(migrated) == []


def test_t5_image_bomb(client: TestClient, migrated: Settings) -> None:
    status, err = code(post(client, "bomb.png", filegen.png_header_only(50_000, 50_000)))
    assert (status, err) == (422, "image_too_large")
    assert stored(migrated) == []


@pytest.mark.parametrize(
    "data",
    [filegen.make_pdf([{"paragraphs": [["x" * 40]]}])[:300], b"%PDF-1.7\n" + b"\xff" * 2000],
    ids=["truncated", "garbage"],
)
def test_t6_hostile_pdf_fails_the_run_not_the_server(live: TestClient, data: bytes) -> None:
    run = finish(live, post(live, "hostile.pdf", data, "application/pdf"))
    assert (run["status"], run["error_code"]) == ("failed", "malformed_pdf")
    assert live.get("/api/health").status_code == 200


def test_t7_macro_enabled_document(client: TestClient, migrated: Settings) -> None:
    data = filegen.docx(main_ct=filegen.DOCM_MAIN)
    assert code(post(client, "macro.docx", data)) == (415, "macro_enabled_document")
    assert stored(migrated) == []


def test_t8_xxe_in_docx_is_not_resolved(live: TestClient, tmp_path: Any) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("XXE-SECRET")
    prolog = f'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file://{secret}">]>'
    data = filegen.raw_docx("<w:p><w:r><w:t>before &x; after</w:t></w:r></w:p>", prolog=prolog)
    run = finish(live, post(live, "xxe.docx", data))
    assert run["status"] in TERMINAL
    if run["status"] != "failed":
        pages = live.get(f"/api/runs/{run['id']}/pages/1").json()
        assert "XXE-SECRET" not in str(pages)


@pytest.mark.parametrize(
    "settings", [{"max_queued_jobs": 3, "max_concurrent_uploads": 2}], indirect=True
)
def test_t16_queue_cap(client: TestClient, migrated: Settings) -> None:
    """Many uploads: the queue cap holds (worker off, so nothing drains)."""
    codes = [
        post(client, f"{i}.txt", f"doc {i}".encode(), "text/plain").status_code for i in range(6)
    ]
    assert codes == [201, 201, 201, 503, 503, 503]
    assert len(stored(migrated)) == 3
