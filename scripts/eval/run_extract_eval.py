"""M4 extraction evaluation (docs/M4-PLAN.md §9) on the SYNTHETIC, unreviewed set.

Starts the real API on a throwaway data dir, uploads every document of
``data/evaluation/extraction/dataset.json``, waits for the processing run, runs the
extraction with the document's schema, and scores fields and entities against the truth.
``--repeat 2`` runs everything twice, each time on a fresh data dir, and records whether
the scored outcomes are identical (the reproducibility check of M4-PLAN §13).

Writes ``docs/evaluation/results/<date>-<sha>-extraction[-ollama].json``. Sensitive values
(phone, ID numbers, GSTIN, PAN, email) are written only masked. ``--summary FILE`` prints the
Markdown that docs/evaluation/EXTRACTION.md embeds (a test keeps them equal).

Run from the repo root (needs Tesseract eng+hin+guj for the scans):
    uv run --project backend python scripts/eval/run_extract_eval.py --repeat 2
    uv run --project backend python scripts/eval/run_extract_eval.py --provider ollama
"""

# ruff: noqa: S603, S607 - eval tool: fixed argv lists (git, python), no shell
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpx2 as httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.entities.patterns import find_entities, mask_text  # noqa: E402

DATA = ROOT / "data" / "evaluation" / "extraction"
RESULTS = ROOT / "docs" / "evaluation" / "results"
PY = ROOT / "backend" / ".venv" / "bin" / "python"
PORT = 8011
PRELIMINARY_BELOW = 100
STATUSES = ["extracted", "needs_review", "partially_extracted", "ambiguous", "invalid",
            "missing", "absent"]
ENTITY_TYPES = ["gstin", "pan", "phone", "email", "aadhaar_like"]
ID_TYPES = {*ENTITY_TYPES, "ifsc"}
# Values of these paths are safe to show in the results; every other string is masked.
PLAIN_PATHS = {"invoice_number", "seller_name", "buyer_name", "currency", "reference_number",
               "sender_organisation", "subject", "id_type"}


# --- the server -------------------------------------------------------------------------------

