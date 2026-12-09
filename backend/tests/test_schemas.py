"""M4 PR 4.1: extraction schema definitions, the compiler and the schema endpoints
(SPEC FR-EXT-1, FR-EXT-2, AC-4.1; docs/M4-PLAN.md §5.2; SECURITY T12, T24)."""

from __future__ import annotations

import copy
import datetime as dt
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from app.config import Settings
from app.db import migrate
from app.db.session import database_url
from app.extraction.schema import (
    MAX_DEFINITION_BYTES,
    SchemaDefinition,
    compile_model,
)

VERSIONS = Path(__file__).parents[1] / "app" / "db" / "migrations" / "versions"
SEED_REVISION = "5c1e7a9d2b40"
PRE_SEED_REVISION = "1affbef3300b"

# AC-4.1: nested object, array, enum, date, number and optional fields in one schema.
FULL: dict[str, Any] = {
    "name": "purchase_order",
    "version": 1,
    "document_type": "purchase_order",
    "description": "AC-4.1 test schema",
    "fields": [
        {"name": "po_number", "type": "string", "required": True, "labels": ["PO No"],
         "pattern": "^PO-[0-9]{4}$"},
        {"name": "po_date", "type": "date", "required": True, "labels": ["Date", "दिनांक"]},
        {"name": "total", "type": "number", "required": True, "labels": ["Total", "કુલ"]},
        {"name": "item_count", "type": "integer", "labels": ["Items"]},
        {"name": "paid", "type": "boolean", "labels": ["Paid"]},
        {"name": "currency", "type": "enum", "values": ["INR", "USD"], "labels": ["Currency"]},
        {"name": "vendor", "type": "object", "required": True, "fields": [
            {"name": "name", "type": "string", "required": True, "labels": ["Vendor"]},
            {"name": "address", "type": "object", "fields": [
                {"name": "city", "type": "string", "labels": ["City"]},
            ]},
        ]},
        {"name": "lines", "type": "array", "items": "object", "fields": [
            {"name": "item", "type": "string", "required": True, "labels": ["Item"]},
            {"name": "amount", "type": "number", "required": True, "labels": ["Amount"]},
        ]},
        {"name": "tags", "type": "array", "items": "string", "labels": ["Tags"]},
    ],
}  # fmt: skip


def _with_field(field: dict[str, Any]) -> dict[str, Any]:
    return {"name": "s", "version": 1, "document_type": "t", "fields": [field]}


def _errors(payload: Any) -> list[dict[str, Any]]:
    with pytest.raises(ValidationError) as info:
        SchemaDefinition.model_validate(payload)
    return info.value.errors()  # type: ignore[return-value]


# --- definition validation ----------------------------------------------------------------


def test_full_schema_is_valid_and_round_trips_through_storage() -> None:
    definition = SchemaDefinition.model_validate(FULL)
    assert SchemaDefinition.model_validate(definition.stored()) == definition


INVALID_FIELDS: dict[str, dict[str, Any]] = {
    "unknown_type": {"name": "a", "type": "money", "labels": ["A"]},
    "bad_name": {"name": "Total Amount", "type": "string", "labels": ["A"]},
    "extra_key": {"name": "a", "type": "string", "labels": ["A"], "default": "x"},
    "no_labels": {"name": "a", "type": "string"},
    "empty_label": {"name": "a", "type": "string", "labels": ["  "]},
    "duplicate_labels": {"name": "a", "type": "string", "labels": ["Total", "total"]},
    "control_in_label": {"name": "a", "type": "string", "labels": ["To\x00tal"]},
    "enum_without_values": {"name": "a", "type": "enum", "labels": ["A"]},
    "values_on_string": {"name": "a", "type": "string", "labels": ["A"], "values": ["x"]},
    "duplicate_enum_values": {"name": "a", "type": "enum", "labels": ["A"], "values": ["x", "x"]},
    "array_without_items": {"name": "a", "type": "array", "labels": ["A"]},
    "nested_array": {"name": "a", "type": "array", "items": "array", "labels": ["A"]},
    "object_without_fields": {"name": "a", "type": "object"},
    "fields_on_string": {"name": "a", "type": "string", "labels": ["A"],
                         "fields": [{"name": "b", "type": "string", "labels": ["B"]}]},
    "pattern_on_number": {"name": "a", "type": "number", "labels": ["A"], "pattern": "^1$"},
    "pattern_too_long": {"name": "a", "type": "string", "labels": ["A"], "pattern": "a" * 201},
    "pattern_unbalanced": {"name": "a", "type": "string", "labels": ["A"], "pattern": "(a"},
    "pattern_lookahead": {"name": "a", "type": "string", "labels": ["A"], "pattern": "(?=a)a"},
    "pattern_backreference": {"name": "a", "type": "string", "labels": ["A"],
                              "pattern": "(a)\\1"},
    "duplicate_child_names": {"name": "a", "type": "object", "fields": [
        {"name": "b", "type": "string", "labels": ["B"]},
        {"name": "b", "type": "string", "labels": ["C"]},
    ]},
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(INVALID_FIELDS))
def test_invalid_field_is_rejected_with_a_location(case: str) -> None:
    errors = _errors(_with_field(INVALID_FIELDS[case]))
    assert errors
    assert all(e["loc"][:2] == ("fields", 0) for e in errors), errors


