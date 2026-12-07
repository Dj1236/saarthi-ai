"""Page-level OCR for the parsers (SPEC FR-OCR-1..3). Runs only in the worker child.

One ``PageOcr`` per document: it checks the engine and languages once, enforces the
``max_ocr_pages_per_document`` budget and reports the OCR page count to the parent so
the job deadline grows with the work.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.domain import ParsedBlock, warning
from app.enums import BlockSource, BlockType, OcrStatus
from app.ocr.base import OcrEngine, OcrError
from app.ocr.tesseract import TesseractEngine, probe
from app.pipeline import JobSpec, Report


class PageOcr:
    def __init__(self, spec: JobSpec, report: Report, engine: OcrEngine | None = None) -> None:
        self.spec, self.report = spec, report
        self.engine = engine or TesseractEngine(
            spec.tesseract_cmd,
            timeout=spec.limits.ocr_page_timeout_seconds,
            threads=spec.limits.ocr_threads_per_job,
            tessdata_prefix=spec.tessdata_prefix,
        )
        self.pages_done = 0
        self.warnings: list[dict[str, Any]] = []  # document-level
        self._languages: list[str] | None = None

    def languages(self) -> list[str]:
        """Installed subset of the configured languages; empty when OCR is unavailable."""
        if self._languages is None:
            found = probe(
                self.spec.tesseract_cmd, list(self.spec.ocr_languages), self.spec.tessdata_prefix
            )
            self._languages = found.languages if found.status != "unavailable" else []
            if found.missing_languages and self._languages:
                self.warnings.append(
                    warning("ocr_languages_missing", languages=found.missing_languages)
                )
        return self._languages

    def page(
        self, number: int, render: Callable[[], tuple[bytes, float, int | None]]
    ) -> tuple[list[ParsedBlock], OcrStatus, list[dict[str, Any]]]:
        """OCR one page. ``render`` returns (PNG bytes, pixel-to-page-unit scale, DPI);
        it is called only when the page will really be OCRed."""
        if self.pages_done >= self.spec.limits.max_ocr_pages_per_document:
            return [], OcrStatus.SKIPPED_LIMIT, [warning("ocr_page_limit")]
        languages = self.languages()
        if not languages:
            return [], OcrStatus.UNAVAILABLE, []
        self.pages_done += 1
        self.report(stage="ocr_processing", ocr_pages=self.pages_done)
        try:
            png, scale, dpi = render()
        except Exception as exc:  # noqa: BLE001  # one bad page must not lose the others
            failed = warning("ocr_render_failed", exception=type(exc).__name__)
            return [], OcrStatus.FAILED, [failed]
        try:
            lines = self.engine.recognize(png, languages, dpi)
        except OcrError as exc:
            if exc.code == "unavailable":
                return [], OcrStatus.UNAVAILABLE, []
            return [], OcrStatus.FAILED, [warning("ocr_failed", reason=exc.code)]

        def box(b: tuple[float, float, float, float]) -> list[float]:
            return [round(v * scale, 2) for v in b]

        blocks = [
            ParsedBlock(
                block_type=BlockType.LINE,
                original_text=line.text,
                bbox=box(line.bbox),
                source_location={
                    "page": number,
                    "ocr_line": i,
                    "words": [
                        {"bbox": box(w.bbox), "confidence": w.confidence} for w in line.words
                    ],
                },
                extraction_method=BlockSource.OCR_TESSERACT,
                confidence=line.confidence,
            )
            for i, line in enumerate(lines)
        ]
        return blocks, OcrStatus.DONE, []
