"""Fake pipelines for worker tests. They run inside the real spawned child process.

``SAARTHI_TEST_RECORD`` (inherited environment) names a directory where fakes leave
evidence (pids, timestamps) for the test to inspect after the child is gone.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from app.domain import ParsedDocument
from app.pipeline import JobSpec, PipelineError, Report, analyse


def _doc() -> dict[str, Any]:
    """An empty, analysed result: the parent only accepts normalised, detected output."""
    raw = {
        "source_format": "txt",
        "parser": "fake",
        "parser_version": "0",
        "pages": [{"page_number": 1, "text_source": "none"}],
    }
    doc = analyse(ParsedDocument.model_validate(raw), lambda **_: None)
    doc.timings_ms = {}  # wall-clock values: dropped so equal calls give equal results
    return doc.model_dump(mode="json")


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


def m3_stages(spec: JobSpec, report: Report) -> dict[str, Any]:
    report(stage="normalizing")
    time.sleep(0.5)
    report(stage="detecting_language")
    time.sleep(0.5)
    return _doc()


def normalizing_then_hang(spec: JobSpec, report: Report) -> dict[str, Any]:
    report(stage="normalizing")
    time.sleep(3600)
    return {}


def detecting_then_hang(spec: JobSpec, report: Report) -> dict[str, Any]:
    report(stage="normalizing")
    report(stage="detecting_language")
    time.sleep(3600)
    return {}


def unanalysed(spec: JobSpec, report: Report) -> dict[str, Any]:
    return {
        "source_format": "txt",
        "parser": "fake",
        "parser_version": "0",
        "pages": [{"page_number": 1, "text_source": "none"}],
    }


def _leaky(target: str, attribute: str) -> dict[str, Any]:
    """Make one M3 stage raise with document text in the message, then run the stages."""
    import importlib

    def boom(*_: Any, **__: Any) -> Any:
        raise ValueError("SECRET-DOCUMENT-TEXT")

    setattr(importlib.import_module(target), attribute, boom)
    raw = {
        "source_format": "txt",
        "parser": "fake",
        "parser_version": "0",
        "pages": [
            {
                "page_number": 1,
                "text_source": "native",
                "blocks": [
                    {
                        "block_type": "paragraph",
                        "original_text": "SECRET-DOCUMENT-TEXT",
                        "extraction_method": "plain_text",
                    }
                ],
            }
        ],
    }
    return analyse(ParsedDocument.model_validate(raw), lambda **_: None).model_dump(mode="json")


def normalization_leaks(spec: JobSpec, report: Report) -> dict[str, Any]:
    return _leaky("app.normalization.text", "normalize")


def detection_leaks(spec: JobSpec, report: Report) -> dict[str, Any]:
    return _leaky("app.language.detect", "detect_block")


def memory_hog(spec: JobSpec, report: Report) -> dict[str, Any]:
    blob = bytearray(3 * 1024 * 1024 * 1024)
    return {"n": len(blob)}


def out_of_memory(spec: JobSpec, report: Report) -> dict[str, Any]:
    raise MemoryError


# --- extraction children (M4 PR 4.3) ---------------------------------------------------------


def extract_hang(spec: Any, report: Report) -> dict[str, Any]:
    time.sleep(60)
    return {}


def extract_forged(spec: Any, report: Report) -> dict[str, Any]:
    """A provider that claims evidence it does not have: the parent must not trust it."""
    block = spec.blocks[0]
    return {
        "fields": [
            {
                "path": "invoice_number",
                "status": "extracted",
                "method": "rule:label",
                "value": "FORGED-1",
                "raw_text": "FORGED-1",
                "confidence": None,
                "evidence_block_id": block.id,
                "evidence_page": block.page_number,
                "evidence_text": "FORGED-1",
                "evidence_start": 0,
                "evidence_end": 8,
                "validation_errors": [],
                "candidates": [],
            }
        ],
        "validated_output": {"invoice_number": "FORGED-1"},
        "validation_status": "valid",
    }
