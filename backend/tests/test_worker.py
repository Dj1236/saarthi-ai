"""Job runner and process isolation (PR 2.2: AC-2.2.1 to AC-2.2.7, SPEC FR-JOB, NFR-6).

Every job here runs in a real spawned child process; the fakes in fake_pipelines.py
stand in only for the parser.
"""

from __future__ import annotations

import io
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Limits, Settings
from app.db.models import ProcessingRun
from app.db.session import make_engine
from app.enums import RunStatus
from app.main import create_app
from app.orchestration import queue
from app.orchestration.states import TERMINAL, IllegalTransitionError, check_transition
from app.orchestration.worker import Worker
from app.services import documents as docs
from tests import fake_pipelines

FAKES = "tests.fake_pipelines"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_for(predicate: Callable[[], Any], timeout: float = 30.0) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if value := predicate():
            return value
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


_counter = iter(range(10**6))


def queued_run(session: Session, settings: Settings, content: bytes | None = None) -> ProcessingRun:
    """A real queued run with a stored object, created through the ingest service."""
    data = content or f"doc {next(_counter)}".encode()
    result = docs.ingest(session, settings, io.BytesIO(data), "a.txt", None)
    assert result.run is not None
    return session.get_one(ProcessingRun, result.run.id)


@pytest.fixture
def record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "record"
    path.mkdir()
    monkeypatch.setenv("SAARTHI_TEST_RECORD", str(path))
    return path


def worker_settings(settings: Settings, **limits: Any) -> Settings:
    # Generous by default: spawn + coverage on a 2-CPU CI runner can take over a second.
    # Tests that expect a timeout set their own short value.
    base = {"job_timeout_base_seconds": 10, "worker_concurrency": 1, "ocr_threads_per_job": 1}
    return settings.model_copy(
        update={"worker_enabled": True, "limits": Limits(**{**base, **limits})}
    )


@pytest.fixture
def run_app(migrated: Settings) -> Iterator[Callable[..., TestClient]]:
    """Start the app with a given fake pipeline; asserts no child or scratch dir is left."""
    clients: list[TestClient] = []

    def start(pipeline: str, **limits: Any) -> TestClient:
        app = create_app(worker_settings(migrated, **limits), pipeline=f"{FAKES}:{pipeline}")
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield start
    for c in clients:
        c.__exit__(None, None, None)
    assert mp.active_children() == []
    assert [p.name for p in (migrated.data_dir / "tmp").iterdir()] == []


def upload(client: TestClient, content: bytes = b"hello") -> str:
    r = client.post("/api/documents", files={"file": ("a.txt", content, "text/plain")})
    assert r.status_code == 201, r.text
    return str(r.json()["run"]["id"])


def wait_terminal(client: TestClient, run_id: str, timeout: float = 30.0) -> dict[str, Any]:
    def done() -> dict[str, Any] | None:
        body = client.get(f"/api/runs/{run_id}").json()
        return body if body["status"] in TERMINAL else None

    return wait_for(done, timeout)  # type: ignore[no-any-return]


# --- State machine (FR-JOB-1) -------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (RunStatus.QUEUED, RunStatus.VALIDATING),
        (RunStatus.QUEUED, RunStatus.CANCELLED),
        (RunStatus.VALIDATING, RunStatus.PARSING),
        (RunStatus.PARSING, RunStatus.OCR_PROCESSING),
        (RunStatus.PARSING, RunStatus.NORMALIZING),
        (RunStatus.OCR_PROCESSING, RunStatus.QUEUED),
        (RunStatus.NORMALIZING, RunStatus.PARTIALLY_COMPLETED),
        (RunStatus.PARSING, RunStatus.FAILED),
    ],
)
def test_legal_transitions(current: RunStatus, target: RunStatus) -> None:
    check_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (RunStatus.QUEUED, RunStatus.PARSING),  # must be claimed first
        (RunStatus.QUEUED, RunStatus.COMPLETED),
        (RunStatus.QUEUED, RunStatus.FAILED),  # a queued run is only claimed or cancelled
        (RunStatus.NORMALIZING, RunStatus.PARSING),  # never backwards
        (RunStatus.OCR_PROCESSING, RunStatus.VALIDATING),
        *[(t, RunStatus.QUEUED) for t in TERMINAL],  # terminal is final
        *[(t, RunStatus.PARSING) for t in TERMINAL],
    ],
)
def test_illegal_transitions(current: RunStatus, target: RunStatus) -> None:
    with pytest.raises(IllegalTransitionError):
        check_transition(current, target)


