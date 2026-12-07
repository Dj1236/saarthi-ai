"""Fake pipelines for worker tests. They run inside the real spawned child process.

``SAARTHI_TEST_RECORD`` (inherited environment) names a directory where fakes leave
evidence (pids, timestamps) for the test to inspect after the child is gone.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from app.pipeline import JobSpec, PipelineError, Report


def _doc() -> dict[str, Any]:
    return {
        "source_format": "txt",
        "parser": "fake",
        "parser_version": "0",
        "pages": [{"page_number": 1, "text_source": "none"}],
    }


def _record(name: str, text: str) -> None:
    (Path(os.environ["SAARTHI_TEST_RECORD"]) / name).write_text(text)


def ok(spec: JobSpec, report: Report) -> dict[str, Any]:
    return _doc()


def hang(spec: JobSpec, report: Report) -> dict[str, Any]:
    time.sleep(3600)
    return {}


def pid_then_hang(spec: JobSpec, report: Report) -> dict[str, Any]:
    (spec.scratch_dir / "partial.bin").write_bytes(b"x" * 1024)
    _record(f"{spec.run_id}.pid", str(os.getpid()))
    time.sleep(3600)
    return {}


def crash(spec: JobSpec, report: Report) -> dict[str, Any]:
    os._exit(3)


def raises(spec: JobSpec, report: Report) -> dict[str, Any]:
    # The message imitates document text leaking through an exception.
    raise ValueError("SECRET-DOCUMENT-TEXT")


def deterministic(spec: JobSpec, report: Report) -> dict[str, Any]:
    raise PipelineError("encrypted_pdf")


def scratch_then_ok(spec: JobSpec, report: Report) -> dict[str, Any]:
    (spec.scratch_dir / "page-1.png").write_bytes(b"x")
    return _doc()


def scratch_then_raise(spec: JobSpec, report: Report) -> dict[str, Any]:
    (spec.scratch_dir / "page-1.png").write_bytes(b"x")
    raise RuntimeError("boom")


def scratch_then_hang(spec: JobSpec, report: Report) -> dict[str, Any]:
    (spec.scratch_dir / "page-1.png").write_bytes(b"x")
    time.sleep(3600)
    return {}


def slow_record(spec: JobSpec, report: Report) -> dict[str, Any]:
    start = time.time()
    time.sleep(0.8)
    _record(f"{spec.run_id}.span", f"{os.getpid()} {start} {time.time()}")
    return _doc()


def ocr_stage(spec: JobSpec, report: Report) -> dict[str, Any]:
    report(stage="ocr_processing", ocr_pages=1)
    time.sleep(0.3)
    return _doc()


def memory_hog(spec: JobSpec, report: Report) -> dict[str, Any]:
    blob = bytearray(3 * 1024 * 1024 * 1024)
    return {"n": len(blob)}


def out_of_memory(spec: JobSpec, report: Report) -> dict[str, Any]:
    raise MemoryError
