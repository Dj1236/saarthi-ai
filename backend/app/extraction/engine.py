"""Rule-based extraction, typed coercion, validation and field statuses
(SPEC FR-EXT-3..7; docs/M4-PLAN.md §5.3). Pure functions: runs in the job child.

Every value comes from a span of a real block's ``normalized_text``. A field is
``extracted`` only with that evidence; anything weaker gets a weaker status.
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.entities.patterns import _DATE, _NUM
from app.entities.values import parse_date, parse_number
from app.extraction.ground import locate
from app.extraction.schema import FieldDef, SchemaDefinition, compile_model, field_annotation
from app.normalization.text import compare_form

PROVIDER_VERSION = "saarthi-ext/1"
OCR_REVIEW_BELOW = 0.60  # FR-EXT-6: OCR confidence under 60 means needs_review
_SEPARATORS = " \t:-.=|\u2013\uff1a"
_TRAILING = " \t,;|"
_NUMBER = re.compile(rf"{_NUM}")
_TRUE = {"yes", "true", "y", "हाँ", "हां", "હા"}
_FALSE = {"no", "false", "n", "नहीं", "ના"}


@dataclass(frozen=True)
class SourceBlock:
    id: str
    page_number: int
    text: str  # normalized_text
    confidence: float | None = None  # OCR confidence 0-1; None for native text
    table: list[list[str | None]] | None = None


@dataclass
class Candidate:
    path: str
    block: SourceBlock
    start: int
    end: int
    method: str

    @property
    def raw(self) -> str:
        return self.block.text[self.start : self.end]


@dataclass
class FieldResult:
    path: str
    status: str
    method: str
    value: Any = None
    raw_text: str | None = None
    block: SourceBlock | None = None
    start: int | None = None
    end: int | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)

    def row(self) -> dict[str, Any]:
        b = self.block
        return {
            "path": self.path,
            "status": self.status,
            "method": self.method,
            "value": self.value,
            "raw_text": self.raw_text,
            "confidence": None,  # rule-based: no calibrated probability (ARCHITECTURE §7)
            "evidence_block_id": b.id if b else None,
            "evidence_page": b.page_number if b else None,
            "evidence_text": b.text[self.start : self.end]
            if b and self.start is not None
            else None,
            "evidence_start": self.start,
            "evidence_end": self.end,
            "validation_errors": self.errors,
            "candidates": self.candidates,
        }


# --- candidate finding ---------------------------------------------------------------------


def _wordy(ch: str) -> bool:
    # Indic vowel signs and viramas are marks, not alnum: "क्रेता" must not match in "विक्रेता"
    return unicodedata.category(ch)[0] in "LNM"


def _word_edge(text: str, s: int, e: int) -> bool:
    return (s == 0 or not _wordy(text[s - 1])) and (e == len(text) or not _wordy(text[e]))


def _label_spans(text: str, label: str) -> list[tuple[int, int]]:
    spans, pos = [], 0
    while (hit := locate(label, text, pos)) is not None:
        if _word_edge(text, *hit):
            spans.append(hit)
        pos = hit[0] + 1
    return spans


def _label_candidates(
    path: str, f: FieldDef, blocks: list[SourceBlock], all_labels: list[str]
) -> list[Candidate]:
    found: list[Candidate] = []
    for block in blocks:
        t = block.text
        taken: list[tuple[int, int]] = []
        for label in sorted(f.labels, key=len, reverse=True):  # "Invoice Date" before "Date"
            for ls, le in _label_spans(t, label):
                if any(ls < e and le > s for s, e in taken):
                    continue
                taken.append((ls, le))
                vs = le
                while vs < len(t) and t[vs] in _SEPARATORS:
                    vs += 1
                ve = t.find("\n", vs)
                ve = len(t) if ve == -1 else ve
                for other in all_labels:  # stop before the next label on the same line
                    for os_, _ in _label_spans(t[vs:ve], other):
                        if os_ > 0:
                            ve = min(ve, vs + os_)
                while ve > vs and t[ve - 1] in _TRAILING:
                    ve -= 1
                # shortcut: a value on the line after its label is not read; add when forms need it
                if ve > vs:
                    found.append(Candidate(path, block, vs, ve, "rule:label"))
    return found


def _narrow(c: Candidate, kind: str) -> Candidate:
    """Dates and numbers: keep only the first date or number token inside the value."""
    pattern = _DATE if kind == "date" else _NUMBER
    m = pattern.search(c.raw)
    if m is None:
        return c
    return Candidate(c.path, c.block, c.start + m.start(), c.start + m.end(), c.method)


# --- coercion and per-field validation (the compiled field type is the gate) -------------


class CoercionError(ValueError):
    pass


def coerce(f: FieldDef | str, raw: str, values: list[str] | None = None) -> Any:
    kind = f if isinstance(f, str) else (f.items if f.type == "array" else f.type)
    text = raw.strip()
    if kind == "date":
        day = parse_date(text)
        if day is None:
            raise CoercionError("not a date in a supported format (DD/MM/YYYY, YYYY-MM-DD, ...)")
        return day.isoformat()
    if kind in ("number", "integer"):
        number = parse_number(text)
        if number is None:
            raise CoercionError("not a number")
        if kind == "integer":
            if number != number.to_integral():
                raise CoercionError("not an integer")
            return int(number)
        return float(number)
    if kind == "boolean":
        folded = compare_form(text)
        if folded in _TRUE or folded in _FALSE:
            return folded in _TRUE
        raise CoercionError("not a yes/no value")
    if kind == "enum":
        options = values if values is not None else (f.values if isinstance(f, FieldDef) else None)
        for v in options or []:
            if compare_form(v) == compare_form(text):
                return v
        raise CoercionError("not one of the allowed values")
    return text


def _check(f: FieldDef, value: Any) -> list[dict[str, Any]]:
    try:
        TypeAdapter(field_annotation(f, scalar=True)).validate_python(value)
    except ValidationError as exc:
        return [{"loc": [], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return []


def decide(path: str, f: FieldDef, cands: list[Candidate], method: str) -> FieldResult:
    """FR-EXT-6 for one value field."""
    if not cands:
        return FieldResult(path, "missing", method)
    kind = f.items if f.type == "array" else f.type
    good: list[tuple[Candidate, Any]] = []
    bad: list[tuple[Candidate, list[dict[str, Any]]]] = []
    for c in cands:
        if kind in ("date", "number", "integer"):
            c = _narrow(c, "date" if kind == "date" else "number")
        try:
            value = coerce(f, c.raw)
        except CoercionError as exc:
            bad.append((c, [{"loc": [], "msg": str(exc), "type": "coercion"}]))
            continue
        errors = _check(f, value)
        (bad.append((c, errors)) if errors else good.append((c, value)))
    listing = [
        {"block_id": c.block.id, "page": c.block.page_number, "start": c.start, "end": c.end}
        | ({"value": v} if (c, v) in good else {"valid": False})
        for c, v in [*good, *((c, None) for c, _ in bad)]
    ]
    if not good:
        c, errors = bad[0]
        return FieldResult(
            path, "invalid", c.method, raw_text=c.raw, errors=errors, candidates=listing
        )
    distinct = {repr(v) for _, v in good}
    if len(distinct) > 1:
        return FieldResult(path, "ambiguous", method, candidates=listing)
    c, value = good[0]
    low_ocr = c.block.confidence is not None and c.block.confidence < OCR_REVIEW_BELOW
    return FieldResult(
        path,
        "needs_review" if low_ocr else "extracted",
        c.method,
        value=value,
        raw_text=c.raw,
        block=c.block,
        start=c.start,
        end=c.end,
        candidates=listing if len(good) + len(bad) > 1 else [],
    )


# --- tables -> arrays of objects ------------------------------------------------------------


def _table_rows(
    f: FieldDef, path: str, blocks: list[SourceBlock], stop_labels: set[str]
) -> list[dict[str, Candidate]]:
    children = f.fields or []
    rows: list[dict[str, Candidate]] = []
    for block in blocks:
        if not block.table or len(block.table) < 2:
            continue
        header = [compare_form(c or "") for c in block.table[0]]
        columns: dict[int, FieldDef] = {}
        for i, h in enumerate(header):
            for child in children:
                if child.type in ("object", "array"):
                    continue  # a table cell holds one scalar
                if any(compare_form(lbl) == h for lbl in child.labels):
                    columns.setdefault(i, child)
        if not any(child.required for child in columns.values()):
            continue
        pos = 0
        for cells in block.table[1:]:
            if any(compare_form(c or "") in stop_labels for c in cells):
                continue  # a "Total" row is not a line item
            row: dict[str, Candidate] = {}
            for i, child in columns.items():
                cell = cells[i] if i < len(cells) else None
                if not cell or not cell.strip():
                    continue
                span = locate(cell, block.text, pos)
                if span is None:
                    continue  # never invent evidence: a cell not in the block text is skipped
                pos = span[1]
                row[child.name] = Candidate(
                    f"{path}[{len(rows)}].{child.name}", block, span[0], span[1], "rule:table"
                )
            if row:
                rows.append(row)
    return rows


# --- whole schema ----------------------------------------------------------------------------


def _labels(fields: list[FieldDef]) -> list[str]:
    out: list[str] = []
    for f in fields:
        out += f.labels
        out += _labels(f.fields or [])
    return out


def _walk(
    fields: list[FieldDef],
    prefix: str,
    blocks: list[SourceBlock],
    all_labels: list[str],
    stop_labels: set[str],
) -> list[FieldResult]:
    results: list[FieldResult] = []
    for f in fields:
        path = f"{prefix}{f.name}"
        if f.type == "object":
            inner = _walk(f.fields or [], f"{path}.", blocks, all_labels, stop_labels)
            results += inner
            results += _aggregate(path, f, inner)
        elif f.type == "array" and f.items == "object":
            rows = _table_rows(f, path, blocks, stop_labels)
            for i, row in enumerate(rows):
                inner = [
                    decide(f"{path}[{i}].{c.name}", c, [row[c.name]] if c.name in row else [],
                           "rule:table")
                    for c in f.fields or []
                ]  # fmt: skip
                results += inner
                results += _aggregate(f"{path}[{i}]", f, inner)
            if not rows:
                results.append(FieldResult(path, "missing", "rule:table"))
        elif f.type == "array":
            cands = _label_candidates(path, f, blocks, all_labels)
            for i, c in enumerate(cands):
                results.append(decide(f"{path}[{i}]", f, [c], "rule:label"))
            if not cands:
                results.append(FieldResult(path, "missing", "rule:label"))
        else:
            results.append(
                decide(path, f, _label_candidates(path, f, blocks, all_labels), "rule:label")
            )
    return results


def _aggregate(path: str, f: FieldDef, inner: list[FieldResult]) -> list[FieldResult]:
    """A row for an object only when it is incomplete (FR-EXT-6 partially_extracted) or
    absent; a complete object needs no row because its children carry the evidence."""
    required = {c.name for c in f.fields or [] if c.required}
    found = {r.path.rsplit(".", 1)[-1] for r in inner if r.status != "missing"}
    if not found:
        return [FieldResult(path, "missing", "rule:aggregate")] if f.type == "object" else []
    if required - found:
        missing = sorted(required - found)
        return [
            FieldResult(
                path,
                "partially_extracted",
                "rule:aggregate",
                errors=[{"loc": [m], "msg": "required child missing", "type": "missing"}
                        for m in missing],
            )
        ]  # fmt: skip
    return []


def _keys(path: str) -> list[str | int]:
    return [
        int(t[1:-1]) if t.startswith("[") else t
        for t in re.findall(r"[a-z][a-z0-9_]*|\[\d+\]", path)
    ]


def _output(results: list[FieldResult], statuses: tuple[str, ...]) -> dict[str, Any]:
    """Nested output of the values whose status is in ``statuses``, by path."""
    out: dict[str, Any] = {}
    for r in results:
        if r.status not in statuses or r.value is None:
            continue
        keys = _keys(r.path)
        node: Any = out
        for key, nxt in itertools.pairwise(keys):
            empty: Any = [] if isinstance(nxt, int) else {}
            if isinstance(key, int):
                node.extend({} for _ in range(key + 1 - len(node)))
                node = node[key]
            else:
                node = node.setdefault(key, empty)
        last = keys[-1]
        if isinstance(last, int):
            node.extend(None for _ in range(last + 1 - len(node)))
        node[last] = r.value
    return out


def _subtree(output: dict[str, Any], path: str) -> Any:
    node: Any = output
    for key in _keys(path):
        if isinstance(key, int):
            node = node[key] if isinstance(node, list) and key < len(node) else None
        else:
            node = node.get(key) if isinstance(node, dict) else None
        if node is None:
            return None
    return node


def extract_rule_based(definition: SchemaDefinition, blocks: list[SourceBlock]) -> dict[str, Any]:
    """FR-EXT-3 steps 2-6 for the rule-based provider. Returns fields, output and status."""
    all_labels = _labels(definition.fields)
    stop = {compare_form(lbl) for f in definition.fields if f.type != "array" for lbl in f.labels}
    return _finish(definition, _walk(definition.fields, "", blocks, all_labels, stop))


def _finish(definition: SchemaDefinition, results: list[FieldResult]) -> dict[str, Any]:
    """``validated_output`` holds only ``extracted`` values, and is set only when the compiled
    model (FR-EXT-2, the only gate) accepts it: so every required field is ``extracted``."""
    found = _output(results, ("extracted", "needs_review"))
    for r in results:
        if r.status == "partially_extracted":
            r.value = _subtree(found, r.path)  # the children that were found (M4-PLAN §5.3)
    output = _output(results, ("extracted",))
    try:
        compile_model(definition).model_validate(output)
        valid = True
    except ValidationError:
        valid = False
    return {
        "fields": [r.row() for r in results],
        "validated_output": output if valid else None,
        "validation_status": "valid" if valid else "partial",
    }


# --- model suggestions (M4-PLAN §5.4): the model only points; the document decides ---------

Suggestion = tuple[Any, str | None]  # (value, verbatim quote)


def _suggested(
    path: str, f: FieldDef, s: Suggestion | None, blocks: list[SourceBlock], method: str
) -> FieldResult:
    value, quote = s if s is not None else (None, None)
    if isinstance(value, str) and not value.strip():
        value = None
    if value is None and not (quote and quote.strip()):
        return FieldResult(path, "missing", method)  # a blank suggestion is no suggestion
    for block in blocks if quote else []:
        span = locate(quote or "", block.text)
        if span is not None:
            # Grounded: the value is read from the document span, as for a rule-based match.
            return decide(path, f, [Candidate(path, block, span[0], span[1], method)], method)
    # FR-EXT-5: no locatable quote, so at best needs_review, and never any evidence.
    raw = "" if value is None else str(value)
    try:
        typed = coerce(f, raw)
    except CoercionError as exc:
        errors = [{"loc": [], "msg": str(exc), "type": "coercion"}]
        return FieldResult(path, "invalid", method, raw_text=raw, errors=errors)
    errors = _check(f, typed)
    if errors:
        return FieldResult(path, "invalid", method, raw_text=raw, errors=errors)
    return FieldResult(
        path,
        "needs_review",
        method,
        value=typed,
        raw_text=raw,
        errors=[{"loc": [], "msg": "quote not found in the document", "type": "ungrounded"}],
    )


def _indexes(path: str, suggestions: dict[str, Suggestion]) -> list[int]:
    found = {int(m[1]) for p in suggestions if (m := re.match(re.escape(path) + r"\[(\d+)\]", p))}
    return sorted(found)


def _walk_suggested(
    fields: list[FieldDef],
    prefix: str,
    suggestions: dict[str, Suggestion],
    blocks: list[SourceBlock],
    method: str,
) -> list[FieldResult]:
    results: list[FieldResult] = []
    for f in fields:
        path = f"{prefix}{f.name}"
        if f.type == "object":
            inner = _walk_suggested(f.fields or [], f"{path}.", suggestions, blocks, method)
            results += inner + _aggregate(path, f, inner)
        elif f.type == "array":
            rows = _indexes(path, suggestions)
            for n, i in enumerate(rows):  # renumbered from 0: model indexes may have gaps
                if f.items == "object":
                    inner = _walk_suggested(
                        f.fields or [],
                        f"{path}[{n}].",
                        {k.replace(f"{path}[{i}].", f"{path}[{n}].", 1): v
                         for k, v in suggestions.items() if k.startswith(f"{path}[{i}].")},
                        blocks,
                        method,
                    )  # fmt: skip
                    results += inner + _aggregate(f"{path}[{n}]", f, inner)
                else:
                    item = suggestions.get(f"{path}[{i}]")
                    results.append(_suggested(f"{path}[{n}]", f, item, blocks, method))
            if not rows:
                results.append(FieldResult(path, "missing", method))
        else:
            results.append(_suggested(path, f, suggestions.get(path), blocks, method))
    return results


def extract_suggested(
    definition: SchemaDefinition,
    blocks: list[SourceBlock],
    suggestions: dict[str, Suggestion],
    method: str,
) -> dict[str, Any]:
    """FR-EXT-3 steps 4-6 for model suggestions: same coercion, validation and grounding."""
    return _finish(definition, _walk_suggested(definition.fields, "", suggestions, blocks, method))