# --- Queue ----------------------------------------------------------------------------------


def test_claim_is_atomic_across_threads(migrated: Settings, session: Session) -> None:
    queued_run(session, migrated)  # one queued run
    engine = make_engine(migrated.data_dir)
    factory = sessionmaker(engine)
    barrier = threading.Barrier(8)
    claimed: list[str | None] = []

    def go() -> None:
        with factory() as s:
            barrier.wait()
            claimed.append(queue.claim(s))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    engine.dispose()
    assert len([c for c in claimed if c]) == 1


def test_recover_after_restart(migrated: Settings, session: Session) -> None:
    """AC-2.2.5: active runs are requeued, failed when out of attempts, or cancelled."""
    runs = [queued_run(session, migrated) for _ in range(3)]
    for run, (attempts, cancel) in zip(runs, [(1, False), (2, False), (1, True)], strict=True):
        run.status, run.attempts, run.max_attempts = RunStatus.PARSING, attempts, 2
        run.cancel_requested = cancel
    session.commit()
    assert queue.recover(session) == {"requeued": 1, "failed": 1, "cancelled": 1}
    session.expire_all()
    assert [(r.status, r.error_code) for r in runs] == [
        (RunStatus.QUEUED, None),
        (RunStatus.FAILED, "worker_crashed"),
        (RunStatus.CANCELLED, "cancelled"),
    ]


# --- Outcomes -----------------------------------------------------------------------------


def test_success(run_app: Callable[..., TestClient]) -> None:
    client = run_app("ok")
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == ("completed", 1, None)
    assert run["stage_timings_ms"]["child_ms"] > 0


def test_ocr_progress_moves_stage(run_app: Callable[..., TestClient]) -> None:
    client = run_app("ocr_stage")
    run_id = upload(client)
    seen = wait_for(lambda: client.get(f"/api/runs/{run_id}").json()["status"] == "ocr_processing")
    assert seen
    assert wait_terminal(client, run_id)["status"] == "completed"


@pytest.mark.parametrize(
    ("pipeline", "code"),
    [
        ("normalization_leaks", "normalization_failed"),
        ("detection_leaks", "language_detection_failed"),
    ],
)
def test_m3_stage_failure_is_final_and_never_leaks_text(
    run_app: Callable[..., TestClient],
    capfd: pytest.CaptureFixture[str],
    pipeline: str,
    code: str,
) -> None:
    """M3 PR 3.3: a stage failure has a deterministic code, is not retried and stores no
    pages; neither the run nor the logs carry the document text (NFR-8)."""
    client = run_app(pipeline, job_max_attempts=2)
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == ("failed", 1, code)
    assert client.get(f"/api/runs/{run['id']}/pages").json() == []
    logs = capfd.readouterr().err
    assert "SECRET" not in str(run)
    assert "SECRET" not in logs


def test_m3_stages_move_forward(run_app: Callable[..., TestClient]) -> None:
    """M3 PR 3.3: normalizing, then detecting_language, then a terminal state."""
    client = run_app("m3_stages")
    run_id = upload(client)
    seen: list[str] = []

    def record() -> bool:
        status = client.get(f"/api/runs/{run_id}").json()["status"]
        if not seen or seen[-1] != status:
            seen.append(status)
        return status in {s.value for s in TERMINAL}

    assert wait_for(record)
    assert seen[-1] == "completed"
    assert seen.index("normalizing") < seen.index("detecting_language")


