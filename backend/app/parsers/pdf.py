"""PDF parser (SPEC FR-PAR-2, D5). Runs only in the worker child.

pypdfium2 opens the file first (encryption, page count, previews); pdfplumber then reads
words, lines and tables page by page. Native text is always kept, even on pages that
are routed to OCR.
"""

from __future__ import annotations

import io
import math
from importlib.metadata import version as pkg_version
from typing import Any

from app.config import Limits
from app.domain import ParsedBlock, ParsedDocument, ParsedPage, warning
from app.enums import BlockSource, BlockType, OcrStatus, TextSource
from app.parsers.ocr import PageOcr
from app.parsers.quality import needs_ocr, text_quality
from app.pipeline import JobSpec, PipelineError, Report

PREVIEW_DPI = 100
MAX_META_CHARS = 200
PARAGRAPH_GAP = 1.5  # a vertical gap above 1.5 line heights starts a new block


def preview_name(page_number: int) -> str:
    return f"page-{page_number}.png"


def _open(spec: JobSpec) -> Any:
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    try:
        doc = pdfium.PdfDocument(str(spec.file_path))
    except pdfium.PdfiumError as exc:
        # FPDF_ERR_PASSWORD (4) and FPDF_ERR_SECURITY (5)
        if getattr(exc, "err_code", None) in (4, 5) or "password" in str(exc).lower():
            raise PipelineError("encrypted_pdf") from None
        raise PipelineError("malformed_pdf") from None
    if len(doc) == 0:
        doc.close()
        raise PipelineError("malformed_pdf")
    if len(doc) > spec.limits.max_pdf_pages:
        doc.close()
        raise PipelineError("too_many_pages")  # checked before any page is parsed
    return doc


def _scale_for(pdfium_page: Any, dpi: int, limits: Limits) -> float:
    """Render scale for ``dpi``, reduced so the bitmap stays within the pixel limits."""
    width, height = (float(v) for v in pdfium_page.get_size())
    scale = dpi / 72
    px_w, px_h = width * scale, height * scale
    return scale * min(
        1.0,
        limits.max_image_side_px / max(px_w, px_h, 1),
        math.sqrt(limits.max_image_pixels / max(px_w * px_h, 1)),
    )


def _render_for_ocr(pdfium_page: Any, limits: Limits) -> tuple[bytes, float, int]:
    scale = _scale_for(pdfium_page, limits.ocr_render_dpi, limits)
    image = pdfium_page.render(scale=scale, grayscale=True).to_pil()
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue(), 1 / scale, round(scale * 72)  # pixels -> pt


def _render_preview(pdfium_page: Any, spec: JobSpec, number: int) -> tuple[str | None, bool]:
    scale = _scale_for(pdfium_page, PREVIEW_DPI, spec.limits)
    shrink = scale / (PREVIEW_DPI / 72)
    image = pdfium_page.render(scale=scale).to_pil()
    out = spec.scratch_dir / "derived"
    out.mkdir(exist_ok=True)
    image.save(out / preview_name(number), "PNG")
    return preview_name(number), shrink < 1.0


def _line_blocks(lines: list[dict[str, Any]], number: int) -> list[ParsedBlock]:
    blocks: list[ParsedBlock] = []
    group: list[dict[str, Any]] = []

    def flush() -> None:
        if not group:
            return
        blocks.append(
            ParsedBlock(
                block_type=BlockType.PARAGRAPH,
                original_text="\n".join(line["text"] for line in group),
                bbox=[
                    min(line["x0"] for line in group),
                    min(line["top"] for line in group),
                    max(line["x1"] for line in group),
                    max(line["bottom"] for line in group),
                ],
                source_location={"page": number, "line_count": len(group)},
                extraction_method=BlockSource.NATIVE_PDF,
            )
        )
        group.clear()

    for line in lines:
        if group:
            prev = group[-1]
            height = max(prev["bottom"] - prev["top"], 1.0)
            if line["top"] - prev["bottom"] > PARAGRAPH_GAP * height:
                flush()
        group.append(line)
    flush()
    return blocks


