"""PR 2.7 hardening: orphaned-object reconciliation and the simultaneous-upload cap.

Both were carried over from the PR 2.1 review (docs/LIMITS.md, "Upload disk usage").
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import ClientDisconnect

from app.config import Limits, Settings
from app.db.session import make_engine
from app.main import create_app
from app.middleware import RequestContextMiddleware
from app.services.maintenance import reconcile_orphans
from app.storage.objects import ObjectStore

DAY = 86_400

# --- Orphan reconciliation -------------------------------------------------------------


@pytest.fixture
def sessions(migrated: Settings) -> Iterator[sessionmaker[Session]]:
    engine = make_engine(migrated.data_dir)
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()


def fake_object(store: ObjectStore, digest: str, *, age: float = 0) -> Path:
    path = store.path_for(store.key_for(digest))
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.write_bytes(b"orphan bytes")
    if age:
        old = time.time() - age
        os.utime(path, (old, old))
    return path


def upload(client: TestClient, data: bytes = b"kept bytes") -> dict[str, Any]:
    r = client.post("/api/documents", files={"file": ("a.txt", data, "text/plain")})
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def stored_path(settings: Settings, body: dict[str, Any]) -> Path:
    store = ObjectStore(settings.data_dir)
    return store.path_for(store.key_for(body["version"]["sha256"]))


def test_genuine_orphan_is_removed(migrated: Settings, sessions: sessionmaker[Session]) -> None:
    orphan = fake_object(ObjectStore(migrated.data_dir), "a" * 64, age=DAY)
    report = reconcile_orphans(sessions, migrated)
    assert report is not None
    assert (report.removed, report.failed) == (1, 0)
    assert not orphan.exists()
    assert orphan.parent.is_dir()  # shard dirs are left alone


def test_recent_orphan_is_kept(migrated: Settings, sessions: sessionmaker[Session]) -> None:
    recent = fake_object(ObjectStore(migrated.data_dir), "b" * 64, age=60)
    report = reconcile_orphans(sessions, migrated)  # grace period: 3600 s
    assert report is not None
    assert (report.removed, report.recent) == (0, 1)
    assert recent.exists()


def test_referenced_object_is_kept_however_old(
    client: TestClient, migrated: Settings, sessions: sessionmaker[Session]
) -> None:
    path = stored_path(migrated, upload(client))
    old = time.time() - 30 * DAY
    os.utime(path, (old, old))
    report = reconcile_orphans(sessions, migrated)
    assert report is not None
    assert report.removed == 0
    assert path.read_bytes() == b"kept bytes"


def test_symlinks_and_foreign_entries_are_never_followed_or_deleted(
    migrated: Settings, sessions: sessionmaker[Session], tmp_path: Path
) -> None:
    store = ObjectStore(migrated.data_dir)
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / ("c" * 64)
    victim.write_bytes(b"not ours")
    old = time.time() - DAY
    os.utime(victim, (old, old))
    # A symlinked object, a symlinked shard dir and oddly named entries.
    (store.objects / "cc").mkdir()
    (store.objects / "cc" / ("c" * 64)).symlink_to(victim)
    (store.objects / "dd").symlink_to(outside, target_is_directory=True)
    (store.objects / "zz").mkdir()
    (store.objects / "cc" / "notes.txt").write_text("x")
    for entry in (store.objects / "cc" / "notes.txt", store.objects / "zz"):
        os.utime(entry, (old, old))
    report = reconcile_orphans(sessions, migrated)
    assert report is not None
    assert report.removed == 0
    assert report.skipped == 4  # object symlink, shard symlink, bad shard, bad name
    assert victim.read_bytes() == b"not ours"
    assert (store.objects / "cc" / ("c" * 64)).is_symlink()


@pytest.mark.leaves_tmp
def test_active_upload_temp_files_are_untouched(
    migrated: Settings, sessions: sessionmaker[Session]
) -> None:
    store = ObjectStore(migrated.data_dir)
    part = store.tmp / f"{'e' * 32}.part"
    part.write_bytes(b"in flight")
    old = time.time() - DAY
    os.utime(part, (old, old))
    reconcile_orphans(sessions, migrated)
    assert part.exists()  # tmp belongs to uploads; only the startup tmp sweep handles it


def test_concurrent_upload_is_protected_by_the_write_lock(
    client: TestClient,
    migrated: Settings,
    sessions: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An upload that has moved its object but not committed must not lose it."""
    moved, go = threading.Event(), threading.Event()
    real_put = ObjectStore.put

    def slow_put(self: ObjectStore, temp_path: Path, sha256: str) -> bool:
        created = real_put(self, temp_path, sha256)
        moved.set()
        go.wait(10)
        return created

    monkeypatch.setattr(ObjectStore, "put", slow_put)
    result: dict[str, Any] = {}
    uploader = threading.Thread(target=lambda: result.update(upload(client, b"racing")))
    uploader.start()
    assert moved.wait(10)
    reports: list[Any] = []
    # Grace 0 equivalent: "now" far in the future makes every file old enough.
    reconciler = threading.Thread(
        target=lambda: reports.append(reconcile_orphans(sessions, migrated, now=time.time() + DAY))
    )
    reconciler.start()
    reconciler.join(0.5)
    assert reconciler.is_alive(), "reconciliation must wait for the upload's write lock"
    go.set()
    uploader.join(10)
    reconciler.join(10)
    assert reports[0] is not None
    assert reports[0].removed == 0
    assert stored_path(migrated, result).read_bytes() == b"racing"