@pytest.mark.parametrize(
    ("pipeline", "stage"),
    [("normalizing_then_hang", "normalizing"), ("detecting_then_hang", "detecting_language")],
)
def test_cancel_during_m3_stage(
    run_app: Callable[..., TestClient], pipeline: str, stage: str
) -> None:
    """M3 PR 3.3: a cancel between or during the M3 stages ends cancelled with no pages."""
    client = run_app(pipeline)
    run_id = upload(client)
    assert wait_for(lambda: client.get(f"/api/runs/{run_id}").json()["status"] == stage)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    run = wait_terminal(client, run_id)
    assert (run["status"], run["error_code"]) == ("cancelled", "cancelled")
    assert client.get(f"/api/runs/{run_id}/pages").json() == []


def test_unanalysed_result_is_refused(run_app: Callable[..., TestClient]) -> None:
    """The parent stores only normalised, language-checked output (M3-PLAN §5.8)."""
    client = run_app("unanalysed")
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["error_code"]) == ("failed", "internal_error")
    assert client.get(f"/api/runs/{run['id']}/pages").json() == []


def test_hanging_parser_times_out_retries_once_then_fails(
    run_app: Callable[..., TestClient],
) -> None:
    """AC-2.2.1 / SPEC AC-2.6."""
    client = run_app("hang", job_timeout_base_seconds=1, job_max_attempts=2)
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == (
        "failed",
        2,
        "processing_timeout",
    )


@pytest.mark.parametrize(
    ("pipeline", "code"), [("hang", "processing_timeout"), ("crash", "worker_crashed")]
)
def test_retry_claimed_by_another_worker_gets_a_clean_scratch_dir(
    run_app: Callable[..., TestClient],
    monkeypatch: pytest.MonkeyPatch,
    pipeline: str,
    code: str,
) -> None:
    """Found by the M2 final gate: with 2 workers, the requeued retry could be claimed before
    the first worker removed ``job-<run id>``. The retry's mkdir then failed and the run ended
    as ``internal_error`` instead of being retried. A slow rmtree widens that window."""
    real_rmtree = shutil.rmtree

    def slow_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        time.sleep(0.3)
        real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", slow_rmtree)
    client = run_app(pipeline, job_timeout_base_seconds=1, worker_concurrency=2)
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == ("failed", 2, code)


def test_crashing_child_is_worker_crashed_and_api_stays_up(
    run_app: Callable[..., TestClient],
) -> None:
    """AC-2.2.2."""
    client = run_app("crash")
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == ("failed", 2, "worker_crashed")
    assert client.get("/api/health").status_code == 200


def test_parser_exception_is_final_and_never_leaks_text(
    run_app: Callable[..., TestClient], capfd: pytest.CaptureFixture[str]
) -> None:
    """NFR-8: the exception type is logged for debugging; its message (document text) is not."""
    client = run_app("raises")
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == ("failed", 1, "parser_error")
    logs = capfd.readouterr().err
    assert "SECRET" not in str(run)
    assert "SECRET" not in logs
    assert '"exception": "ValueError"' in logs


def test_deterministic_error_is_not_retried(run_app: Callable[..., TestClient]) -> None:
    client = run_app("deterministic")
    run = wait_terminal(client, upload(client))
    assert (run["status"], run["attempts"], run["error_code"]) == ("failed", 1, "encrypted_pdf")


def test_concurrency_never_exceeds_limit(run_app: Callable[..., TestClient], record: Path) -> None:
    """AC-2.2.3: 5 runs with concurrency 2; overlap is measured from the children's clocks."""
    client = run_app("slow_record", worker_concurrency=2)
    ids = [upload(client, f"doc {i}".encode()) for i in range(5)]
    for run_id in ids:
        assert wait_terminal(client, run_id, 60)["status"] == "completed"
    spans = [tuple(map(float, p.read_text().split()[1:])) for p in record.glob("*.span")]
    assert len(spans) == 5
    events = sorted([(s, 1) for s, _ in spans] + [(e, -1) for _, e in spans])
    running = peak = 0
    for _, delta in events:
        running += delta
        peak = max(peak, running)
    assert peak == 2


