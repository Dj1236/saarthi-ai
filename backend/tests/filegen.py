"""Builds small synthetic test files in memory (no committed binaries)."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib

from PIL import Image

MINI_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)

DOCX_CT = (
    '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
    'package/2006/content-types"><Override PartName="/word/document.xml" ContentType="{ct}"/>'
    "</Types>"
)
DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
DOCM_MAIN = "application/vnd.ms-word.document.macroEnabled.main+xml"


def image(fmt: str = "PNG", size: tuple[int, int] = (32, 16), seed: int = 0) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (seed % 256, 120, 200)).save(buf, fmt)
    return buf.getvalue()


def png_header_only(width: int, height: int) -> bytes:
    """A PNG declaring huge dimensions but carrying no pixel data (image-bomb probe).

    IEND is required: without a chunk after IHDR, Pillow fails to identify the file at all.
    """
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
        + struct.pack(">I", 0)
        + b"IEND"
        + struct.pack(">I", zlib.crc32(b"IEND"))
    )


def docx(
    main_ct: str = DOCX_MAIN, extra: dict[str, bytes] | None = None, text: str = "hi"
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", DOCX_CT.format(ct=main_ct))
        zf.writestr("word/document.xml", f"<w:document><w:body>{text}</w:body></w:document>")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def zip_bomb() -> bytes:
    return docx(extra={"word/media/bomb.bin": b"\x00" * (8 * 1024 * 1024)})


def corrupt_docx() -> bytes:
    """A valid central directory whose document.xml deflate stream is garbage."""
    good = docx(text="x" * 200)
    # First occurrence is the local file header; compressed data follows the name.
    start = good.index(b"word/document.xml") + len(b"word/document.xml")
    return good[:start] + b"\xff\xff" + good[start + 2 :]


def plain_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.txt", "x")
    return buf.getvalue()


def polyglot_pdf_zip() -> bytes:
    return MINI_PDF + plain_zip()


RELS = (
    '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
    'package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
    'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
)
RAW_CT = (
    '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
    'package/2006/content-types"><Default Extension="rels" ContentType="application/'
    'vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
    'ContentType="application/xml"/><Override PartName="/word/document.xml" '
    f'ContentType="{DOCX_MAIN}"/></Types>'
)


def raw_docx(body_xml: str, prolog: str = "") -> bytes:
    """A minimal package python-docx can open, with a hand-written body (may be invalid)."""
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", RAW_CT)
        zf.writestr("_rels/.rels", RELS)
        zf.writestr(
            "word/document.xml",
            f'{prolog}<w:document xmlns:w="{ns}"><w:body>{body_xml}</w:body></w:document>',
        )
    return buf.getvalue()
