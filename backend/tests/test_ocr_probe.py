from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest

from app.ocr.tesseract import parse_languages, parse_version, probe

LANGS_HEADER = 'List of available languages in "/x/tessdata/" (3):'


def fake_tesseract(tmp_path: Path, langs: list[str], *, fail: bool = False) -> str:
    """A stand-in binary so the subprocess path is exercised without real Tesseract."""
    script = tmp_path / "tesseract"
    listing = "\\n".join([LANGS_HEADER, *langs])
    body = (
        "exit 1"
        if fail
        else (
            f'if [ "$1" = "--version" ]; then echo "tesseract 5.5.5"; '
            f'else printf "{listing}\\n"; fi'
        )
    )
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_parse_version() -> None:
    assert parse_version("tesseract 5.5.5\n leptonica-1.87.0") == "5.5.5"
    assert parse_version("") is None
    assert parse_version("something else") is None


def test_parse_languages_skips_header() -> None:
    assert parse_languages(f"{LANGS_HEADER}\nhin\neng\n\nguj\n") == ["eng", "guj", "hin"]


def test_missing_binary_is_unavailable() -> None:
    result = probe("definitely-not-tesseract-xyz", ["eng", "hin"])
    assert result.status == "unavailable"
    assert result.reason == "not_installed"
    assert result.missing_languages == ["eng", "hin"]


def test_all_languages_present(tmp_path: Path) -> None:
    result = probe(fake_tesseract(tmp_path, ["eng", "hin", "guj", "osd"]), ["eng", "hin", "guj"])
    assert result.status == "available"
    assert result.version == "5.5.5"
    assert result.languages == ["eng", "hin", "guj"]
    assert result.missing_languages == []


def test_some_languages_missing_is_degraded(tmp_path: Path) -> None:
    result = probe(fake_tesseract(tmp_path, ["eng"]), ["eng", "hin", "guj"])
    assert result.status == "degraded"
    assert result.languages == ["eng"]
    assert result.missing_languages == ["hin", "guj"]


def test_no_required_languages_is_unavailable(tmp_path: Path) -> None:
    result = probe(fake_tesseract(tmp_path, ["fra"]), ["hin"])
    assert result.status == "unavailable"
    assert result.reason == "no_required_languages"


def test_failing_binary_is_unavailable(tmp_path: Path) -> None:
    result = probe(fake_tesseract(tmp_path, [], fail=True), ["eng"])
    assert result.status == "unavailable"
    assert result.reason == "probe_failed"


def test_real_tesseract_reports_indic_languages() -> None:
    """Integration check against the installed engine. CI sets SAARTHI_REQUIRE_TESSERACT=1."""
    if shutil.which("tesseract") is None:
        if os.environ.get("SAARTHI_REQUIRE_TESSERACT") == "1":
            pytest.fail("tesseract required but not installed")
        pytest.skip("tesseract not installed on this machine")
    result = probe("tesseract", ["eng", "hin", "guj"])
    assert result.status == "available", result
    assert result.version is not None
