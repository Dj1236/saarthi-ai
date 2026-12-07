"""OCR engine contract (SPEC FR-OCR-1). Engines run only inside the worker child."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 in image pixels, top-left origin


@dataclass(frozen=True)
class OcrWord:
    text: str
    bbox: Box
    confidence: float | None  # 0..1; None when the engine gives none (never invented)


@dataclass(frozen=True)
class OcrLine:
    text: str
    bbox: Box
    confidence: float | None
    words: list[OcrWord] = field(default_factory=list)


class OcrError(Exception):
    """``unavailable`` (no engine), ``timeout`` or ``failed``. Never carries document text."""

    def __init__(self, code: Literal["unavailable", "timeout", "failed"]) -> None:
        super().__init__(code)
        self.code = code


class OcrEngine(Protocol):
    def recognize(self, png: bytes, languages: list[str], dpi: int | None) -> list[OcrLine]:
        """Raise ``OcrError`` on any failure."""
        ...
