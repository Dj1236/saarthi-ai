"""Parser lookup by the format sniffed at upload."""

from __future__ import annotations

from app.parsers.base import DocumentParser
from app.parsers.docx import DocxParser
from app.parsers.image import ImageParser
from app.parsers.pdf import PdfParser
from app.parsers.txt import TxtParser
from app.pipeline import JobSpec

PARSERS: tuple[DocumentParser, ...] = (TxtParser(), DocxParser(), PdfParser(), ImageParser())


def parser_for(spec: JobSpec) -> DocumentParser | None:
    return next((p for p in PARSERS if p.supports(spec)), None)
