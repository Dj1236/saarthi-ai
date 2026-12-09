"""M3 PR 3.5: the language evaluation set and report stay reproducible and honest."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "scripts" / "eval"
DATA = ROOT / "data" / "evaluation" / "language"
DOC = ROOT / "docs" / "evaluation" / "LANGUAGE.md"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EVAL / f"{name}.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load("gen_lang_dataset")
run = _load("run_lang_eval")


def test_regeneration_is_byte_identical() -> None:
    rows = gen.build()
    data = gen.render(rows)
    committed = (DATA / "dataset.json").read_bytes()
    assert data.encode() == committed
    sha = hashlib.sha256(committed).hexdigest()
    assert gen.review_sheet(rows, sha) == (DATA / "REVIEW.md").read_text(encoding="utf-8")


def test_every_row_is_marked_unreviewed_until_a_reviewer_signs() -> None:
    rows = json.loads((DATA / "dataset.json").read_text())["rows"]
    assert {r["review"] for r in rows} == {"NOT REVIEWED"}
    assert "**Status: NOT REVIEWED.**" in (DATA / "REVIEW.md").read_text(encoding="utf-8")


def test_plan_minimum_counts() -> None:
    rows = json.loads((DATA / "dataset.json").read_text())["rows"]
    count = {c: sum(r["category"] == c for r in rows) for c in {r["category"] for r in rows}}
    assert count["long"] >= 150
    assert count["medium"] >= 100
    assert count["short"] >= 50
    assert count["mixed"] >= 50
    assert count["code_mixed_short"] >= 20
    assert count["ambiguous_devanagari"] >= 20
    assert count["digits_symbols"] >= 15
    assert count["empty"] >= 5
    assert count["unsupported"] >= 30
    assert count["unsupported_devanagari"] >= 10
    assert count["mixed_unsupported"] >= 10
    assert count["corrupted"] >= 25


def _latest() -> dict[str, object]:
    block = re.search(r"<!-- results:(\S+) -->", DOC.read_text(encoding="utf-8"))
    assert block
    return json.loads((ROOT / "docs" / "evaluation" / "results" / block[1]).read_text())


def test_report_matches_its_results_file() -> None:
    results = _latest()
    text = DOC.read_text(encoding="utf-8")
    start, end = text.index("<!-- results:"), text.index("<!-- /results -->")
    assert text[start : end + len("<!-- /results -->\n")] == run.render_summary(results)


def test_results_name_the_committed_dataset_and_say_what_they_are() -> None:
    results = _latest()
    dataset = results["dataset"]
    assert isinstance(dataset, dict)
    committed = hashlib.sha256((DATA / "dataset.json").read_bytes()).hexdigest()
    assert dataset["sha256"] == committed
    assert dataset["reviewed_rows"] == 0
    assert results["reviewed"] is None
    assert "SYNTHETIC" in str(results["label"])
    assert "NOT REVIEWED" in str(results["label"])
    assert "PRELIMINARY" in str(results["label"])


def test_results_reproduce_from_the_dataset() -> None:
    """The stored per-row predictions are what the current detector gives."""
    rows = json.loads((DATA / "dataset.json").read_text())["rows"]
    stored = {p["id"]: p for p in _latest()["predictions"]}  # type: ignore[attr-defined]
    for row in rows:
        got, want = run.predict(row), dict(stored[row["id"]])
        # Scores are float32 model output; allow last-digit differences across CPUs.
        for key in ("confidence", "devanagari"):
            a, b = got.pop(key, None), want.pop(key, None)
            if isinstance(a, dict) and isinstance(b, dict):
                assert abs(a.pop("score") - b.pop("score")) < 1e-4, row["id"]
                assert a == b, row["id"]
            elif a is None or b is None:
                assert a == b, row["id"]
            else:
                assert abs(a - b) < 1e-4, row["id"]
        assert got == want, row["id"]


def test_metrics_and_invariants_on_a_tiny_set() -> None:
    rows = [
        {
            "id": "a",
            "category": "long",
            "text": "x",
            "truth": "hi",
            "letters": 60,
            "language": "hi",
        },
        {
            "id": "b",
            "category": "unsupported",
            "text": "y",
            "truth": "und",
            "letters": 30,
            "language": "bn",
        },
    ]
    preds = [
        {"id": "a", "pred": "mr", "languages": [["mr", 1.0]], "is_mixed": False, "violations": []},
        {"id": "b", "pred": "und", "languages": [], "is_mixed": False, "violations": []},
    ]
    m = run.metrics(rows, preds)
    assert m["confusion"]["hi"]["mr"] == 1
    assert m["precision_recall"]["mr"] == {"tp": 0, "predicted": 1, "actual": 0}
    assert m["unsupported"] == {"n": 1, "und": 1, "wrong": []}
    assert run.invariant_violations("a\u200db", "ab") == ["zwj_zwnj_changed"]
    assert run.invariant_violations("ab", "a") == ["letters_changed"]
