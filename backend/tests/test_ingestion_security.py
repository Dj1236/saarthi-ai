"""Security and failure-path tests for ingestion (PR 2.1 final review).

Each test names the SECURITY threat or review item it covers.
"""

from __future__ import annotations

import asyncio
import io
import os
import random
import struct
import threading
import warnings
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Limits, Settings
from app.db.models import Document, DocumentVersion, ProcessingRun
from app.db.session import make_engine
from app.errors import AppError
from app.ingestion import sniff as sniff_mod
from app.ingestion.sniff import sniff
from app.ingestion.upload import stage_upload
from app.services import documents as svc
from app.storage.objects import ObjectStore
from tests import filegen

BOUNDARY = "b0undary"
MULTIPART_HEAD = (
    f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n'
    "Content-Type: text/plain\r\n\r\n"
).encode()


def stored_objects(settings: Settings) -> list[Path]:
    return [p for p in (settings.data_dir / "storage" / "objects").rglob("*") if p.is_file()]


def tmp_entries(settings: Settings) -> list[Path]:
    return list((settings.data_dir / "tmp").iterdir())


def count(session: Session, model: Any) -> int:
    session.expire_all()
    return session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def cfg(client: TestClient) -> Iterator[Settings]:
    settings: Settings = client.app.state.settings  # type: ignore[attr-defined]
    yield settings
    assert tmp_entries(settings) == [], "temp files left behind"


def raw_post(app: Any, chunks: Iterator[bytes], headers: list[tuple[bytes, bytes]]) -> dict:
    """Drive the ASGI app directly so the test controls exactly what the server receives."""
    state: dict[str, Any] = {"consumed": 0, "status": None}

    async def receive() -> dict:
        chunk = next(chunks, None)
        if chunk is None:
            return {"type": "http.disconnect"}
        state["consumed"] += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            state["status"] = message["status"]

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/documents",
        "raw_path": b"/api/documents",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", f"multipart/form-data; boundary={BOUNDARY}".encode()),
            *headers,
        ],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    return state


# --- T20: cross-origin writes -------------------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("https://evil.example", 403),
        ("null", 403),  # sandboxed iframe, file:// page
        ("", 403),  # empty header: present but not trusted
        ("http://localhost:9999", 403),  # another local server on a different port
        ("https://localhost:5173", 403),  # scheme differs from the trusted origin
        ("http://localhost:5173/", 403),  # not an exact origin string
        ("HTTP://LOCALHOST:5173", 403),  # exact match only; browsers send lowercase
        ("http://evil.example\x00http://localhost:5173", 403),
        ("http://localhost:5173", 201),  # trusted: cors_origins
        ("http://testserver", 201),  # same origin as the Host header
        (None, 201),  # curl, scripts: no Origin header
    ],
)
def test_t20_origin_validation(
    client: TestClient, cfg: Settings, session: Session, origin: str | None, expected: int
) -> None:
    headers = {} if origin is None else {"Origin": origin}
    r = client.post(
        "/api/documents", files={"file": ("a.txt", b"hello", "text/plain")}, headers=headers
    )
    assert r.status_code == expected
    if expected == 403:
        assert r.json()["error"]["code"] == "forbidden_origin"
        assert stored_objects(cfg) == []
        assert count(session, Document) == 0


def test_t20_rejects_before_reading_the_body(client: TestClient, cfg: Settings) -> None:
    def body() -> Iterator[bytes]:
        yield MULTIPART_HEAD
        while True:
            yield b"a" * 65536

    state = raw_post(client.app, body(), [(b"origin", b"https://evil.example")])
    assert (state["status"], state["consumed"]) == (403, 0)


# --- T3: upload size enforcement ----------------------------------------------------------


def test_t3_chunked_body_stops_at_the_cap(client: TestClient, cfg: Settings) -> None:
    """An endless chunked body is cut off one chunk past the cap; disk use stays bounded."""
    chunk = 65536

    def body() -> Iterator[bytes]:
        yield MULTIPART_HEAD
        while True:
            yield b"a" * chunk

    state = raw_post(client.app, body(), [])
    cap = cfg.limits.max_upload_bytes + 64 * 1024
    assert state["status"] == 413
    assert cap < state["consumed"] <= cap + chunk
    assert stored_objects(cfg) == []


# --- Cleanup: disconnect, application failure, restart ------------------------------------