def test_schema_level_rules() -> None:
    assert _errors({**FULL, "version": 0})[0]["loc"] == ("version",)
    assert _errors({**FULL, "fields": []})[0]["loc"] == ("fields",)
    twice = {**FULL, "fields": [FULL["fields"][0], FULL["fields"][0]]}
    assert "unique" in _errors(twice)[0]["msg"]


def test_field_count_and_depth_limits() -> None:
    many = [{"name": f"f{i}", "type": "string", "labels": ["L"]} for i in range(101)]
    assert "at most 100" in _errors({**FULL, "fields": many})[0]["msg"]
    exactly = {**FULL, "fields": many[:100]}
    SchemaDefinition.model_validate(exactly)

    leaf = {"name": "leaf", "type": "string", "labels": ["L"]}
    deep = leaf
    for i in range(3):
        deep = {"name": f"o{i}", "type": "object", "fields": [deep]}
    assert "3 levels" in _errors({**FULL, "fields": [deep]})[0]["msg"]
    SchemaDefinition.model_validate({**FULL, "fields": [deep["fields"][0]]})  # 3 levels: fine


# --- the compiled model (FR-EXT-2) -------------------------------------------------------------

GOOD_OUTPUT: dict[str, Any] = {
    "po_number": "PO-0042",
    "po_date": "2026-03-01",
    "total": "1250.50",
    "currency": "INR",
    "vendor": {"name": "Asha Traders", "address": {"city": "Surat"}},
    "lines": [{"item": "Paper", "amount": 1250.5}],
    "tags": ["urgent"],
}


def test_compiled_model_accepts_valid_output_and_types_it() -> None:
    model = compile_model(SchemaDefinition.model_validate(FULL))
    out = model.model_validate(GOOD_OUTPUT)
    assert out.po_date == dt.date(2026, 3, 1)  # type: ignore[attr-defined]
    assert out.total == 1250.5  # type: ignore[attr-defined]
    assert out.paid is None  # type: ignore[attr-defined]  # optional and absent


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"po_number": "PO-42"}, ("po_number",)),  # pattern
        ({"po_date": "31/31/2026"}, ("po_date",)),  # not a date
        ({"total": "a lot"}, ("total",)),  # not a number
        ({"currency": "EUR"}, ("currency",)),  # not in the enum
        ({"vendor": {"address": {}}}, ("vendor", "name")),  # nested required child missing
        ({"lines": [{"item": "x"}]}, ("lines", 0, "amount")),
        ({"unknown": 1}, ("unknown",)),  # extra keys are invalid
    ],
)
def test_compiled_model_rejects_invalid_output(
    change: dict[str, Any], loc: tuple[Any, ...]
) -> None:
    model = compile_model(SchemaDefinition.model_validate(FULL))
    with pytest.raises(ValidationError) as info:
        model.model_validate({**GOOD_OUTPUT, **change})
    assert loc in [e["loc"] for e in info.value.errors()]


def test_required_top_level_field_is_required() -> None:
    model = compile_model(SchemaDefinition.model_validate(FULL))
    partial = {k: v for k, v in GOOD_OUTPUT.items() if k != "total"}
    with pytest.raises(ValidationError):
        model.model_validate(partial)


def test_array_item_limit() -> None:
    model = compile_model(SchemaDefinition.model_validate(FULL))
    with pytest.raises(ValidationError):
        model.model_validate({**GOOD_OUTPUT, "tags": ["t"] * 201})