def test_restart_removes_orphans_left_by_a_hard_kill(migrated: Settings) -> None:
    """Simulates the hard-kill window: object moved, DB row never committed."""
    with TestClient(create_app(migrated)) as client:
        kept = stored_path(migrated, upload(client))
    orphan = fake_object(ObjectStore(migrated.data_dir), "f" * 64, age=2 * 3600)
    old = time.time() - DAY
    os.utime(kept, (old, old))
    with TestClient(create_app(migrated)) as client:  # restart
        assert client.get("/api/health").status_code == 200
    assert not orphan.exists()
    assert kept.exists()


def test_reconciliation_failure_never_blocks_startup(
    migrated: Settings, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def broken(*_: Any) -> Any:
        raise OSError("disk gone")

    monkeypatch.setattr(ObjectStore, "remove_orphans", broken)
    with TestClient(create_app(migrated)) as client:
        assert client.get("/api/health").status_code == 200
    assert "orphan_reconcile_failed" in capfd.readouterr().err


def test_unlink_failure_is_counted_not_raised(
    migrated: Settings, sessions: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_object(ObjectStore(migrated.data_dir), "9" * 64, age=DAY)

    def refuse(_: Any) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "unlink", refuse)
    report = reconcile_orphans(sessions, migrated)
    assert report is not None
    assert (report.removed, report.failed) == (0, 1)


def test_grace_period_is_validated() -> None:
    with pytest.raises(ValidationError):
        Limits(orphan_grace_seconds=10)


# --- Simultaneous-upload cap -----------------------------------------------------------


def scope(path: str = "/api/documents", method: str = "POST") -> dict[str, Any]:
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(b"host", b"testserver"), (b"content-type", b"multipart/form-data")],
    }


class Harness:
    """Drives the middleware directly: the inner app waits until told how to finish."""

    def __init__(self, limit: int = 2) -> None:
        self.release = asyncio.Event()
        self.entered = 0
        self.mode = "ok"
        self.mw = RequestContextMiddleware(
            self.app, ["testserver"], 1_000_000, max_concurrent_uploads=limit
        )

    async def app(self, scope: Any, receive: Any, send: Any) -> None:
        self.entered += 1
        await self.release.wait()
        if self.mode == "error":
            raise RuntimeError("handler failed")
        if self.mode == "disconnect":
            await receive()
            raise ClientDisconnect
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def call(self, s: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            if self.mode == "disconnect":
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        await self.mw(s or scope(), receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return start["status"], json.loads(body or b"{}")


def test_upload_cap_rejects_the_extra_upload_and_recovers() -> None:
    async def scenario() -> None:
        h = Harness(limit=2)
        first = [asyncio.create_task(h.call()) for _ in range(2)]
        await asyncio.sleep(0.01)
        status, body = await h.call()  # third, while two are in flight
        assert (status, body["error"]["code"]) == (429, "too_many_uploads")
        assert (h.entered, h.mw.active_uploads) == (2, 2)  # rejected before the handler
        h.release.set()
        assert [(await t)[0] for t in first] == [201, 201]
        assert h.mw.active_uploads == 0
        assert (await h.call())[0] == 201  # capacity is back

    asyncio.run(scenario())


@pytest.mark.parametrize(("mode", "status"), [("ok", 201), ("error", 500), ("disconnect", 500)])
def test_upload_slot_released_on_every_outcome(mode: str, status: int) -> None:
    async def scenario() -> None:
        h = Harness(limit=1)
        h.mode = mode
        h.release.set()
        assert (await h.call())[0] == status
        assert h.mw.active_uploads == 0

    asyncio.run(scenario())


def test_upload_slot_released_on_cancellation() -> None:
    async def scenario() -> None:
        h = Harness(limit=1)
        task = asyncio.create_task(h.call())
        await asyncio.sleep(0.01)
        assert h.mw.active_uploads == 1
        task.cancel()  # e.g. server shutdown while the body is streaming
        with pytest.raises(asyncio.CancelledError):
            await task
        assert h.mw.active_uploads == 0

    asyncio.run(scenario())


def test_upload_slot_released_when_body_over_cap() -> None:
    async def scenario() -> None:
        async def reads_body(scope: Any, receive: Any, send: Any) -> None:
            await receive()

        mw = RequestContextMiddleware(reads_body, ["testserver"], 10, max_concurrent_uploads=1)
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"x" * 100, "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        await mw(scope(), receive, send)
        assert sent[0]["status"] == 413
        assert mw.active_uploads == 0

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/documents", "GET"),
        ("/api/runs/x/cancel", "POST"),
        ("/api/versions/x/runs", "POST"),
        ("/api/documents/x/versions/extra", "POST"),
    ],
)
def test_only_upload_requests_take_a_slot(path: str, method: str) -> None:
    async def scenario() -> None:
        h = Harness(limit=1)
        busy = asyncio.create_task(h.call())  # holds the only upload slot
        await asyncio.sleep(0.01)
        other = asyncio.create_task(h.call(scope(path, method)))
        await asyncio.sleep(0.01)
        assert h.entered == 2  # not rejected
        h.release.set()
        await busy
        await other
        assert h.mw.active_uploads == 0

    asyncio.run(scenario())