def test_client_disconnect_mid_upload_leaves_nothing(
    client: TestClient, cfg: Settings, session: Session
) -> None:
    def body() -> Iterator[bytes]:
        yield MULTIPART_HEAD
        yield b"a" * 300_000  # then the client goes away

    state = raw_post(client.app, body(), [])
    assert state["status"] != 500
    assert stored_objects(cfg) == []
    assert count(session, DocumentVersion) == 0


def test_failure_after_store_removes_object_and_rows(
    client: TestClient, cfg: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: Any) -> None:
        raise RuntimeError("simulated failure after the object was stored")

    monkeypatch.setattr(svc, "_queue_run", boom)
    r = client.post("/api/documents", files={"file": ("a.txt", b"hello", "text/plain")})
    assert r.status_code == 500
    assert stored_objects(cfg) == []
    assert (count(session, Document), count(session, DocumentVersion)) == (0, 0)


def test_failure_does_not_delete_an_object_it_did_not_create(
    client: TestClient, cfg: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An object left by a crash is reused; a later failure must not delete it."""
    store = ObjectStore(cfg.data_dir)
    leftover = store.tmp / f"{'e' * 32}.part"
    leftover.write_bytes(b"hello")
    store.put(leftover, "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")

    def boom(*_: Any) -> None:
        raise RuntimeError("simulated")

    monkeypatch.setattr(svc, "_queue_run", boom)
    client.post("/api/documents", files={"file": ("a.txt", b"hello", "text/plain")})
    assert len(stored_objects(cfg)) == 1


@pytest.mark.leaves_tmp
def test_restart_sweep_touches_only_app_temp_files(migrated: Settings, tmp_path: Path) -> None:
    from app.main import create_app

    tmp = migrated.data_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("must survive")
    (tmp / f"{'a' * 32}.part").write_bytes(b"partial")  # app-owned: removed
    (tmp / f"{'b' * 32}.part").symlink_to(outside)  # link removed, target kept
    (tmp / f"{'c' * 32}.part").mkdir()  # directory: skipped
    (tmp / "notes.part").write_text("x")  # foreign name: kept
    (tmp / "job-1").mkdir()  # future job scratch dirs: kept
    with TestClient(create_app(migrated)):
        names = sorted(p.name for p in tmp.iterdir())
    assert names == [f"{'c' * 32}.part", "job-1", "notes.part"]
    assert outside.read_text() == "must survive"


def test_stage_upload_never_follows_or_removes_an_existing_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    fixed = uuid.UUID(int=7)
    monkeypatch.setattr("app.ingestion.upload.uuid.uuid4", lambda: fixed)
    target = tmp_path / "victim.txt"
    target.write_text("original")
    link = tmp_path / f"{fixed.hex}.part"
    link.symlink_to(target)
    with pytest.raises(FileExistsError):
        stage_upload(io.BytesIO(b"attacker"), tmp_path, 100)
    assert link.is_symlink()
    assert target.read_text() == "original"


def test_staged_temp_file_is_owner_only(tmp_path: Path) -> None:
    path, _, _ = stage_upload(io.BytesIO(b"x"), tmp_path, 100)
    assert (path.stat().st_mode & 0o777) == 0o600


# --- Dedupe and versioning under concurrency ----------------------------------------------


@pytest.mark.parametrize(
    "settings", [{"max_concurrent_uploads": 8}], indirect=True
)  # race, not cap
def test_concurrent_identical_uploads_store_once(
    client: TestClient, cfg: Settings, session: Session
) -> None:
    barrier = threading.Barrier(6)
    codes: list[int] = []

    def go() -> None:
        barrier.wait()
        r = client.post("/api/documents", files={"file": ("a.txt", b"same bytes", "text/plain")})
        codes.append(r.status_code)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200] * 5 + [201]
    assert len(stored_objects(cfg)) == 1
    assert (count(session, Document), count(session, ProcessingRun)) == (1, 1)


@pytest.mark.parametrize(
    "settings", [{"max_concurrent_uploads": 8}], indirect=True
)  # race, not cap
def test_concurrent_new_versions_never_500(
    client: TestClient, cfg: Settings, session: Session
) -> None:
    doc = client.post("/api/documents", files={"file": ("a.txt", b"v1", "text/plain")})
    doc_id = doc.json()["document"]["id"]
    barrier = threading.Barrier(6)
    codes: list[int] = []

    def go(i: int) -> None:
        barrier.wait()
        r = client.post(
            f"/api/documents/{doc_id}/versions",
            files={"file": ("a.txt", f"v2-{i}".encode(), "text/plain")},
        )
        codes.append(r.status_code)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert set(codes) <= {201, 409}
    numbers = session.scalars(
        select(DocumentVersion.version_number).where(DocumentVersion.document_id == doc_id)
    ).all()
    assert sorted(numbers) == list(range(1, len(numbers) + 1))
    assert len(numbers) == 1 + codes.count(201)
    assert len(stored_objects(cfg)) == len(numbers), "orphaned object"


def test_lost_version_number_race_is_409_without_orphan(
    client: TestClient, cfg: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = client.post("/api/documents", files={"file": ("a.txt", b"v1", "text/plain")})
    monkeypatch.setattr(svc, "_next_version_number", lambda *_: 1)  # stale read
    r = client.post(
        f"/api/documents/{doc.json()['document']['id']}/versions",
        files={"file": ("a.txt", b"v2", "text/plain")},
    )
    assert (r.status_code, r.json()["error"]["code"]) == (409, "conflict")
    assert len(stored_objects(cfg)) == 1


def test_lost_dedupe_race_reports_duplicate(
    client: TestClient, cfg: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.post("/api/documents", files={"file": ("a.txt", b"same", "text/plain")})
    real = svc._existing_version
    calls = {"n": 0}

    def stale_once(s: Session, sha: str) -> DocumentVersion | None:
        calls["n"] += 1
        return None if calls["n"] == 1 else real(s, sha)

    monkeypatch.setattr(svc, "_existing_version", stale_once)
    r = client.post("/api/documents", files={"file": ("b.txt", b"same", "text/plain")})
    assert (r.status_code, r.json()["duplicate"]) == (200, True)
    assert len(stored_objects(cfg)) == 1
    assert count(session, Document) == 1


def test_sql_errors_do_not_leak_values(migrated: Settings) -> None:
    """A failing statement must not carry user values (e.g. filenames) into logs."""
    engine = make_engine(migrated.data_dir)
    try:
        with engine.connect() as conn, pytest.raises(IntegrityError) as exc:
            conn.execute(
                text("INSERT INTO documents (id, display_name, created_at) VALUES (:i, :n, :c)"),
                [{"i": "x", "n": "SECRET-NAME.pdf", "c": "2026-01-01"}] * 2,
            )
        assert "SECRET-NAME" not in str(exc.value)
    finally:
        engine.dispose()


# --- T4 / T7: ZIP and DOCX container validation -------------------------------------------


def _zip_with(entries: int, name_len: int = 4) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", filegen.DOCX_CT.format(ct=filegen.DOCX_MAIN))
        for i in range(entries):
            zf.writestr(f"{i:0{name_len}d}", b"")
    return buf.getvalue()


def _set_eocd_entries(data: bytes, n: int) -> bytes:
    at = data.rfind(b"PK\x05\x06")
    return data[: at + 8] + struct.pack("<HH", n, n) + data[at + 12 :]


def _encrypt_flag(data: bytes, name: bytes) -> bytes:
    b = bytearray(data)
    for sig, flag_at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = 0
        while (at := b.find(sig, at)) >= 0:
            name_at = at + (30 if sig == b"PK\x03\x04" else 46)
            if b[name_at : name_at + len(name)] == name:
                b[at + flag_at] |= 0x1
            at += 4
    return bytes(b)


def _duplicate_names() -> bytes:
    buf = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("[Content_Types].xml", filegen.DOCX_CT.format(ct=filegen.DOCX_MAIN))
            zf.writestr("word/document.xml", "<a/>")
            zf.writestr("WORD/document.xml", "<b/>")
    return buf.getvalue()


def _with_zip64_locator(data: bytes) -> bytes:
    at = data.rfind(b"PK\x05\x06")
    return data[:at] + b"PK\x06\x07" + b"\x00" * 16 + data[at:]


def _empty_zip() -> bytes:
    buf = io.BytesIO()
    zipfile.ZipFile(buf, "w").close()
    return buf.getvalue()


LIMITS = Limits(docx_max_zip_entries=50)
ZIP_CASES = [
    ("entries over limit", _zip_with(51), 422, "entries"),
    ("entry count understated in end record", _set_eocd_entries(_zip_with(60), 1), 422, "entries"),
    ("central directory too large", _zip_with(40, name_len=30_000), 422, "central_directory_size"),
    ("zip64 end record", _with_zip64_locator(filegen.docx()), 422, "zip64"),
    ("bomb by ratio", filegen.zip_bomb(), 422, "compression_ratio"),
    (
        "uncompressed total",
        filegen.docx(extra={f"m{i}": os.urandom(64) * 4 for i in range(3)}),
        422,
        "uncompressed_size",
    ),
    (
        "nested deflated zip",
        filegen.docx(extra={"word/embeddings/x.xlsx": filegen.plain_zip()}),
        422,
        "nested_archive",
    ),
    (
        "nested empty zip",
        filegen.docx(extra={"word/embeddings/x.bin": _empty_zip()}),
        422,
        "nested_archive",
    ),
    ("encrypted member", _encrypt_flag(filegen.docx(), b"word/document.xml"), 415, "malformed_zip"),
    ("duplicate entry names", _duplicate_names(), 415, "duplicate_entries"),
    ("corrupt deflate stream", filegen.corrupt_docx(), 415, "malformed_zip"),
    ("truncated archive", filegen.docx()[:-30], 415, "malformed_zip"),
    ("no end record", filegen.docx()[:200], 415, "malformed_zip"),
]


@pytest.mark.parametrize(
    ("label", "data", "code", "reason"), ZIP_CASES, ids=[c[0] for c in ZIP_CASES]
)
def test_t4_zip_container(tmp_path: Path, label: str, data: bytes, code: int, reason: str) -> None:
    limits = LIMITS
    if label == "uncompressed total":
        limits = Limits(docx_max_zip_entries=50, docx_max_uncompressed_bytes=500)
    path = tmp_path / "f.docx"
    path.write_bytes(data)
    with pytest.raises(AppError) as exc:
        sniff(path, "docx", limits)
    assert exc.value.status_code == code
    assert reason in (exc.value.details.get("limit"), exc.value.details.get("reason"))


def test_t4_entry_precheck_runs_before_zipfile_parses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def must_not_open(*_: Any, **__: Any) -> None:
        raise AssertionError("zipfile parsed an archive the end record already rejected")

    path = tmp_path / "f.docx"
    path.write_bytes(_zip_with(51))
    monkeypatch.setattr(sniff_mod.zipfile, "ZipFile", must_not_open)
    with pytest.raises(AppError):
        sniff(path, "docx", LIMITS)


def test_password_protected_word_file_is_415(tmp_path: Path) -> None:
    """Word's own encryption wraps the file in an OLE container, not a ZIP."""
    path = tmp_path / "secret.docx"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512)
    with pytest.raises(AppError) as exc:
        sniff(path, "docx", Limits())
    assert (exc.value.status_code, exc.value.code) == (415, "unsupported_file_type")


