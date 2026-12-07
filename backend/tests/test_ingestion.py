from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import DocumentVersion, ProcessingRun
from app.enums import RunStatus
from app.ingestion.upload import sanitize_filename
from tests import filegen

HINDI_TXT = "नमस्ते दुनिया\nक्ष‍ि ZWJ test\n".encode()
GUJARATI_TXT = "﻿નમસ્તે દુનિયા\n".encode()

ACCEPTED = [
    ("a.pdf", filegen.MINI_PDF, "application/pdf"),
    (
        "a.docx",
        filegen.docx(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    ("hi.txt", HINDI_TXT, "text/plain; charset=utf-8"),
    ("gu.txt", GUJARATI_TXT, "text/plain; charset=utf-8"),
    ("u16.txt", "﻿hello".encode("utf-16-le"), "text/plain; charset=utf-8"),
    ("a.png", filegen.image("PNG"), "image/png"),
    ("a.JPG", filegen.image("JPEG"), "image/jpeg"),
    ("a.jpeg", filegen.image("JPEG", seed=9), "image/jpeg"),
]

REJECTED = [
    ("pdf-as-png.png", filegen.MINI_PDF, 415, "extension_mismatch"),
    ("html-as-pdf.pdf", b"<html><script>alert(1)</script></html>", 415, "unsupported_file_type"),
    ("exe-as-txt.txt", b"MZ\x90\x00\x03\x00\x00\x00", 415, "unsupported_file_type"),
    ("macro.docx", filegen.docx(filegen.DOCM_MAIN), 415, "macro_enabled_document"),
    ("vba.docx", filegen.docx(extra={"word/vbaProject.bin": b"x"}), 415, "macro_enabled_document"),
    ("zip.docx", filegen.plain_zip(), 415, "unsupported_file_type"),
    ("poly.pdf", filegen.polyglot_pdf_zip(), 415, "unsupported_file_type"),
    ("latin1.txt", "café".encode("latin-1"), 422, "invalid_encoding"),
    ("empty.txt", b"", 422, "empty_file"),
    ("bomb.docx", filegen.zip_bomb(), 422, "archive_limits_exceeded"),
    (
        "nested.docx",
        filegen.docx(extra={"word/embeddings/inner.bin": filegen.plain_zip()}),
        422,
        "archive_limits_exceeded",
    ),
    ("corrupt.docx", filegen.corrupt_docx(), 415, "unsupported_file_type"),
    ("huge.png", filegen.png_header_only(8000, 8000), 422, "image_too_large"),
    ("thin.png", filegen.png_header_only(20_000, 2), 422, "image_too_large"),
    ("broken.png", filegen.image("PNG")[:20], 422, "malformed_image"),
    ("jpeg-in-png.png", filegen.image("JPEG"), 415, "extension_mismatch"),
    ("a.exe", b"MZ", 415, "unsupported_file_type"),
    ("noext", b"hello", 415, "unsupported_file_type"),
]


def upload(client: TestClient, name: str, data: bytes, mime: str = "application/octet-stream"):  # type: ignore[no-untyped-def]
    return client.post("/api/documents", files={"file": (name, data, mime)})


def stored_objects(settings: Settings) -> list[Path]:
    return [p for p in (settings.data_dir / "storage" / "objects").rglob("*") if p.is_file()]


def tmp_files(settings: Settings) -> list[Path]:
    return list((settings.data_dir / "tmp").iterdir())


@pytest.fixture
def settings_after(client: TestClient) -> Iterator[Settings]:
    settings: Settings = client.app.state.settings  # type: ignore[attr-defined]
    yield settings
    assert tmp_files(settings) == [], "upload left temp files behind"


@pytest.mark.parametrize(("name", "data", "mime"), ACCEPTED)
def test_supported_formats_accepted(
    client: TestClient, settings_after: Settings, name: str, data: bytes, mime: str
) -> None:
    r = upload(client, name, data, "text/html")  # client MIME is recorded, never trusted
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["duplicate"] is False
    assert body["version"]["detected_mime"] == mime
    assert body["version"]["client_mime"] == "text/html"
    assert body["run"]["status"] == "queued"
    stored = stored_objects(settings_after)
    assert len(stored) == 1
    assert stored[0].name == body["version"]["sha256"]
    assert stored[0].read_bytes() == data
    assert oct(stored[0].stat().st_mode & 0o777) == "0o600"


@pytest.mark.parametrize(("name", "data", "code", "error"), REJECTED)
def test_rejections_store_nothing(
    client: TestClient, settings_after: Settings, name: str, data: bytes, code: int, error: str
) -> None:
    r = upload(client, name, data)
    assert (r.status_code, r.json()["error"]["code"]) == (code, error)
    assert stored_objects(settings_after) == []
    assert client.get("/api/stats").json()["documents"] == 0


def test_oversized_upload_rejected_by_declared_length(
    client: TestClient, settings_after: Settings
) -> None:
    data = b"a" * (settings_after.limits.max_upload_bytes + 128 * 1024)
    r = upload(client, "big.txt", data)
    assert (r.status_code, r.json()["error"]["code"]) == (413, "file_too_large")
    assert stored_objects(settings_after) == []


def test_oversized_upload_rejected_while_streaming(
    client: TestClient, settings_after: Settings
) -> None:
    """Chunked body with no Content-Length: the cap must trip mid-stream."""
    boundary = "b0undary"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
    ).encode()
    chunk = b"a" * (1024 * 1024)
    total = settings_after.limits.max_upload_bytes // len(chunk) + 2

    def body() -> Iterator[bytes]:
        yield head
        for _ in range(total):
            yield chunk
        yield f"\r\n--{boundary}--\r\n".encode()

    r = client.post(
        "/api/documents",
        content=body(),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert (r.status_code, r.json()["error"]["code"]) == (413, "file_too_large")
    assert stored_objects(settings_after) == []


def test_file_over_limit_but_body_under_cap_rejected(
    client: TestClient, settings_after: Settings
) -> None:
    data = b"a" * (settings_after.limits.max_upload_bytes + 1)
    r = upload(client, "edge.txt", data)
    assert (r.status_code, r.json()["error"]["code"]) == (413, "file_too_large")


def test_duplicate_upload_returns_existing(
    client: TestClient, settings_after: Settings, session: Session
) -> None:
    first = upload(client, "a.png", filegen.image())
    second = upload(client, "renamed.png", filegen.image())
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["document"]["id"] == first.json()["document"]["id"]
    assert second.json()["run"] is None
    assert len(stored_objects(settings_after)) == 1
    assert session.scalar(select(func.count()).select_from(ProcessingRun)) == 1


def test_new_version_and_identical_version_conflict(
    client: TestClient, settings_after: Settings
) -> None:
    doc_id = upload(client, "a.png", filegen.image(seed=1)).json()["document"]["id"]
    v2 = client.post(
        f"/api/documents/{doc_id}/versions", files={"file": ("a2.png", filegen.image(seed=2))}
    )
    assert v2.status_code == 201
    assert v2.json()["version"]["version_number"] == 2
    assert [v["version_number"] for v in v2.json()["document"]["versions"]] == [1, 2]
    same = client.post(
        f"/api/documents/{doc_id}/versions", files={"file": ("a3.png", filegen.image(seed=2))}
    )
    assert (same.status_code, same.json()["error"]["code"]) == (409, "conflict")
    missing = client.post(
        "/api/documents/nope/versions", files={"file": ("x.png", filegen.image(seed=3))}
    )
    assert missing.status_code == 404


@pytest.mark.parametrize(
    ("raw", "display", "ext"),
    [
        ("../../etc/passwd.pdf", "passwd.pdf", "pdf"),
        ("..\\..\\win\\x.PDF", "x.PDF", "pdf"),
        ("a\x00b.txt", "ab.txt", "txt"),
        ("invoice‮fdp.exe", "invoicefdp.exe", "exe"),
        ("बिल‍.pdf", "बिल‍.pdf", "pdf"),
        ("..", "document", ""),
        (None, "document", ""),
        ("x" * 300 + ".pdf", "x" * 251 + ".pdf", "pdf"),
    ],
)
def test_sanitize_filename(raw: str | None, display: str, ext: str) -> None:
    assert sanitize_filename(raw) == (display, ext)


def test_traversal_filename_stored_by_hash_only(
    client: TestClient, settings_after: Settings
) -> None:
    r = upload(client, "../../../outside.txt", b"hello")
    assert r.status_code == 201
    assert r.json()["document"]["display_name"] == "outside.txt"
    assert not (settings_after.data_dir.parent / "outside.txt").exists()
    assert stored_objects(settings_after)[0].name == r.json()["version"]["sha256"]


def test_queue_full(client: TestClient, settings_after: Settings) -> None:
    settings_after.limits.max_queued_jobs = 1
    assert upload(client, "a.txt", b"one").status_code == 201
    r = upload(client, "b.txt", b"two")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "queue_full")
    assert len(stored_objects(settings_after)) == 1


def test_list_filter_paginate_and_detail(client: TestClient, settings_after: Settings) -> None:
    for i in range(3):
        upload(client, f"note-{i}.txt", f"text {i}".encode())
    upload(client, "scan_100%.png", filegen.image(seed=5))

    page1 = client.get("/api/documents", params={"limit": 2}).json()
    assert len(page1["items"]) == 2
    page2 = client.get("/api/documents", params={"limit": 2, "cursor": page1["next_cursor"]}).json()
    assert page2["next_cursor"] is None
    ids = [d["id"] for d in page1["items"] + page2["items"]]
    assert len(set(ids)) == 4

    pngs = client.get("/api/documents", params={"type": "png"}).json()["items"]
    assert [d["display_name"] for d in pngs] == ["scan_100%.png"]
    assert (
        client.get("/api/documents", params={"q": "100%"}).json()["items"][0]["id"] == pngs[0]["id"]
    )
    assert client.get("/api/documents", params={"q": "_"}).json()["items"][0]["id"] == pngs[0]["id"]
    queued = client.get("/api/documents", params={"status": "queued"}).json()["items"]
    assert len(queued) == 4
    assert client.get("/api/documents", params={"status": "completed"}).json()["items"] == []
    assert client.get("/api/documents", params={"cursor": "!!bad"}).status_code == 422
    assert client.get("/api/documents", params={"limit": 101}).status_code == 422

    detail = client.get(f"/api/documents/{ids[0]}").json()
    assert detail["latest_run"]["status"] == "queued"
    assert client.get("/api/documents/missing").status_code == 404


def test_download_original_is_attachment(client: TestClient, settings_after: Settings) -> None:
    payload = b"<script>alert(1)</script> plain text"
    doc_id = upload(client, "x.txt", payload).json()["document"]["id"]
    r = client.get(f"/api/documents/{doc_id}/file")
    assert r.status_code == 200
    assert r.content == payload
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-type"].startswith("text/plain")
    assert client.get(f"/api/documents/{doc_id}/file", params={"version": 9}).status_code == 404


def test_startup_sweeps_stale_temp_files(migrated: Settings) -> None:
    from app.main import create_app

    tmp = migrated.data_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / f"{'d' * 32}.part").write_bytes(b"partial")
    with TestClient(create_app(migrated)):
        assert list(tmp.iterdir()) == []


