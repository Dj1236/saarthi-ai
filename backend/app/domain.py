"""Canonical, format-independent parse result (SPEC §5.2).

Built in the child process, sent to the parent as JSON-able data and validated again
there before anything is persisted. Unknown facts stay ``None``; nothing is invented.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.enums import BlockSource, BlockType, OcrStatus, TextSource


class LanguageShare(BaseModel):
    """One entry of ``languages`` (M3-PLAN §5.2): a supported code and its letter share."""

    code: Literal["en", "hi", "gu", "mr", "ne"]
    share: float = Field(ge=0, le=1)


Languages = list[LanguageShare]


class ParsedBlock(BaseModel):
    block_type: BlockType
    original_text: str
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    source_location: dict[str, Any] = Field(default_factory=dict)
    extraction_method: BlockSource
    confidence: float | None = Field(default=None, ge=0, le=1)
    table_data: list[list[str | None]] | None = None
    # Filled by the M3 analysis stage (app.pipeline.analyse); None until then.
    normalized_text: str | None = None
    script: str | None = Field(default=None, max_length=16)
    language: str | None = Field(default=None, max_length=8)
    language_confidence: float | None = Field(default=None, ge=0, le=1)
    languages: Languages | None = Field(default=None, max_length=5)
    language_uncertain: bool | None = None


class ParsedPage(BaseModel):
    page_number: int = Field(ge=1)
    width: float | None = None
    height: float | None = None
    unit: str | None = None
    text_source: TextSource
    ocr_status: OcrStatus = OcrStatus.NOT_NEEDED
    needs_ocr: bool = False
    native_text_quality: float | None = Field(default=None, ge=0, le=1)
    blocks: list[ParsedBlock] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    image_ref: str | None = None  # derived preview file, relative to the run's derived dir
    primary_language: str | None = Field(default=None, max_length=8)
    languages: Languages | None = Field(default=None, max_length=5)


class ParsedDocument(BaseModel):
    source_format: str
    parser: str
    parser_version: str
    metadata: dict[str, str] = Field(default_factory=dict)
    pages: list[ParsedPage]
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    analysed: bool = False  # True once normalisation and detection have run
    primary_language: str | None = Field(default=None, max_length=8)
    languages: Languages | None = Field(default=None, max_length=5)
    timings_ms: dict[str, float] = Field(default_factory=dict)

    def char_count(self) -> int:
        return sum(len(b.original_text) for p in self.pages for b in p.blocks)


def warning(code: str, **details: Any) -> dict[str, Any]:
    """Warnings carry codes and counts only, never document text."""
    return {"code": code, **details}