# --- T5: images are checked from the header only ------------------------------------------


def test_t5_image_check_never_decodes_pixels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import ImageFile

    def no_load(*_: Any) -> None:
        raise AssertionError("pixels decoded during upload")

    monkeypatch.setattr(ImageFile.ImageFile, "load", no_load)
    for ext, data in (("png", filegen.image("PNG")), ("jpg", filegen.image("JPEG"))):
        path = tmp_path / f"f.{ext}"
        path.write_bytes(data)
        sniff(path, ext, Limits())


def test_t5_only_the_sniffed_plugin_parses_the_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    seen: list[Any] = []
    real = Image.open

    def spy(fp: Any, mode: str = "r", formats: Any = None) -> Any:
        seen.append(formats)
        return real(fp, mode, formats)

    monkeypatch.setattr(sniff_mod.Image, "open", spy)
    path = tmp_path / "f.png"
    path.write_bytes(filegen.image("PNG"))
    sniff(path, "png", Limits())
    assert seen == [["PNG"]]


# --- Robustness: mutated inputs only ever raise AppError ----------------------------------


@pytest.mark.parametrize(
    ("ext", "seed"),
    [("docx", filegen.docx()), ("png", filegen.image("PNG")), ("jpg", filegen.image("JPEG"))],
)
def test_mutated_files_fail_cleanly(tmp_path: Path, ext: str, seed: bytes) -> None:
    rnd = random.Random(20261206)  # noqa: S311  # deterministic fuzzing, not crypto
    path = tmp_path / f"f.{ext}"
    for _ in range(300):
        data = bytearray(seed)
        for _ in range(rnd.randint(1, 8)):
            data[rnd.randrange(len(data))] = rnd.randrange(256)
        if rnd.random() < 0.2:
            data = data[: rnd.randrange(8, len(data))]
        path.write_bytes(bytes(data))
        status = 200
        try:
            sniff(path, ext, Limits())
        except AppError as exc:  # anything else propagates and fails the test
            status = exc.status_code
        assert status in (200, 415, 422)