def test_run_row_is_queued_not_processed(client: TestClient, session: Session) -> None:
    upload(client, "a.txt", b"queued only")
    run = session.scalars(select(ProcessingRun)).one()
    assert run.status is RunStatus.QUEUED
    assert run.attempts == 0
    version = session.get(DocumentVersion, run.document_version_id)
    assert version is not None
    assert version.storage_key == f"objects/{version.sha256[:2]}/{version.sha256}"


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("https://evil.example", 403),
        ("null", 403),
        ("http://localhost:5173", 201),  # Vite dev server (cors_origins)
        ("http://testserver", 201),  # same origin as the Host header
        (None, 201),  # non-browser client
    ],
)
def test_cross_origin_writes_rejected(
    client: TestClient, settings_after: Settings, origin: str | None, expected: int
) -> None:
    """SECURITY T20: a foreign page must not be able to upload via a simple request."""
    headers = {"Origin": origin} if origin else {}
    r = client.post(
        "/api/documents", files={"file": ("a.txt", b"hi", "text/plain")}, headers=headers
    )
    assert r.status_code == expected
    if expected == 403:
        assert r.json()["error"]["code"] == "forbidden_origin"
        assert stored_objects(settings_after) == []


def test_cross_origin_reads_not_blocked_by_origin_check(client: TestClient) -> None:
    assert (
        client.get("/api/documents", headers={"Origin": "https://evil.example"}).status_code == 200
    )
