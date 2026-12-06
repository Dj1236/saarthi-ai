"""Upload staging: copy to a private temp file while hashing and enforcing the size cap."""

from __future__ import annotations

import hashlib
import unicodedata
import uuid
from pathlib import Path
from typing import BinaryIO

from app.errors import AppError

CHUNK = 1024 * 1024
MAX_NAME = 255
# Bidi controls can disguise extensions (e.g. "invoice‮fdp.exe").
_BIDI = {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))}


def sanitize_filename(raw: str | None) -> tuple[str, str]:
    """Return (display_name, lowercase extension). Display only, never used as a path."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch not in _BIDI and unicodedata.category(ch) != "Cc").strip(
        " ."
    )
    stem, dot, ext = name.rpartition(".")
    extension = ext.lower() if dot and stem else ""
    if len(name) > MAX_NAME:
        keep = MAX_NAME - len(extension) - 1
        name = f"{stem[:keep]}.{extension}" if extension else name[:MAX_NAME]
    return name or "document", extension


def stage_upload(source: BinaryIO, tmp_dir: Path, max_bytes: int) -> tuple[Path, str, int]:
    """Copy into ``tmp_dir`` as ``<uuid>.part``. Returns (path, sha256, size).

    On any failure the partial file is removed before the error propagates.
    """
    path = tmp_dir / f"{uuid.uuid4().hex}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("xb") as out:
            path.chmod(0o600)
            while chunk := source.read(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise AppError(
                        "file_too_large",
                        "File exceeds the upload size limit.",
                        413,
                        {"max_bytes": max_bytes},
                    )
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise AppError("empty_file", "File is empty.", 422)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path, digest.hexdigest(), size