class Server:
    def __init__(self, data_dir: Path, env: dict[str, str]) -> None:
        self.env = {**os.environ, "SAARTHI_DATA_DIR": str(data_dir), "SAARTHI_PORT": str(PORT),
                    **env}
        subprocess.run([PY, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend",
                       env=self.env, check=True, capture_output=True)
        self.log = open(data_dir / "server.log", "ab")  # noqa: SIM115
        self.proc = subprocess.Popen([PY, "-m", "app"], cwd=ROOT / "backend", env=self.env,
                                     stdout=self.log, stderr=self.log, start_new_session=True)
        self.c = httpx.Client(base_url=f"http://127.0.0.1:{PORT}/api", timeout=60)
        for _ in range(200):
            try:
                if self.c.get("/health").status_code in (200, 503):
                    return
            except httpx.TransportError:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def close(self) -> None:
        self.c.close()
        self.proc.send_signal(signal.SIGTERM)
        self.proc.wait(30)
        self.log.close()


def _poll(c: httpx.Client, url: str, done: set[str], timeout: float = 300) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        body: dict[str, Any] = c.get(url).json()
        if body["status"] in done:
            return body
        time.sleep(0.05)
    raise SystemExit(f"{url} did not finish")


def _seconds(a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    return (dt.datetime.fromisoformat(b) - dt.datetime.fromisoformat(a)).total_seconds()


def collect(c: httpx.Client, doc: dict[str, Any], schemas: dict[str, str],
            provider: str) -> dict[str, Any]:
    """Upload, process and extract one document; return what the API reported."""
    data = (DATA / doc["file"]).read_bytes()
    r = c.post("/documents", files={"file": (doc["file"], data, "application/octet-stream")})
    if r.status_code >= 400:
        return {"refused": r.json()["error"]["code"]}
    run = _poll(c, f"/runs/{r.json()['run']['id']}",
                {"completed", "partially_completed", "failed", "cancelled"})
    out: dict[str, Any] = {"run_status": run["status"], "run_error": run["error_code"],
                           "process_s": _seconds(run["started_at"], run["finished_at"])}
    if run["status"] not in ("completed", "partially_completed"):
        return out
    r = c.post(f"/runs/{run['id']}/extractions",
               json={"schema_id": schemas[doc["schema"]], "provider": provider})
    r.raise_for_status()
    ext = _poll(c, f"/extractions/{r.json()['id']}?reveal=true", {"completed", "failed"})
    entities = c.get(f"/runs/{run['id']}/entities", params={"reveal": "true"}).json()
    return out | {
        "extraction_status": ext["status"], "extraction_error": ext["error_code"],
        "validation_status": ext["validation_status"],
        "extract_s": _seconds(ext["started_at"], ext["finished_at"]),
        "fields": ext.get("fields", []),
        "entities": entities if isinstance(entities, list) else entities.get("items", []),
    }


# --- scoring --------------------------------------------------------------------------------

def _fold(x: Any) -> Any:
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return round(float(x), 2)
    if isinstance(x, str):
        return " ".join(unicodedata.normalize("NFKC", x).casefold().split())
    return x


def _shown(path: str, value: Any) -> Any:
    """A wrong value as written to the results: identifiers and personal fields only masked."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    base = path.rsplit(".", 1)[-1].split("[")[0]
    has_id = any(h.entity_type in ID_TYPES for h in find_entities(str(value)))
    if not has_id and (base in PLAIN_PATHS or base == "description" or _is_date(value)):
        return value  # a model can put an ID into a name field: then it is masked too
    return mask_text(str(value)) if str(value).isascii() else "(withheld)"


def _is_date(value: Any) -> bool:
    try:
        dt.date.fromisoformat(str(value))
    except ValueError:
        return False
    return True


def _entity_key(kind: str, value: str) -> str:
    if kind == "phone":
        return "".join(ch for ch in value if ch.isdigit())[-10:]
    return value.strip().upper()


def score_doc(doc: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    """Per-field and per-entity outcomes; no raw sensitive value is kept."""
    preds = {f["path"]: f for f in got.get("fields", [])}
    fields = []
    for path, truth in doc["fields"].items():
        p = preds.get(path)
        status = p["status"] if p else "absent"
        row: dict[str, Any] = {"path": path, "expected": truth.get("status", "extracted"),
                               "status": status, "table": "line_items[" in path}
        if "value" in truth:
            value = p["value"] if p else None
            row["correct"] = p is not None and _fold(value) == _fold(truth["value"])
            ev = (p or {}).get("evidence")
            row["evidence_ok"] = bool(ev) and _fold(truth["raw"]) in _fold(ev["text"])
            if not row["correct"] and value is not None:
                row["got"] = _shown(path, value)
        fields.append(row)
    extras = [{"path": path, "status": p["status"]} for path, p in preds.items()
              if path not in doc["fields"] and p["status"] == "extracted"]
    want = {(e["type"], _entity_key(e["type"], e["value"])): e for e in doc["entities"]}
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for e in got.get("entities", []):
        if e["entity_type"] in ENTITY_TYPES:
            value = e["normalized_value"] or e["text"]
            found[(e["entity_type"], _entity_key(e["entity_type"], value))] = e
    entities = {
        "tp": sorted(k for k, _ in want.keys() & found.keys()),
        "fn": sorted(k for k, _ in want.keys() - found.keys()),
        "fp": sorted(k for k, _ in found.keys() - want.keys()),
        "checksum": [{"expected": w["checksum_valid"], "got": found[k]["checksum_valid"]}
                     for k, w in want.items() if "checksum_valid" in w and k in found],
    }
    return {"id": doc["id"], "language": doc["language"], "format": doc["format"],
            "case": doc["case"], "schema": doc["schema"],
            **{k: got.get(k) for k in ("refused", "run_status", "run_error", "extraction_status",
                                       "extraction_error", "validation_status")},
            "fields": fields, "extra_extracted": extras, "entities": entities}


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.1f}%)" if n else "0/0 (n/a)"


def field_metrics(rows: Iterable[tuple[dict[str, Any], dict[str, Any]]]) -> dict[str, Any]:
    """Counted separately, never blended: P, R and exact match on positives; abstention on
    negatives; invalid and needs_review counts over every field."""
    pos = neg = correct_ext = extracted = exact = abstained = expected_ok = 0
    invalid = review = ev_ok = 0
    for _, f in rows:
        if f["status"] == "extracted":
            extracted += 1
        invalid += f["status"] == "invalid"
        review += f["status"] == "needs_review"
        if f["expected"] == "extracted":
            pos += 1
            correct_ext += f["status"] == "extracted" and f["correct"]
            exact += f["status"] in ("extracted", "needs_review") and f["correct"]
            ev_ok += f["status"] == "extracted" and f["correct"] and f["evidence_ok"]
        else:
            neg += 1
            abstained += f["status"] != "extracted"
            expected_ok += f["status"] == f["expected"] or (
                f["expected"] == "missing" and f["status"] == "absent")
    return {"positives": pos, "negatives": neg, "extracted": extracted,
            "extracted_correct": correct_ext, "exact": exact, "abstained": abstained,
            "expected_status": expected_ok, "invalid": invalid, "needs_review": review,
            "evidence_ok": ev_ok, "preliminary": pos + neg < PRELIMINARY_BELOW}


def metrics(docs: list[dict[str, Any]]) -> dict[str, Any]:
    pairs = [(d, f) for d in docs for f in d["fields"]]
    groups: dict[str, dict[str, list[Any]]] = defaultdict(lambda: defaultdict(list))
    for d, f in pairs:
        groups["language"][d["language"]].append((d, f))
        groups["format"][d["format"]].append((d, f))
        groups["schema"][d["schema"]].append((d, f))
        groups["case"]["table" if f["table"] else d["case"]].append((d, f))
    confusion: dict[str, Counter[str]] = defaultdict(Counter)
    for _, f in pairs:
        confusion[f["expected"]][f["status"]] += 1
    extra = sum(len(d["extra_extracted"]) for d in docs)
    overall = field_metrics(pairs)
    overall["extracted"] += extra
    ent: dict[str, Counter[str]] = defaultdict(Counter)
    for d in docs:
        for k in ("tp", "fn", "fp"):
            for kind in d["entities"][k]:
                ent[kind][k] += 1
    checks = [c for d in docs for c in d["entities"]["checksum"]]
    ran = [d for d in docs if d["extraction_status"]]
    return {
        "overall": overall,
        "extra_extracted": extra,
        **{f"by_{g}": {k: field_metrics(v) for k, v in sorted(groups[g].items())}
           for g in ("language", "format", "schema", "case")},
        "confusion": {e: {s: confusion[e][s] for s in STATUSES} for e in sorted(confusion)},
        "entities": {k: dict(ent[k]) for k in ENTITY_TYPES},
        "checksum_correct": sum(c["expected"] == c["got"] for c in checks),
        "checksum_n": len(checks),
        "extraction_runs": len(ran),
        "valid_runs": sum(d["validation_status"] == "valid" for d in ran),
        "failures": [{"id": d["id"], "refused": d["refused"], "run": d["run_status"],
                      "error": d["run_error"] or d["extraction_error"]}
                     for d in docs if d["refused"] or not d["extraction_status"]
                     or d["extraction_status"] == "failed"],
    }


def _latency(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"median": None, "p95": None}
    ordered = sorted(values)
    return {"median": round(statistics.median(ordered), 3),
            "p95": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 3)}


def run_once(dataset: dict[str, Any], provider: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    env = {"SAARTHI_LLM_PROVIDER": "ollama"} if provider == "ollama" else {}
    tmp = Path(tempfile.mkdtemp(prefix="saarthi-extract-eval-"))
    server = Server(tmp, env)
    try:
        schemas = {s["name"]: s["id"] for s in server.c.get("/extraction-schemas").json()}
        health = server.c.get("/health").json()
        got = [(d, collect(server.c, d, schemas, provider)) for d in dataset["documents"]]
    finally:
        server.close()
        shutil.rmtree(tmp, ignore_errors=True)
    lat = {"process_s": _latency([g["process_s"] for _, g in got if g.get("process_s")]),
           "extract_s": _latency([g["extract_s"] for _, g in got if g.get("extract_s")])}
    return [score_doc(d, g) for d, g in got], {"latency": lat, "llm": health.get("llm")}


def _digest(llm: dict[str, Any] | None) -> str | None:
    """The installed model's digest, from the local Ollama (loopback only)."""
    if not llm:
        return None
    tags = httpx.get("http://127.0.0.1:11434/api/tags", timeout=10).json()
    return next((m["digest"] for m in tags["models"] if m["name"] == llm["model"]), None)


def _git_sha() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout.strip()


def run(provider: str, repeat: int) -> dict[str, Any]:
    raw = (DATA / "dataset.json").read_bytes()
    dataset = json.loads(raw)
    attempts = [run_once(dataset, provider) for _ in range(repeat)]
    docs, info = attempts[0]
    digests = [hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()
               for d, _ in attempts]
    date, sha = dt.date.today().isoformat(), _git_sha()
    suffix = "-ollama" if provider == "ollama" else ""
    return {
        "label": "SYNTHETIC, NOT REVIEWED, PRELIMINARY: says nothing about real documents",
        "file": f"{date}-{sha}-extraction{suffix}.json",
        "date": date,
        "git_sha": sha,
        "provider": provider,
        "llm": info["llm"],
        "model_digest": _digest(info["llm"]) if provider == "ollama" else None,
        "dataset": {"path": str((DATA / "dataset.json").relative_to(ROOT)),
                    "version": dataset["version"], "sha256": hashlib.sha256(raw).hexdigest(),
                    "documents": len(dataset["documents"]),
                    "field_truths": sum(len(d["fields"]) for d in dataset["documents"]),
                    "reviewed": 0},
        "repeats": repeat,
        "reproducible": len(set(digests)) == 1 if repeat > 1 else None,
        "outcome_sha256": digests,
        "latency_s": info["latency"],
        "metrics": metrics(docs),
        "documents": docs,
    }


# --- summary --------------------------------------------------------------------------------

def render_summary(res: dict[str, Any]) -> str:
    m, ds = res["metrics"], res["dataset"]
    rep = {True: "identical", False: "DIFFERENT", None: "not checked"}[res["reproducible"]]
    out = [
        f"<!-- results:{res['file']} -->",
        f"Results file: `docs/evaluation/results/{res['file']}`  ",
        f"Provider: `{res['provider']}`"
        + (f", model `{res['llm']['model']}` digest `{res['model_digest']}`"
           if res["provider"] == "ollama" else "") + ".  ",
        f"Dataset: `{ds['path']}` `{ds['version']}`, SHA-256 `{ds['sha256']}`,"
        f" {ds['documents']} documents, {ds['field_truths']} field truths, {ds['reviewed']}"
        " reviewed.  ",
        f"**{res['label']}.** Groups under {PRELIMINARY_BELOW} field truths are marked *prelim*."
        f" Runs: {res['repeats']}; scored outcomes {rep}.",
        "",
        "Positives are fields whose value is in the document. Negatives are fields that are"
        " missing, ambiguous or invalid there (or the whole document is unsupported): the only"
        " right answer is not to extract.",
        "",
    ]

    def table(title: str, groups: dict[str, Any]) -> None:
        out.extend([
            f"**{title}**", "",
            "| group | positives | precision | recall | exact match | evidence on the value |"
            " negatives | abstained | expected status | invalid | needs_review |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ])
        for k, s in groups.items():
            mark = " *prelim*" if s["preliminary"] else ""
            out.append(
                f"| {k}{mark} | {s['positives']} | {_pct(s['extracted_correct'], s['extracted'])}"
                f" | {_pct(s['extracted_correct'], s['positives'])}"
                f" | {_pct(s['exact'], s['positives'])}"
                f" | {_pct(s['evidence_ok'], s['extracted_correct'])}"
                f" | {s['negatives']} | {_pct(s['abstained'], s['negatives'])}"
                f" | {_pct(s['expected_status'], s['negatives'])} | {s['invalid']}"
                f" | {s['needs_review']} |"
            )
        out.append("")

    table("All fields", {"all": m["overall"]})
    table("By language", m["by_language"])
    table("By case group (table = line-item cells of a table)", m["by_case"])
    table("By format", m["by_format"])
    table("By schema", m["by_schema"])
    out.extend(["**Status confusion** (rows: expected; columns: reported)", "",
                "| expected | " + " | ".join(STATUSES) + " |", "|---" * (len(STATUSES) + 1) + "|"])
    for e, row in m["confusion"].items():
        out.append(f"| {e} | " + " | ".join(str(row[s]) for s in STATUSES) + " |")
    out.extend(["", "**Entities** (type and normalised value per document; date, money,"
                " organisation, IFSC and document numbers are not scored)", "",
                "| type | tp | fp | fn | precision | recall |", "|---|---|---|---|---|---|"])
    for kind, c in m["entities"].items():
        tp, fp, fn = c.get("tp", 0), c.get("fp", 0), c.get("fn", 0)
        out.append(f"| {kind} | {tp} | {fp} | {fn} | {_pct(tp, tp + fp)} | {_pct(tp, tp + fn)} |")
    lat = res["latency_s"]
    out.extend([
        "",
        f"**Extracted values not in the truth** (count against precision):"
        f" {m['extra_extracted']}.  ",
        "**Checksum flag as expected** (GSTIN mod-36, Aadhaar-like Verhoeff):"
        f" {_pct(m['checksum_correct'], m['checksum_n'])}"
        " (a format check only, not identity or authenticity verification).  ",
        f"**Schema validation rate:** {_pct(m['valid_runs'], m['extraction_runs'])} extraction"
        " runs `valid`.  ",
        "**Failures and refusals:** " + (", ".join(
            f"`{f['id']}` ({f['refused'] or f['run'] or 'extraction'}: {f['error']})"
            for f in m["failures"]) or "none") + ".  ",
        f"**Latency** (this machine, seconds): processing median {lat['process_s']['median']},"
        f" p95 {lat['process_s']['p95']}; extraction median {lat['extract_s']['median']},"
        f" p95 {lat['extract_s']['p95']}.",
        "<!-- /results -->",
    ])
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["rule_based", "ollama"], default="rule_based")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--summary", type=Path, help="print the Markdown for a results file")
    args = parser.parse_args()
    if args.summary:
        print(render_summary(json.loads(args.summary.read_text())), end="")
        return
    res = run(args.provider, args.repeat)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / res["file"]).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    print(render_summary(res), end="")


if __name__ == "__main__":
    main()
