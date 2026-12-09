"""Processing pipeline contract. Everything here runs inside the isolated child process.

The worker passes a ``JobSpec`` to a pipeline function ``(spec, report) -> dict``. The
function raises ``PipelineError`` for deterministic, user-visible failures; any other
exception is reported as ``parser_error``. Neither ever carries document text.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Limits
from app.domain import LanguageShare, ParsedDocument, warning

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
    return analyse(document, report).model_dump(mode="json")


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def _shares(languages: tuple[tuple[str, float], ...]) -> list[LanguageShare]:
    return [LanguageShare(code=c, share=s) for c, s in languages]


def analyse(document: ParsedDocument, report: Report) -> ParsedDocument:
    """M3 stages, in place: normalise and tag headers/footers, then detect languages
    (M3-PLAN §4, §5). A failure inside a stage is a deterministic, never-retried error."""
    from app.language import detect  # child-only import (lazy model)
    from app.normalization.layout import find_headers_footers
    from app.normalization.text import normalize

    blocks = [b for p in document.pages for b in p.blocks]

    report(stage="normalizing")
    start = time.perf_counter()
    removed: Counter[str] = Counter()
    try:
        for block in blocks:
            result = normalize(block.original_text)
            block.normalized_text = result.text
            removed.update(result.removed)
        for (p, b), kind in find_headers_footers(document.pages).items():
            document.pages[p].blocks[b].block_type = kind
    except MemoryError:
        raise
    except Exception as exc:
        raise PipelineError("normalization_failed") from exc
    document.timings_ms["normalize_ms"] = _ms(start)
    document.warnings += [
        warning("normalization_removed_characters", character_class=k, count=n)
        for k, n in sorted(removed.items())
    ]

    report(stage="detecting_language")
    start = time.perf_counter()
    try:
        detect.load()
        document.timings_ms["language_model_load_ms"] = _ms(start)
        start = time.perf_counter()
        everything = []
        for page in document.pages:
            results = []
            for block in page.blocks:
                r = detect.detect_block(block.normalized_text or "", block.original_text)
                block.script = r.script
                block.language = r.language
                block.language_confidence = r.confidence
                block.languages = _shares(r.languages)
                block.language_uncertain = r.uncertain
                results.append(r)
            page.primary_language, langs = detect.distribution(results)
            page.languages = _shares(langs)
            everything += results
        document.primary_language, langs = detect.distribution(everything)
        document.languages = _shares(langs)
    except MemoryError:
        raise
    except Exception as exc:
        raise PipelineError("language_detection_failed") from exc
    document.timings_ms["detect_ms"] = _ms(start)
    skipped = sum(r.skipped for r in everything)
    if skipped:
        document.warnings.append(warning("language_skipped_control_chars", blocks=skipped))
    document.analysed = True
    return document
