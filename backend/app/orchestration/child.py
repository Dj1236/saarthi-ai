"""Entry point of the spawned child process (SPEC FR-JOB-2, NFR-6).

Runs one pipeline call and reports through a one-way pipe. The child never touches the
database. It exits by itself if its parent dies, so no job outlives the API process.
"""

from __future__ import annotations

import importlib
import os
import signal
import sys
import threading
import time
from multiprocessing.connection import Connection
from typing import Any

from app.pipeline import ChildSpec, PipelineError

PARENT_CHECK_SECONDS = 1.0


def _watch_parent(parent_pid: int) -> None:
    while True:
        time.sleep(PARENT_CHECK_SECONDS)
        if os.getppid() != parent_pid:
            # Orphaned: the worker that would collect our result is gone. Take any OCR
            # subprocess (same process group) down too.
            os.killpg(os.getpgrp(), signal.SIGKILL)


def _limit_memory(limit_bytes: int) -> None:
    # RLIMIT_AS is enforced on Linux only; macOS accepts or rejects it but does not apply
    # it to allocations (docs/LIMITS.md).
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))


def _resolve(path: str) -> Any:
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


def child_main(conn: Connection, pipeline: str, spec: ChildSpec, parent_pid: int) -> None:
    # Own process group: the parent kills the whole group, so a Tesseract subprocess
    # never outlives a timed-out, cancelled or crashed job.
    os.setpgid(0, 0)
    threading.Thread(target=_watch_parent, args=(parent_pid,), daemon=True).start()
    os.environ["OMP_THREAD_LIMIT"] = str(spec.limits.ocr_threads_per_job)
    try:
        _limit_memory(spec.limits.child_memory_limit_bytes)
        result = _resolve(pipeline)(spec, lambda **p: conn.send(("progress", p)))
        conn.send(("result", result))
    except PipelineError as exc:
        conn.send(("error", {"code": exc.code}))
    except MemoryError:
        conn.send(("error", {"code": "memory_limit_exceeded"}))
    # Isolation boundary: any parser failure becomes a report. Type only, never the text.
    except Exception as exc:  # noqa: BLE001
        conn.send(("error", {"code": "parser_error", "exception": type(exc).__name__}))
    finally:
        conn.close()
