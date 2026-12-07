"""Builds small synthetic test files in memory (no committed binaries)."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib
from typing import Any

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


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(
    pages: list[dict[str, Any]],
    *,
    encrypted: bool = False,
    size: tuple[int, int] = (612, 792),
) -> bytes:
    """Hand-built PDF (Helvetica text, grey image 'scans', table grids). SYNTHETIC.

    Page dict keys: ``paragraphs`` (list of list of lines), ``image`` (True for a blank
    grey raster, or encoded image bytes to embed as a 'scan' with no text layer),
    ``table`` (rows of cell strings).
    """
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []
    for spec in pages:
        ops: list[str] = []
        resources = f"/Font << /F1 {font} 0 R >>"
        y = size[1] - 72
        for para in spec.get("paragraphs", []):
            for line in para:
                ops.append(f"BT /F1 12 Tf 72 {y} Td ({_esc(line)}) Tj ET")
                y -= 14
            y -= 28  # paragraph gap
        if rows := spec.get("table"):
            top, cw, rh = y, 120, 20
            for r, row in enumerate(rows):
                for c, cell in enumerate(row):
                    x, yy = 72 + c * cw, top - (r + 1) * rh
                    ops.append(f"{x} {yy} {cw} {rh} re S")
                    ops.append(f"BT /F1 10 Tf {x + 4} {yy + 6} Td ({_esc(cell)}) Tj ET")
        if picture := spec.get("image"):
            w, h, raw = 200, 100, bytes([180]) * (200 * 100)
            if isinstance(picture, bytes):
                with Image.open(io.BytesIO(picture)) as src:
                    gray = src.convert("L")
                w, h, raw = gray.width, gray.height, gray.tobytes()
            pixels = zlib.compress(raw)
            img = add(
                f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace "
                "/DeviceGray /BitsPerComponent 8 /Filter /FlateDecode /Length ".encode()
                + str(len(pixels)).encode()
                + b" >>\nstream\n"
                + pixels
                + b"\nendstream"
            )
            resources += f" /XObject << /Im1 {img} 0 R >>"
            if isinstance(picture, bytes):  # keep the aspect ratio, top of the page
                dw = size[0] - 144
                dh = dw * h / w
                ops.append(f"q {dw} 0 0 {dh:.2f} 72 {size[1] - 72 - dh:.2f} cm /Im1 Do Q")
            else:
                ops.append(f"q {size[0] - 144} 0 0 {size[1] - 144} 72 72 cm /Im1 Do Q")
        content = "\n".join(ops).encode("latin-1")
        stream = add(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        page_ids.append(
            add(
                f"<< /Type /Page /Parent PAGES 0 R /MediaBox [0 0 {size[0]} {size[1]}] "
                f"/Resources << {resources} >> /Contents {stream} 0 R >>".encode()
            )
        )
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    pages_id = add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())
    objects = [o.replace(b"PAGES 0 R", f"{pages_id} 0 R".encode()) for o in objects]
    trailer_extra = ""
    if encrypted:
        # A Standard security handler whose user password is not empty: viewers must ask.
        enc = add(
            b"<< /Filter /Standard /V 1 /R 2 /O <"
            + b"11" * 32
            + b"> /U <"
            + b"22" * 32
            + b"> /P -4 >>"
        )
        trailer_extra = f" /Encrypt {enc} 0 R /ID [<{'ab' * 16}> <{'ab' * 16}>]"
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R{trailer_extra} >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)
