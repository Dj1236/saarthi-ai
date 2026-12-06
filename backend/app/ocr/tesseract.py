"""Tesseract availability probe.

Reports what is actually installed. An installed language pack is *not* proof of
OCR quality for that language; quality is measured separately (EVALUATION-PLAN).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

PROBE_TIMEOUT_SECONDS = 10


class OcrProbe(BaseModel):
    status: Literal["available", "degraded", "unavailable"]
    engine: str = "tesseract"
    version: str | None = None
    languages: list[str] = []
    missing_languages: list[str] = []
    reason: str | None = None


def parse_version(output: str) -> str | None:
    first = output.strip().splitlines()[0] if output.strip() else ""
    parts = first.split()
    return parts[1] if len(parts) >= 2 and parts[0] == "tesseract" else None


def parse_languages(output: str) -> list[str]:
    lines = output.strip().splitlines()
    # First line is a header: 'List of available languages in "..." (N):'
    return sorted(line.strip() for line in lines[1:] if line.strip())


def probe(cmd: str, required: list[str], tessdata_prefix: Path | None = None) -> OcrProbe:
    binary = shutil.which(cmd)
    if binary is None:
        return OcrProbe(status="unavailable", missing_languages=required, reason="not_installed")

    env = dict(os.environ)
    if tessdata_prefix is not None:
        env["TESSDATA_PREFIX"] = str(tessdata_prefix)
    try:
        version_out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            env=env,
            check=True,
        )
        langs_out = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [binary, "--list-langs"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            env=env,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return OcrProbe(status="unavailable", missing_languages=required, reason="probe_failed")

    # Tesseract 4 printed --version to stderr; 5 uses stdout.
    version = parse_version(version_out.stdout or version_out.stderr)
    installed = set(parse_languages(langs_out.stdout))
    present = [lang for lang in required if lang in installed]
    missing = [lang for lang in required if lang not in installed]
    if not present:
        return OcrProbe(
            status="unavailable",
            version=version,
            missing_languages=missing,
            reason="no_required_languages",
        )
    return OcrProbe(
        status="degraded" if missing else "available",
        version=version,
        languages=present,
        missing_languages=missing,
        reason="missing_languages" if missing else None,
    )