def test_new_version_uploads_share_the_cap() -> None:
    async def scenario() -> None:
        h = Harness(limit=1)
        busy = asyncio.create_task(h.call())
        await asyncio.sleep(0.01)
        status, _ = await h.call(scope("/api/documents/abc/versions"))
        assert status == 429
        h.release.set()
        await busy

    asyncio.run(scenario())


@pytest.mark.parametrize("value", [0, -1, 65])
def test_upload_cap_is_validated(value: int) -> None:
    with pytest.raises(ValidationError):
        Limits(max_concurrent_uploads=value)


@pytest.mark.parametrize("settings", [{"max_concurrent_uploads": 1}], indirect=True)
def test_upload_cap_end_to_end(
    client: TestClient, migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import documents as svc

    entered, go = threading.Event(), threading.Event()
    real_ingest = svc.ingest

    def slow_ingest(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        go.wait(10)
        return real_ingest(*args, **kwargs)

    monkeypatch.setattr(svc, "ingest", slow_ingest)
    first: dict[str, Any] = {}
    t = threading.Thread(target=lambda: first.update(upload(client, b"first")))
    t.start()
    assert entered.wait(10)
    r = client.post("/api/documents", files={"file": ("b.txt", b"second", "text/plain")})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "too_many_uploads"
    go.set()
    t.join(10)
    assert first["version"]["sha256"]
    assert upload(client, b"third")["duplicate"] is False  # slot released
    assert list((migrated.data_dir / "tmp").iterdir()) == []


@pytest.mark.parametrize(
    "settings", [{"max_queued_jobs": 7, "max_concurrent_uploads": 8}], indirect=True
)
def test_queue_cap_holds_under_concurrent_reprocess(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Found by the soak: the capacity check must run under the write lock. Six different
    versions, so the per-version run-number constraint cannot mask the race; a short
    pause after the check widens the race window so a regression shows up reliably."""
    from app.services import runs as runs_svc

    real_check = runs_svc.check_queue_capacity

    def slow_check(*args: Any, **kwargs: Any) -> None:
        real_check(*args, **kwargs)
        time.sleep(0.1)

    monkeypatch.setattr(runs_svc, "check_queue_capacity", slow_check)
    versions = [upload(client, f"doc {i}".encode())["version"]["id"] for i in range(6)]
    barrier = threading.Barrier(6)  # 6 pending, cap 7: exactly one reprocess fits
    codes: list[int] = []

    def go(version_id: str) -> None:
        barrier.wait()
        codes.append(client.post(f"/api/versions/{version_id}/runs").status_code)

    threads = [threading.Thread(target=go, args=(v,)) for v in versions]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [202] + [503] * 5


def test_disk_full_during_upload_is_507_and_leaves_nothing(
    migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M7 reliability: ENOSPC while staging maps to ``storage_full``; no partial file and no
    row remain, and the next upload works once space is back."""
    import errno

    real = os.fdopen

    class Full:
        def __init__(self, f: Any) -> None:
            self.f = f

        def __enter__(self) -> Full:
            return self

        def __exit__(self, *_: Any) -> None:
            self.f.close()

        def write(self, _: bytes) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

    with TestClient(create_app(migrated)) as client:
        monkeypatch.setattr("app.ingestion.upload.os.fdopen", lambda fd, mode: Full(real(fd, mode)))
        r = client.post("/api/documents", files={"file": ("a.txt", b"some text", "text/plain")})
        assert r.status_code == 507
        assert r.json()["error"]["code"] == "storage_full"
        assert list((migrated.data_dir / "tmp").glob("*.part")) == []
        assert client.get("/api/documents").json()["items"] == []
        monkeypatch.undo()
        assert upload(client)["document"]["id"]
