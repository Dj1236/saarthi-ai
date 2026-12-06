"""Content-based file type detection (SPEC FR-ING-2, SECURITY T2/T4/T5/T7).

The decision is made from the bytes. The filename extension must agree with it, and
the client-declared MIME type is never consulted.
"""

from __future__ import annotations

import warnings
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.config import Limits
from app.errors import AppError

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
ZIP_MAGIC = b"PK\x03\x04"

DOCX_MAIN = b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
DOCM_MAIN = b"application/vnd.ms-word.document.macroEnabled.main+xml"
MAX_CONTENT_TYPES_BYTES = 1024 * 1024

UTF8_BOM = b"\xef\xbb\xbf"
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


@dataclass(frozen=True)
class FileKind:
    kind: str  # pdf | docx | txt | png | jpeg
    mime: str
    extensions: frozenset[str]


PDF = FileKind("pdf", "application/pdf", frozenset({"pdf"}))
DOCX = FileKind(
    "docx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    frozenset({"docx"}),
)
TXT = FileKind("txt", "text/plain; charset=utf-8", frozenset({"txt"}))
PNG = FileKind("png", "image/png", frozenset({"png"}))
JPEG = FileKind("jpeg", "image/jpeg", frozenset({"jpg", "jpeg"}))
SUPPORTED_EXTENSIONS = frozenset().union(*(k.extensions for k in (PDF, DOCX, TXT, PNG, JPEG)))


def _unsupported(reason: str) -> AppError:
    return AppError("unsupported_file_type", "File type is not supported.", 415, {"reason": reason})


def _check_docx(path: Path, limits: Limits) -> None:
    """Validate the ZIP container before any XML is parsed (zip bombs, macros)."""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > limits.docx_max_zip_entries:
                raise AppError(
                    "archive_limits_exceeded",
                    "Document archive is too complex.",
                    422,
                    {"limit": "entries"},
                )
            total = 0
            for info in infos:
                total += info.file_size
                if info.file_size and (
                    info.compress_size == 0
                    or info.file_size / info.compress_size > limits.docx_max_compression_ratio
                ):
                    raise AppError(
                        "archive_limits_exceeded",
                        "Document archive is too complex.",
                        422,
                        {"limit": "compression_ratio"},
                    )
            if total > limits.docx_max_uncompressed_bytes:
                raise AppError(
                    "archive_limits_exceeded",
                    "Document archive is too complex.",
                    422,
                    {"limit": "uncompressed_size"},
                )
            for info in infos:
                # Nested archives are refused outright: they could hide a second bomb layer.
                with zf.open(info) as member:
                    if member.read(len(ZIP_MAGIC)) == ZIP_MAGIC:
                        raise AppError(
                            "archive_limits_exceeded",
                            "Document archive is too complex.",
                            422,
                            {"limit": "nested_archive"},
                        )
            names = {info.filename.lower() for info in infos}
            if any(n.endswith("vbaproject.bin") for n in names):
                raise AppError(
                    "macro_enabled_document", "Macro-enabled documents are not accepted.", 415
                )
            try:
                ct_info = zf.getinfo("[Content_Types].xml")
            except KeyError:
                raise _unsupported("zip_not_docx") from None
            if ct_info.file_size > MAX_CONTENT_TYPES_BYTES:
                raise _unsupported("content_types_too_large")
            # Byte search, not an XML parse: no parser ever sees untrusted XML here.
            content_types = zf.read(ct_info)
    # RuntimeError: encrypted member; NotImplementedError: unknown compression method.
    except (zipfile.BadZipFile, OSError, EOFError, zlib.error, RuntimeError, NotImplementedError):
        raise _unsupported("malformed_zip") from None
    if DOCM_MAIN in content_types:
        raise AppError("macro_enabled_document", "Macro-enabled documents are not accepted.", 415)
    if DOCX_MAIN not in content_types:
        raise _unsupported("zip_not_docx")


def _check_image(path: Path, expected_format: str, limits: Limits) -> None:
    """Read only the image header; pixels are decoded later in the isolated worker."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(path) as img:
                width, height, fmt = img.width, img.height, img.format
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise AppError("image_too_large", "Image dimensions exceed the limit.", 422) from None
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
            raise AppError("malformed_image", "Image could not be read.", 422) from None
    if fmt != expected_format:
        raise AppError("malformed_image", "Image could not be read.", 422)
    if width * height > limits.max_image_pixels or max(width, height) > limits.max_image_side_px:
        raise AppError(
            "image_too_large",
            "Image dimensions exceed the limit.",
            422,
            {"width": width, "height": height},
        )


def _is_text(path: Path) -> bool:
    data = path.read_bytes()
    if data.startswith(UTF16_BOMS):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            return False
        return "\x00" not in text
    if b"\x00" in data:
        return False
    try:
        data.removeprefix(UTF8_BOM).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return False
    return True


def sniff(path: Path, extension: str, limits: Limits) -> FileKind:
    """Return the detected kind or raise AppError with a stable code."""
    if extension not in SUPPORTED_EXTENSIONS:
        raise _unsupported("extension_not_supported")
    with path.open("rb") as f:
        head = f.read(8)

    kind: FileKind
    if head.startswith(PDF_MAGIC):
        # A PDF that is also a valid ZIP is ambiguous by construction: refuse it.
        if zipfile.is_zipfile(path):
            raise _unsupported("polyglot")
        kind = PDF
    elif head.startswith(PNG_MAGIC):
        kind = PNG
    elif head.startswith(JPEG_MAGIC):
        kind = JPEG
    elif head.startswith(ZIP_MAGIC):
        if extension != "docx":
            raise AppError("extension_mismatch", "File content does not match its extension.", 415)
        _check_docx(path, limits)
        kind = DOCX
    elif _is_text(path):
        if extension != "txt":
            raise _unsupported("text_content_with_binary_extension")
        return TXT
    else:
        # NUL bytes mean binary content, not a mis-encoded text file (AC-2.1.2).
        if extension == "txt" and b"\x00" not in path.read_bytes():
            raise AppError("invalid_encoding", "Text files must be UTF-8 or UTF-16 with BOM.", 422)
        raise _unsupported("unrecognised_content")

    if extension not in kind.extensions:
        raise AppError("extension_mismatch", "File content does not match its extension.", 415)
    if kind in (PNG, JPEG):
        _check_image(path, "PNG" if kind is PNG else "JPEG", limits)
    return kind
