"""DOCX parser (SPEC FR-PAR-3): paragraphs, headings and tables in body order.

DOCX has no reliable page model, so the whole document is one logical page with the
warning ``docx_no_page_model``. The container was already checked at upload (T4);
python-docx parses with ``resolve_entities=False`` (no XXE).
"""

from __future__ import annotations

import zipfile
from importlib.metadata import version as pkg_version

from app.domain import ParsedBlock, ParsedDocument, ParsedPage, warning
from app.enums import BlockSource, BlockType, TextSource
from app.pipeline import JobSpec, PipelineError, Report

MAX_META_CHARS = 200
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocxParser:
    name = "docx"
    version = "1"

    def supports(self, spec: JobSpec) -> bool:
        return spec.extension == "docx"

    def parse(self, spec: JobSpec, report: Report) -> ParsedDocument:
        import docx
        from docx.opc.exceptions import PackageNotFoundError
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        from lxml.etree import LxmlError  # type: ignore[import-untyped]

        try:
            document = docx.Document(str(spec.file_path))
        except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError, LxmlError):
            raise PipelineError("malformed_docx") from None

        blocks: list[ParsedBlock] = []
        skipped = 0
        tables = 0
        body = document.element.body
        for index, element in enumerate(body.iterchildren()):
            if element.tag == f"{W_NS}p":
                para = Paragraph(element, document)
                if not para.text.strip():
                    continue
                style = (para.style.name if para.style is not None else "") or ""
                heading = style.startswith("Heading") or style == "Title"
                blocks.append(
                    ParsedBlock(
                        block_type=BlockType.HEADING if heading else BlockType.PARAGRAPH,
                        original_text=para.text,
                        source_location={"body_index": index, "style": style[:64]},
                        extraction_method=BlockSource.DOCX_XML,
                    )
                )
            elif element.tag == f"{W_NS}tbl":
                table = Table(element, document)
                rows = [[cell.text for cell in row.cells] for row in table.rows]
                blocks.append(
                    ParsedBlock(
                        block_type=BlockType.TABLE,
                        original_text="\n".join("\t".join(r) for r in rows),
                        source_location={
                            "body_index": index,
                            "table": tables,
                            "rows": len(rows),
                            "cols": max((len(r) for r in rows), default=0),
                        },
                        extraction_method=BlockSource.DOCX_XML,
                        table_data=[list(r) for r in rows],
                    )
                )
                tables += 1
            elif element.tag != f"{W_NS}sectPr":
                skipped += 1  # e.g. content controls (w:sdt): reported, not silently lost

        page_warnings = [warning("docx_no_page_model")]
        if skipped:
            page_warnings.append(warning("docx_unsupported_elements", count=skipped))
        if not blocks:
            page_warnings.append(warning("no_text"))
        props = document.core_properties
        metadata = {
            k: v[:MAX_META_CHARS]
            for k, v in {"title": props.title, "author": props.author}.items()
            if v
        }
        return ParsedDocument(
            source_format="docx",
            parser=self.name,
            parser_version=f"{self.version}+python-docx-{pkg_version('python-docx')}",
            metadata=metadata,
            pages=[
                ParsedPage(
                    page_number=1,
                    text_source=TextSource.NATIVE if blocks else TextSource.NONE,
                    blocks=blocks,
                    warnings=page_warnings,
                )
            ],
        )
