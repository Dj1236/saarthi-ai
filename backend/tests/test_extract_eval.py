"""M4 PR 4.7: the extraction evaluation set and report stay reproducible and honest
(AC-4.6, AC-4.14)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "scripts" / "eval"
DATA = ROOT / "data" / "evaluation" / "extraction"
RESULTS = ROOT / "docs" / "evaluation" / "results"
DOC = ROOT / "docs" / "evaluation" / "EXTRACTION.md"


def _load(name: str) -> ModuleType:
    sys.path.insert(0, str(EVAL))
    spec = importlib.util.spec_from_file_location(name, EVAL / f"{name}.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load("gen_extract_dataset")
run = _load("run_extract_eval")
DATASET = json.loads((DATA / "dataset.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((DATA / "MANIFEST.json").read_text())


def _results() -> list[Path]:
    return sorted(RESULTS.glob("*-extraction*.json"))


def test_truth_regenerates_identically(tmp_path: Path) -> None:
    built = gen.documents()
    committed = [{k: v for k, v in d.items() if k != "file"} for d in DATASET["documents"]]
    assert built == committed
    for doc in built:  # TXT and DOCX need no browser: rebuild them byte for byte
        path = tmp_path / gen.file_name(doc)
        if doc["format"] == "txt":
            path.write_text(
                "\n".join(doc["lines"]) + ("\n" if doc["lines"] else ""), encoding="utf-8"
            )
        elif doc["format"] == "docx":
            gen.write_docx(doc, path)
        else:
            continue
        assert hashlib.sha256(path.read_bytes()).hexdigest() == MANIFEST[path.name], path.name


def test_manifest_matches_the_committed_files() -> None:
    for name, digest in MANIFEST.items():
        assert hashlib.sha256((DATA / name).read_bytes()).hexdigest() == digest, name


def test_plan_coverage() -> None:
    docs = DATASET["documents"]
    assert len(docs) >= 40
    assert sum(len(d["fields"]) for d in docs) >= 300
    assert {"en", "hi", "gu", "en+hi", "en+gu"} <= {d["language"] for d in docs}
    assert {"txt", "docx", "pdf", "scan", "png"} <= {d["format"] for d in docs}
    assert {
        "form",
        "table",
        "missing",
        "ambiguous",
        "invalid",
        "unsupported",
        "injection",
        "low_ocr",
        "failure",
    } <= {d["case"] for d in docs}
    assert "**Status: NOT REVIEWED.**" in (DATA / "REVIEW.md").read_text(encoding="utf-8")


def test_results_are_reproducible_and_from_this_dataset() -> None:
    sha = hashlib.sha256((DATA / "dataset.json").read_bytes()).hexdigest()
    rule = [p for p in _results() if "ollama" not in p.name]
    assert rule
    for path in _results():
        res = json.loads(path.read_text())
        assert res["dataset"]["sha256"] == sha, path.name
        assert res["dataset"]["reviewed"] == 0
        assert res["label"].startswith("SYNTHETIC, NOT REVIEWED, PRELIMINARY")
    latest = json.loads(rule[-1].read_text())
    assert latest["repeats"] >= 2
    assert latest["reproducible"] is True


def test_report_embeds_the_committed_results() -> None:
    text = DOC.read_text(encoding="utf-8")
    blocks = re.findall(r"<!-- results:(\S+) -->.*?<!-- /results -->\n", text, re.S)
    assert blocks
    for name in blocks:
        block = re.search(rf"<!-- results:{re.escape(name)} -->.*?<!-- /results -->\n", text, re.S)
        assert block
        expected = run.render_summary(json.loads((RESULTS / name).read_text()))
        assert block.group(0) == expected, name


def test_no_sensitive_value_leaks_into_results_or_report() -> None:
    """AC-4.14: identifiers appear in evaluation output only masked."""
    probes = set()
    for doc in DATASET["documents"]:
        for e in doc["entities"]:
            probes.add(e["value"])
            if e["type"] == "phone":
                probes.add(e["value"][-10:])
        for path in ("phone", "id_number", "seller_gstin"):
            if "raw" in doc["fields"].get(path, {}):
                probes.add(doc["fields"][path]["raw"])
    for path in [*_results(), DOC]:
        text = path.read_text(encoding="utf-8")
        leaked = sorted(p[-4:] for p in probes if p in text)
        assert not leaked, (path.name, leaked)


def test_checksum_is_never_called_identity_verification() -> None:
    text = DOC.read_text(encoding="utf-8").lower()
    for m in re.finditer(r"(identity|authenticity) verification", text):
        before = text[max(0, m.start() - 60) : m.start()].split()
        assert {"not", "never"} & set(before), m.group(0)  # only ever as a denial


infer = _load("run_infer_eval")
INFER_DOC = ROOT / "docs" / "evaluation" / "INFERRED-LANGUAGE.md"


def test_inferred_language_report_embeds_its_results() -> None:
    """AC-4.8: the before (M3) and after (inferred) table is generated from committed JSON."""
    text = INFER_DOC.read_text(encoding="utf-8")
    [name] = re.findall(r"<!-- results:(\S+) -->", text)
    res = json.loads((RESULTS / name).read_text())
    assert infer.render_summary(res) in text
    assert res["label"].startswith("SYNTHETIC, NOT REVIEWED, PRELIMINARY")
    rows = res["rows"]
    assert {r["set"] for r in rows} == {"M3 end-to-end", "M4 forms", "M4-PLAN §8 cases"}
    assert any(r["known_limit"] for r in rows)  # Bhojpuri: disclosed, not fixed