def _parse_page(plumber_page: Any, number: int) -> tuple[list[ParsedBlock], str, bool]:
    tables = plumber_page.find_tables()
    boxes = [t.bbox for t in tables]

    def outside_tables(obj: dict[str, Any]) -> bool:
        cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in boxes)

    lines = plumber_page.filter(outside_tables).extract_text_lines(return_chars=False)
    lines = [ln for ln in lines if ln["text"].strip()]
    blocks = _line_blocks(lines, number)
    for i, table in enumerate(tables):
        rows = [[cell if cell is not None else None for cell in row] for row in table.extract()]
        blocks.append(
            ParsedBlock(
                block_type=BlockType.TABLE,
                original_text="\n".join("\t".join(c or "" for c in r) for r in rows),
                bbox=list(table.bbox),
                source_location={"page": number, "table": i, "rows": len(rows)},
                extraction_method=BlockSource.NATIVE_PDF,
                table_data=rows,
            )
        )
    blocks.sort(key=lambda b: (b.bbox or [0, 0])[1])
    text = "\n".join(b.original_text for b in blocks)
    return blocks, text, bool(plumber_page.images)


class PdfParser:
    name = "pdf"
    version = "1"

    def supports(self, spec: JobSpec) -> bool:
        return spec.extension == "pdf"

    def parse(self, spec: JobSpec, report: Report) -> ParsedDocument:
        import pdfplumber
        from pdfminer.pdfdocument import PDFPasswordIncorrect

        pdfium_doc = _open(spec)
        ocr = PageOcr(spec, report)
        pages: list[ParsedPage] = []
        doc_warnings: list[dict[str, Any]] = []
        try:
            try:
                plumber = pdfplumber.open(str(spec.file_path))
            except PDFPasswordIncorrect:
                raise PipelineError("encrypted_pdf") from None
            except Exception:  # noqa: BLE001  # pdfminer raises many types on bad input
                raise PipelineError("malformed_pdf") from None
            with plumber:
                if getattr(plumber.doc, "encryption", None):
                    doc_warnings.append(warning("pdf_encrypted_empty_user_password"))
                metadata = {
                    k.lower(): str(v)[:MAX_META_CHARS]
                    for k, v in (plumber.metadata or {}).items()
                    if k in ("Title", "Author", "Producer") and isinstance(v, str | bytes)
                }
                for index, plumber_page in enumerate(plumber.pages):
                    pages.append(self._page(spec, ocr, plumber_page, pdfium_doc[index], index + 1))
                    plumber_page.close()  # bound memory: pdfplumber caches per page
        finally:
            pdfium_doc.close()
        return ParsedDocument(
            source_format="pdf",
            parser=self.name,
            parser_version=(
                f"{self.version}+pdfplumber-{pkg_version('pdfplumber')}"
                f"+pypdfium2-{pkg_version('pypdfium2')}"
            ),
            metadata=metadata,
            pages=pages,
            warnings=doc_warnings + ocr.warnings,
        )

    def _page(
        self, spec: JobSpec, ocr: PageOcr, plumber_page: Any, pdfium_page: Any, number: int
    ) -> ParsedPage:
        page_warnings: list[dict[str, Any]] = []
        try:
            blocks, text, has_images = _parse_page(plumber_page, number)
        except Exception as exc:  # noqa: BLE001  # one bad page must not lose the others
            page_warnings.append(warning("page_parse_failed", exception=type(exc).__name__))
            blocks, text, has_images = [], "", True
        image_ref = None
        wants_ocr = needs_ocr(text, has_images) or any(
            w["code"] == "page_parse_failed" for w in page_warnings
        )
        ocr_blocks: list[ParsedBlock] = []
        ocr_status = OcrStatus.NOT_NEEDED
        try:
            if wants_ocr:
                ocr_blocks, ocr_status, ocr_warnings = ocr.page(
                    number, lambda: _render_for_ocr(pdfium_page, spec.limits)
                )
                page_warnings.extend(ocr_warnings)
            try:
                image_ref, downscaled = _render_preview(pdfium_page, spec, number)
                if downscaled:
                    page_warnings.append(warning("preview_downscaled"))
            except Exception as exc:  # noqa: BLE001
                page_warnings.append(warning("preview_failed", exception=type(exc).__name__))
        finally:
            pdfium_page.close()
        if not blocks and not ocr_blocks and not has_images:
            page_warnings.append(warning("no_text"))
        # Native text is kept next to OCR text; extraction_method tells them apart.
        source = {
            (True, True): TextSource.MIXED,
            (True, False): TextSource.NATIVE,
            (False, True): TextSource.OCR,
            (False, False): TextSource.NONE,
        }[(bool(blocks), bool(ocr_blocks))]
        return ParsedPage(
            page_number=number,
            width=float(plumber_page.width),
            height=float(plumber_page.height),
            unit="pt",
            text_source=source,
            ocr_status=ocr_status,
            needs_ocr=wants_ocr,
            native_text_quality=text_quality(text),
            blocks=blocks + ocr_blocks,
            warnings=page_warnings,
            image_ref=image_ref,
        )