def test_cancel_running_job_kills_child(run_app: Callable[..., TestClient], record: Path) -> None:
    """AC-2.2.4."""
    client = run_app("pid_then_hang", job_timeout_base_seconds=60)
    run_id = upload(client)
    pid = int(
        wait_for(
            lambda: (record / f"{run_id}.pid").exists() and (record / f"{run_id}.pid").read_text()
        )
    )
    assert pid_alive(pid)
    r = client.post(f"/api/runs/{run_id}/cancel")
    assert r.status_code == 202
    run = wait_terminal(client, run_id)
    assert (run["status"], run["error_code"]) == ("cancelled", "cancelled")
    assert not pid_alive(pid)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 409


def test_cancel_queued_run_is_immediate(client: TestClient) -> None:
    run_id = upload(client)  # worker disabled: stays queued
    r = client.post(f"/api/runs/{run_id}/cancel")
    assert (r.status_code, r.json()["status"]) == (202, "cancelled")


@pytest.mark.parametrize(
    ("pipeline", "status"),
    [
        ("scratch_then_ok", "completed"),
        ("scratch_then_raise", "failed"),
        ("scratch_then_hang", "failed"),  # timeout, twice
    ],
)
def test_scratch_dir_removed(
    run_app: Callable[..., TestClient], migrated: Settings, pipeline: str, status: str
) -> None:
    """AC-2.2.6 (cancel is covered by test_cancel_running_job_kills_child via run_app)."""
    client = run_app(pipeline, job_timeout_base_seconds=2)
    run_id = upload(client)
    assert wait_terminal(client, run_id, 60)["status"] == status
    assert not (migrated.data_dir / "tmp" / f"job-{run_id}").exists()


def test_reprocess_creates_new_run_and_keeps_old(run_app: Callable[..., TestClient]) -> None:
    """AC-2.2.7."""
    client = run_app("ok")
    first = wait_terminal(client, upload(client))
    r = client.post(f"/api/versions/{first['document_version_id']}/runs")
    assert r.status_code == 202
    second = wait_terminal(client, r.json()["id"])
    assert (second["run_number"], second["status"]) == (2, "completed")
    assert client.get(f"/api/runs/{first['id']}").json() == first
    runs = client.get(f"/api/documents/{first['document_id']}/runs").json()
    assert [x["run_number"] for x in runs] == [1, 2]


def test_restart_recovers_interrupted_run(migrated: Settings, session: Session) -> None:
    """AC-2.2.5 end to end: a run left `parsing` by a dead process completes after restart."""
    run = queued_run(session, migrated, b"interrupted")
    run.status, run.attempts = RunStatus.PARSING, 1
    session.commit()
    app = create_app(worker_settings(migrated), pipeline=f"{FAKES}:ok")
    with TestClient(app) as client:
        body = wait_terminal(client, run.id)
    assert (body["status"], body["attempts"]) == ("completed", 2)


def test_shutdown_kills_child_and_requeues_without_spending_an_attempt(
    migrated: Settings, record: Path, session: Session
) -> None:
    app = create_app(
        worker_settings(migrated, job_timeout_base_seconds=60), pipeline=f"{FAKES}:pid_then_hang"
    )
    with TestClient(app) as client:
        run_id = upload(client)
        pid = int(
            wait_for(
                lambda: (
                    (record / f"{run_id}.pid").exists() and (record / f"{run_id}.pid").read_text()
                )
            )
        )
    assert not pid_alive(pid)
    run = session.get_one(ProcessingRun, run_id)
    assert (run.status, run.attempts) == (RunStatus.QUEUED, 0)
    assert list((migrated.data_dir / "tmp").iterdir()) == []