def test_pathological_pattern_input_is_linear() -> None:
    """T12: the classic catastrophic pattern runs in linear time on the Rust engine."""
    definition = SchemaDefinition.model_validate(
        _with_field({"name": "a", "type": "string", "labels": ["A"], "pattern": "^(a+)+$"})
    )
    model = compile_model(definition)
    with pytest.raises(ValidationError):
        model.model_validate({"a": "a" * 50_000 + "!"})


# --- endpoints ------------------------------------------------------------------------------------


def test_create_list_and_get(client: TestClient) -> None:
    r = client.post("/api/extraction-schemas", json=FULL)
    assert r.status_code == 201, r.text
    created = r.json()
    assert (created["name"], created["version"]) == ("purchase_order", 1)
    assert created["definition"]["fields"][6]["fields"][1]["fields"][0]["name"] == "city"

    got = client.get(f"/api/extraction-schemas/{created['id']}")
    assert got.status_code == 200
    assert got.json() == created

    names = [(s["name"], s["version"]) for s in client.get("/api/extraction-schemas").json()]
    assert ("purchase_order", 1) in names


def test_duplicate_version_conflicts_and_new_version_is_a_new_row(client: TestClient) -> None:
    assert client.post("/api/extraction-schemas", json=FULL).status_code == 201
    changed = copy.deepcopy(FULL)
    changed["description"] = "edited"
    r = client.post("/api/extraction-schemas", json=changed)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "conflict"
    assert client.post("/api/extraction-schemas", json={**changed, "version": 2}).status_code == 201


def test_invalid_definition_returns_field_level_errors_without_echo(client: TestClient) -> None:
    secret = "UNIQUE-SECRET-VALUE"
    bad = _with_field({"name": "a", "type": "enum", "labels": [secret]})
    r = client.post("/api/extraction-schemas", json=bad)
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "invalid_schema"
    assert body["details"]["errors"][0]["loc"] == ["fields", 0]
    assert secret not in r.text


def test_non_object_and_oversized_definitions(client: TestClient) -> None:
    r = client.post("/api/extraction-schemas", json=[1, 2])
    assert r.json()["error"]["code"] == "invalid_schema"
    huge = {**FULL, "description": "x" * MAX_DEFINITION_BYTES}
    r = client.post("/api/extraction-schemas", json=huge)
    assert r.status_code == 422
    assert r.json()["error"]["details"]["errors"][0]["type"] == "too_large"


def test_unknown_schema_is_404(client: TestClient) -> None:
    r = client.get("/api/extraction-schemas/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_schemas_are_immutable(client: TestClient, method: str) -> None:
    sid = client.get("/api/extraction-schemas").json()[0]["id"]
    r = client.request(method.upper(), f"/api/extraction-schemas/{sid}", json=FULL)
    assert r.status_code == 405


# --- seeds ---------------------------------------------------------------------------------------


def _seed_module() -> Any:
    [path] = VERSIONS.glob(f"*_{SEED_REVISION}_*.py")
    spec = importlib.util.spec_from_file_location("seed_schemas", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seed_definitions_are_valid_and_stored_in_compact_form() -> None:
    seeds = _seed_module().SEEDS
    assert {d["name"] for d in seeds.values()} == {"invoice", "letter", "form"}
    for definition in seeds.values():
        parsed = SchemaDefinition.model_validate(definition)
        assert parsed.stored() == definition
        compile_model(parsed)


def test_seeds_are_served(client: TestClient) -> None:
    schemas = {s["name"]: s for s in client.get("/api/extraction-schemas").json()}
    assert {"invoice", "letter", "form"} <= set(schemas)
    form = schemas["form"]["definition"]["fields"]
    assert {f["name"] for f in form if f["sensitive"]} == {"phone", "id_number"}


def test_seed_migration_down_and_up(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True)
    url = database_url(settings.data_dir)
    migrate.upgrade(url)
    engine = create_engine(url)

    def names() -> list[str]:
        with engine.connect() as conn:
            q = "SELECT name FROM extraction_schemas ORDER BY name"
            return [r[0] for r in conn.execute(text(q))]

    assert names() == ["form", "invoice", "letter"]
    migrate.downgrade(url, PRE_SEED_REVISION)
    assert names() == []
    migrate.upgrade(url)
    assert names() == ["form", "invoice", "letter"]
    engine.dispose()
