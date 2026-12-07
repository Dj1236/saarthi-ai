"""OCR evaluation metrics and report integrity (PR 2.6, AC-2.6.2)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "scripts" / "eval"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EVAL / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


metrics = load("metrics")


@pytest.mark.parametrize(
    ("a", "b", "distance"),
    [
        ("", "", 0),
        ("abc", "", 3),
        ("", "abc", 3),
        ("kitten", "sitting", 3),
        ("flaw", "lawn", 2),
        ("same", "same", 0),
        ("कि", "क", 1),  # a dropped matra is one character error
    ],
)
def test_edit_distance(a: str, b: str, distance: int) -> None:
    assert metrics.edit_distance(a, b) == distance
    assert metrics.edit_distance(b, a) == distance


def test_normalisation_is_nfc_and_whitespace_only() -> None:
    decomposed = "કિ"  # already NFC; NFC must not change Indic text
    assert metrics.normalize(f"  {decomposed}\n\t x ") == f"{decomposed} x"
    assert metrics.normalize("é") == "é"
    assert metrics.normalize("A.b") == "A.b"  # case and punctuation still count
    assert metrics.normalize("क‍ष") == "क‍ष"  # ZWJ kept


def test_cer_and_wer() -> None:
    assert metrics.char_errors("Total 500", "Total  500\n") == (0, 9)
    assert metrics.char_errors("Tota1 500", "Total 500") == (1, 9)
    assert metrics.word_errors("Total due 500", "Total 500") == (1, 2)
    assert metrics.rate(1, 4) == 0.25
    assert metrics.rate(0, 0) is None  # empty reference: undefined, never 0%


def test_readme_numbers_come_from_the_committed_results() -> None:
    """Every number in the README table is rendered from the committed results JSON."""
    runner = load("run_ocr_eval")
    readme = (ROOT / "docs/evaluation/README.md").read_text(encoding="utf-8")
    match = re.search(r"<!-- results:(\S+) -->\n(.*?)<!-- /results -->", readme, re.S)
    assert match, "README results block missing"
    results = json.loads((ROOT / "docs/evaluation/results" / match[1]).read_text("utf-8"))
    assert match[2] == runner.render_summary(results)
    assert results["synthetic"] is True
    assert results["sample_count"] == len(results["samples"])
