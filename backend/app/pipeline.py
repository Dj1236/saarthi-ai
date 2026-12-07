"""Processing pipeline contract. Everything here runs inside the isolated child process.

The worker passes a ``JobSpec`` to a pipeline function ``(spec, report) -> dict``. The
function raises ``PipelineError`` for deterministic, user-visible failures; any other
exception is reported as ``parser_error``. Neither ever carries document text.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Limits

Report = Callable[..., None]
"""``report(stage=..., ocr_pages=...)`` sends progress to the parent."""


@dataclass(frozen=True)
class JobSpec:
    run_id: str
    file_path: Path
    extension: str
    detected_mime: str
    scratch_dir: Path
    limits: Limits
    ocr_languages: tuple[str, ...]
    tesseract_cmd: str = "tesseract"
    tessdata_prefix: Path | None = None


class PipelineError(Exception):
    """A deterministic failure with a stable SPEC §7 code. Never retried."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def process(spec: JobSpec, report: Report) -> dict[str, Any]:
    """Default pipeline: pick the parser for the sniffed format and parse."""
    from app.parsers.registry import parser_for  # child-only import

    parser = parser_for(spec)
    if parser is None:
        raise PipelineError("parser_unavailable")
    document = parser.parse(spec, report)
    if document.char_count() > spec.limits.max_extracted_chars_per_document:
        raise PipelineError("text_limit_exceeded")
    return document.model_dump(mode="json")
