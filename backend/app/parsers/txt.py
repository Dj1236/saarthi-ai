"""Plain-text parser (SPEC FR-PAR-4).

Rules, recorded on every block's page: a BOM is removed and CRLF/CR become LF. Nothing
else changes: no trimming inside lines, no Unicode normalisation, ZWJ/ZWNJ kept.
"""

from __future__ import annotations

from app.domain import ParsedBlock, ParsedDocument, ParsedPage, warning
from app.enums import BlockSource, BlockType, TextSource
from app.pipeline import JobSpec, PipelineError, Report

UTF8_BOM = b"\xef\xbb\xbf"
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
RULES = ["strip_bom", "normalize_newlines"]


def decode(data: bytes) -> str:
    try:
        if data.startswith(UTF16_BOMS):
            return data.decode("utf-16")  # the codec consumes the BOM
        return data.removeprefix(UTF8_BOM).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise PipelineError("invalid_encoding") from None


class TxtParser:
    name = "txt"
    version = "1"

    def supports(self, spec: JobSpec) -> bool:
        return spec.extension == "txt"

    def parse(self, spec: JobSpec, report: Report) -> ParsedDocument:
        text = decode(spec.file_path.read_bytes())
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        blocks: list[ParsedBlock] = []
        start: int | None = None
        for number, line in enumerate([*lines, ""], start=1):
            if line.strip():
                start = number if start is None else start
                continue
            if start is not None:
                blocks.append(
                    ParsedBlock(
                        block_type=BlockType.PARAGRAPH,
                        original_text="\n".join(lines[start - 1 : number - 1]),
                        source_location={"line_start": start, "line_end": number - 1},
                        extraction_method=BlockSource.PLAIN_TEXT,
                    )
                )
                start = None
        page_warnings = [warning("no_page_model", detail="plain text has no pages")]
        if not blocks:
            page_warnings.append(warning("no_text"))
        page = ParsedPage(
            page_number=1,
            text_source=TextSource.NATIVE if blocks else TextSource.NONE,
            blocks=blocks,
            warnings=page_warnings,
        )
        return ParsedDocument(
            source_format="txt",
            parser=self.name,
            parser_version=self.version,
            pages=[page],
            warnings=[warning("parser_rules", rules=RULES)],
        )
