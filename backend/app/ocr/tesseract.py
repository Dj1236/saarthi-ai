"""Tesseract availability probe and OCR engine (SPEC FR-OCR-1, D1).

The probe reports what is actually installed. An installed language pack is *not* proof
of OCR quality for that language; quality is measured separately (EVALUATION-PLAN).

The engine runs ``tesseract stdin stdout -l <langs> --psm 3 tsv`` directly: fixed argv,
no shell, PNG bytes on stdin, TSV on stdout (no temp files), a hard timeout and a cap on
output size. It runs in the job child's process group, so killing the job kills it too.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import IO, Literal

from pydantic import BaseModel

from app.ocr.base import OcrError, OcrLine, OcrWord

PROBE_TIMEOUT_SECONDS = 10
MAX_TSV_BYTES = 16 * 1024 * 1024
_LANG = re.compile(r"^[A-Za-z0-9_]{1,32}$")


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


def parse_tsv(tsv: str) -> list[OcrLine]:
    """Group Tesseract word rows (level 5) into lines. Confidence -1 means none."""
    lines: dict[tuple[str, ...], list[OcrWord]] = {}
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5" or not cols[11].strip():
            continue
        try:
            left, top, width, height = (float(c) for c in cols[6:10])
            conf = float(cols[10])
        except ValueError:
            continue
        word = OcrWord(
            text=cols[11].strip(),
            bbox=(left, top, left + width, top + height),
            confidence=None if conf < 0 else min(conf, 100.0) / 100,
        )
        lines.setdefault(tuple(cols[1:5]), []).append(word)
    out = []
    for words in lines.values():
        confs = [w.confidence for w in words if w.confidence is not None]
        out.append(
            OcrLine(
                text=" ".join(w.text for w in words),
                bbox=(
                    min(w.bbox[0] for w in words),
                    min(w.bbox[1] for w in words),
                    max(w.bbox[2] for w in words),
                    max(w.bbox[3] for w in words),
                ),
                confidence=sum(confs) / len(confs) if confs else None,
                words=words,
            )
        )
    return out


def _feed(stdin: IO[bytes], data: bytes) -> None:
    try:
        stdin.write(data)
        stdin.close()
    except OSError:  # tesseract exited early (killed or failed); reported via exit code
        pass


class TesseractEngine:
    def __init__(
        self, cmd: str, *, timeout: float, threads: int, tessdata_prefix: Path | None = None
    ) -> None:
        self.cmd, self.timeout, self.threads, self.tessdata_prefix = (
            cmd,
            timeout,
            threads,
            tessdata_prefix,
        )

    def recognize(self, png: bytes, languages: list[str], dpi: int | None) -> list[OcrLine]:
        binary = shutil.which(self.cmd)
        if binary is None:
            raise OcrError("unavailable")
        if not languages or not all(_LANG.match(lang) for lang in languages):
            raise OcrError("unavailable")
        argv = [binary, "stdin", "stdout", "-l", "+".join(languages), "--psm", "3"]
        if dpi is not None:
            argv += ["--dpi", str(dpi)]
        env = dict(os.environ, OMP_THREAD_LIMIT=str(self.threads))
        if self.tessdata_prefix is not None:
            env["TESSDATA_PREFIX"] = str(self.tessdata_prefix)
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell, no user input
                [*argv, "tsv"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except OSError:
            raise OcrError("unavailable") from None
        timed_out = threading.Event()

        def expire() -> None:
            timed_out.set()
            proc.kill()

        timer = threading.Timer(self.timeout, expire)
        timer.start()
        stdin, stdout = proc.stdin, proc.stdout
        if stdin is None or stdout is None:  # cannot happen with PIPE; narrows the types
            raise OcrError("failed")
        writer = threading.Thread(target=_feed, args=(stdin, png), daemon=True)
        writer.start()
        try:
            out = stdout.read(MAX_TSV_BYTES + 1)
            if len(out) > MAX_TSV_BYTES:
                raise OcrError("failed")
            code = proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            writer.join()
            stdout.close()
        if timed_out.is_set():
            raise OcrError("timeout")
        if code != 0:
            raise OcrError("failed")
        return parse_tsv(out.decode("utf-8", errors="replace"))
