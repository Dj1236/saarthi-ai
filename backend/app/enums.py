"""Domain status vocabularies shared by the database, services and API (docs/SPEC.md)."""

from __future__ import annotations

from enum import StrEnum


class RunStatus(StrEnum):
    QUEUED = "queued"
    VALIDATING = "validating"
    PARSING = "parsing"
    OCR_PROCESSING = "ocr_processing"
    NORMALIZING = "normalizing"
    DETECTING_LANGUAGE = "detecting_language"
    EXTRACTING_ENTITIES = "extracting_entities"
    COMPLETED = "completed"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ExtractionRunStatus(StrEnum):
    QUEUED = "queued"
    EXTRACTING = "extracting"
    VALIDATING_OUTPUT = "validating_output"
    COMPLETED = "completed"
    FAILED = "failed"


class ValidationStatus(StrEnum):
    VALID = "valid"
    PARTIAL = "partial"
    FAILED = "failed"


class TextSource(StrEnum):
    NATIVE = "native"
    OCR = "ocr"
    MIXED = "mixed"
    NONE = "none"


class OcrStatus(StrEnum):
    NOT_NEEDED = "not_needed"
    DONE = "done"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    SKIPPED_LIMIT = "skipped_limit"


class BlockType(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LINE = "line"
    TABLE = "table"
    HEADER = "header"
    FOOTER = "footer"


class BlockSource(StrEnum):
    """How a block's text was obtained."""

    NATIVE_PDF = "native_pdf"
    OCR_TESSERACT = "ocr_tesseract"
    DOCX_XML = "docx_xml"
    PLAIN_TEXT = "plain_text"


class FieldStatus(StrEnum):
    EXTRACTED = "extracted"
    PARTIALLY_EXTRACTED = "partially_extracted"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    NEEDS_REVIEW = "needs_review"
    INVALID = "invalid"


class ReviewStatus(StrEnum):
    UNREVIEWED = "unreviewed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
