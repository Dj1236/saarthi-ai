"""Run one job in a spawn child with a wall-clock deadline (SPEC FR-JOB-2..4, NFR-6)."""

from __future__ import annotations

import contextlib
import multiprocessing as mp
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from app.orchestration.child import child_main
from app.pipeline import ChildSpec

POLL_SECONDS = 0.1
TERM_GRACE_SECONDS = 2.0

Kind = Literal["result", "error", "timeout", "crashed", "cancelled", "shutdown"]


@dataclass
class Outcome:
    kind: Kind
    data: dict[str, Any] = field(default_factory=dict)
    pid: int | None = None
    exitcode: int | None = None


def _signal_group(proc: mp.process.BaseProcess, sig: signal.Signals) -> None:
    # The child leads its own process group (child_main), which holds its OCR subprocesses.
    if not proc.pid:
        return  # never killpg(0): that is our own group
    # ProcessLookupError: already gone, or the child had not yet created its group.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


def _kill(proc: mp.process.BaseProcess) -> None:
    if proc.is_alive():
        _signal_group(proc, signal.SIGTERM)
        proc.terminate()
        proc.join(TERM_GRACE_SECONDS)
    if proc.is_alive():
        proc.kill()
    proc.join()
    _signal_group(proc, signal.SIGKILL)  # grandchildren that ignored SIGTERM


def run_child(
    spec: ChildSpec,
    pipeline: str,
    *,
    timeout_for: Callable[[int], float],
    should_cancel: Callable[[], bool],
    stopping: Callable[[], bool],
    on_progress: Callable[[dict[str, Any]], None],
) -> Outcome:
    """Spawn, wait and always reap the child. Never raises for child behaviour."""
    ctx = mp.get_context("spawn")  # fresh interpreter: no inherited DB handles or threads
    receiver, sender = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=child_main, args=(sender, pipeline, spec, os.getpid()), daemon=True)
    proc.start()
    sender.close()  # parent keeps only the read end, so EOF means the child is gone
    started = time.monotonic()
    deadline = started + timeout_for(0)
    try:
        while True:
            if receiver.poll(POLL_SECONDS):
                try:
                    kind, data = receiver.recv()
                except (EOFError, OSError):
                    proc.join(TERM_GRACE_SECONDS)
                    return Outcome("crashed", pid=proc.pid, exitcode=proc.exitcode)
                if kind == "progress":
                    if isinstance(data.get("ocr_pages"), int):
                        deadline = started + timeout_for(data["ocr_pages"])
                    on_progress(data)
                    continue
                return Outcome(kind, data, pid=proc.pid)
            if not proc.is_alive() and not receiver.poll():
                return Outcome("crashed", pid=proc.pid, exitcode=proc.exitcode)
            if time.monotonic() > deadline:
                return Outcome("timeout", pid=proc.pid)
            if stopping():
                return Outcome("shutdown", pid=proc.pid)
            if should_cancel():
                return Outcome("cancelled", pid=proc.pid)
    finally:
        _kill(proc)
        receiver.close()
        proc.close()