def test_cancel_then_shutdown_before_cancel_check_ends_cancelled(
    migrated: Settings, record: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancel requested, then shutdown before the worker's 0.5 s cancel poll sees it. The
    runner checks ``stopping`` first, so the outcome is ``shutdown``. That used to requeue the
    run with ``cancel_requested`` still set: claim skips such runs and recovery ignores queued
    ones, so it stayed queued for ever."""
    monkeypatch.setattr(Worker, "_cancel_checker", lambda self, run_id: lambda: False)
    app = create_app(
        worker_settings(migrated, job_timeout_base_seconds=60), pipeline=f"{FAKES}:pid_then_hang"
    )
    with TestClient(app) as client:
        run_id = upload(client)
        pid = int(
            wait_for(
                lambda: (
                    (record / f"{run_id}.pid").exists() and (record / f"{run_id}.pid").read_text()
                )
            )
        )
        assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    assert not pid_alive(pid)
    run = session.get_one(ProcessingRun, run_id)
    assert (run.status, run.error_code, run.attempts) == (RunStatus.CANCELLED, "cancelled", 1)
    # After a restart nothing is left to claim or recover.
    assert queue.recover(session) == {"requeued": 0, "failed": 0, "cancelled": 0}
    assert queue.claim(session) is None


def test_cancel_requested_twice_on_running_job(
    run_app: Callable[..., TestClient], record: Path
) -> None:
    client = run_app("pid_then_hang", job_timeout_base_seconds=60)
    run_id = upload(client)
    wait_for(lambda: (record / f"{run_id}.pid").exists())
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    assert client.post(f"/api/runs/{run_id}/cancel").status_code in (202, 409)
    run = wait_terminal(client, run_id)
    assert (run["status"], run["error_code"]) == ("cancelled", "cancelled")
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 409


def test_cancel_requested_before_restart_ends_cancelled(
    migrated: Settings, session: Session
) -> None:
    """A run left in progress with a cancel request is cancelled at restart, not rerun."""
    run = queued_run(session, migrated, b"cancel then restart")
    run.status, run.attempts, run.cancel_requested = RunStatus.PARSING, 1, True
    session.commit()
    app = create_app(worker_settings(migrated), pipeline=f"{FAKES}:ok")
    with TestClient(app) as client:
        body = wait_terminal(client, run.id)
    assert (body["status"], body["error_code"], body["attempts"]) == ("cancelled", "cancelled", 1)


def test_db_failure_while_recording_result_fails_run_safely(
    migrated: Settings, session: Session
) -> None:
    run = queued_run(session, migrated, b"db failure")
    engine = make_engine(migrated.data_dir)

    def broken_persist(*_: Any) -> RunStatus:
        raise RuntimeError("simulated DB failure")

    worker = Worker(
        sessionmaker(engine, expire_on_commit=False),
        worker_settings(migrated),
        pipeline=f"{FAKES}:ok",
        persist=broken_persist,
        poll_seconds=0.05,
    )
    worker.start()
    try:

        def failed() -> bool:
            session.expire_all()
            return session.get_one(ProcessingRun, run.id).status is RunStatus.FAILED

        wait_for(failed)
        assert session.get_one(ProcessingRun, run.id).error_code == "internal_error"
        # The thread survived: a second run is still processed.
        second = queued_run(session, migrated, b"after failure")
        worker.wake()

        def second_done() -> bool:
            session.expire_all()
            return session.get_one(ProcessingRun, second.id).status is RunStatus.FAILED

        wait_for(second_done)
    finally:
        worker.stop()
        engine.dispose()


def test_orphaned_child_exits_when_its_parent_dies(tmp_path: Path, record: Path) -> None:
    """A hard-killed API process must not leave a parser running."""
    script = textwrap.dedent(
        f"""
        import os, sys, threading, time
        from pathlib import Path
        from app.config import Limits
        from app.orchestration.runner import run_child
        from app.pipeline import JobSpec
        scratch = Path({str(tmp_path / "job")!r}); scratch.mkdir()
        spec = JobSpec("orphan", Path("x"), "txt", "text/plain", scratch,
                       Limits(worker_concurrency=1, ocr_threads_per_job=1), ("eng",))
        threading.Thread(target=run_child, args=(spec, "{FAKES}:pid_then_hang"), kwargs=dict(
            timeout_for=lambda n: 600, should_cancel=lambda: False, stopping=lambda: False,
            on_progress=lambda p: None), daemon=True).start()
        pid_file = Path({str(record)!r}) / "orphan.pid"
        while not pid_file.exists():
            time.sleep(0.05)
        os._exit(0)  # die without cleanup, like SIGKILL
        """
    )
    cwd = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-c", script], cwd=cwd, check=True, timeout=60)  # noqa: S603  # script is a test constant
    pid = int((record / "orphan.pid").read_text())
    wait_for(lambda: not pid_alive(pid), timeout=10)


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="RLIMIT_AS is not enforced on macOS (docs/LIMITS.md); covered by Linux CI",
)
def test_child_memory_limit_enforced_on_linux(run_app: Callable[..., TestClient]) -> None:
    client = run_app("memory_hog", child_memory_limit_bytes=1024 * 1024 * 1024)
    run = wait_terminal(client, upload(client))
    assert run["status"] == "failed"
    assert run["error_code"] in {"memory_limit_exceeded", "worker_crashed"}


def test_unknown_run_is_404(client: TestClient) -> None:
    assert client.get("/api/runs/nope").status_code == 404
    assert client.post("/api/runs/nope/cancel").status_code == 404
    assert client.post("/api/versions/nope/runs").status_code == 404
    assert client.get("/api/documents/nope/runs").status_code == 404


def test_reprocess_respects_queue_cap(migrated: Settings, session: Session) -> None:
    version_id = queued_run(session, migrated).document_version_id
    capped = migrated.model_copy(update={"limits": Limits(max_queued_jobs=1)})
    with TestClient(create_app(capped)) as client:
        r = client.post(f"/api/versions/{version_id}/runs")
    assert (r.status_code, r.json()["error"]["code"]) == (503, "queue_full")


def test_runs_not_claimed_when_worker_disabled(client: TestClient, session: Session) -> None:
    upload(client)
    time.sleep(0.3)
    assert session.scalars(select(ProcessingRun.status)).all() == [RunStatus.QUEUED]


@pytest.mark.parametrize(
    ("pipeline", "expected"),
    [
        (f"{FAKES}:ok", ("result", fake_pipelines._doc())),
        (f"{FAKES}:deterministic", ("error", {"code": "encrypted_pdf"})),
        (f"{FAKES}:out_of_memory", ("error", {"code": "memory_limit_exceeded"})),
        (f"{FAKES}:raises", ("error", {"code": "parser_error", "exception": "ValueError"})),
        ("app.pipeline:process", ("error", {"code": "parser_unavailable"})),  # ".bin"
    ],
)
def test_child_reports_each_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pipeline: str, expected: tuple[str, Any]
) -> None:
    """The child's error mapping, run in-process so coverage sees it."""
    from multiprocessing import Pipe

    from app.orchestration import child
    from app.pipeline import JobSpec

    monkeypatch.setattr(child, "_limit_memory", lambda _: None)  # never limit pytest itself
    spec = JobSpec(
        "r",
        tmp_path,
        "bin",
        "application/octet-stream",
        tmp_path,
        Limits(worker_concurrency=1, ocr_threads_per_job=1),
        ("eng",),
    )
    receiver, sender = Pipe(duplex=False)
    child.child_main(sender, pipeline, spec, os.getppid())
    assert receiver.recv() == expected
