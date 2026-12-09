"""Extraction schema definitions: validation and compilation (SPEC FR-EXT-1, FR-EXT-2).

A definition is JSON. ``SchemaDefinition`` validates it before it is stored, and
``compile_model`` turns it into a Pydantic model, the only gate that marks output valid.

User ``pattern`` strings are compiled by pydantic-core's Rust regex engine. It has no
backtracking, look-around or back-references, so a pattern cannot cause catastrophic
backtracking (SECURITY T12). A pattern the engine rejects is an invalid definition.
"""

from __future__ import annotations

import datetime as dt
import unicodedata
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    create_model,
    field_validator,
    model_validator,
)

FieldType = Literal["string", "number", "integer", "date", "boolean", "enum", "object", "array"]
ItemType = Literal["string", "number", "integer", "date", "boolean", "object"]

MAX_FIELDS = 100  # every field at every depth
MAX_DEPTH = 3  # nesting levels of object / array-of-object fields
MAX_ARRAY_ITEMS = 200
MAX_DEFINITION_BYTES = 64 * 1024
MAX_PATTERN_CHARS = 200

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
EnumValue = Annotated[str, StringConstraints(min_length=1, max_length=100)]

_SCALARS: dict[str, Any] = {
    "string": str,
    "number": float,  # shortcut: binary float; switch to Decimal if money needs > 2 dp exactness
    "integer": int,
    "date": dt.date,
    "boolean": bool,
}


def _no_controls(value: str) -> str:
    if any(unicodedata.category(c) == "Cc" for c in value):
        raise ValueError("must not contain control characters")
    return value


class FieldDef(BaseModel):
    """One field. ``labels`` are the anchor phrases the rule-based provider looks for."""

    model_config = ConfigDict(extra="forbid")

    name: Identifier
    type: FieldType
    required: bool = False
    description: str = Field(default="", max_length=500)
    labels: list[Label] = Field(default_factory=list, max_length=20)
    pattern: str | None = Field(default=None, min_length=1, max_length=MAX_PATTERN_CHARS)
    values: list[EnumValue] | None = Field(default=None, min_length=1, max_length=50)
    items: ItemType | None = None
    fields: list[FieldDef] | None = Field(default=None, min_length=1)
    sensitive: bool = False

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return _no_controls(value)

    @field_validator("labels")
    @classmethod
    def _labels(cls, labels: list[str]) -> list[str]:
        for label in labels:
            _no_controls(label)
        if len({label.casefold() for label in labels}) != len(labels):
            raise ValueError("labels must be unique")
        return labels

    @field_validator("values")
    @classmethod
    def _values(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and len(set(values)) != len(values):
            raise ValueError("enum values must be unique")
        return values

    @model_validator(mode="after")
    def _shape(self) -> FieldDef:
        has_children = self.type == "object" or (self.type == "array" and self.items == "object")
        if (self.type == "enum") != (self.values is not None):
            raise ValueError("'values' is required for enum fields and allowed only on them")
        if (self.type == "array") != (self.items is not None):
            raise ValueError("'items' is required for array fields and allowed only on them")
        if has_children != (self.fields is not None):
            raise ValueError(
                "'fields' is required for object and array-of-object fields"
                " and allowed only on them"
            )
        if self.pattern is not None:
            if not (self.type == "string" or (self.type == "array" and self.items == "string")):
                raise ValueError("'pattern' is allowed only on string fields")
            _check_pattern(self.pattern)
        if not has_children and not self.labels:
            raise ValueError("a value field needs at least one label")
        if self.fields is not None:
            _unique_names(self.fields)
        return self


class SchemaDefinition(BaseModel):
    """A whole schema, stored immutably under ``(name, version)``."""

    model_config = ConfigDict(extra="forbid")

    name: Identifier
    version: int = Field(ge=1, le=1_000_000)
    document_type: Identifier
    description: str = Field(default="", max_length=1000)
    fields: list[FieldDef] = Field(min_length=1)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return _no_controls(value)

    @model_validator(mode="after")
    def _limits(self) -> SchemaDefinition:
        _unique_names(self.fields)
        count, depth = _measure(self.fields)
        if count > MAX_FIELDS:
            raise ValueError(f"a schema may have at most {MAX_FIELDS} fields in total")
        if depth > MAX_DEPTH:
            raise ValueError(f"fields may be nested at most {MAX_DEPTH} levels deep")
        return self

    def stored(self) -> dict[str, Any]:
        """The compact form written to ``extraction_schemas.definition``."""
        return self.model_dump(mode="json", exclude_defaults=True)


def _unique_names(fields: list[FieldDef]) -> None:
    names = [f.name for f in fields]
    if len(set(names)) != len(names):
        raise ValueError("field names must be unique among siblings")


def _measure(fields: list[FieldDef], depth: int = 1) -> tuple[int, int]:
    count, deepest = 0, depth
    for f in fields:
        count += 1
        if f.fields is not None:
            sub_count, sub_depth = _measure(f.fields, depth + 1)
            count += sub_count
            deepest = max(deepest, sub_depth)
    return count, deepest


def _check_pattern(pattern: str) -> None:
    try:
        create_model("PatternCheck", v=(Annotated[str, StringConstraints(pattern=pattern)], ...))
    except Exception as exc:  # pydantic-core raises SchemaError for an unsupported regex
        raise ValueError(
            "pattern is not a valid regular expression (look-around and back-references"
            " are not supported)"
        ) from exc


def _annotation(f: FieldDef, path: str) -> Any:
    # FieldDef._shape guarantees values / fields / items are set for these types.
    if f.type == "enum":
        return Literal[tuple(f.values or ())]
    if f.type == "object":
        return _model(f.fields or [], path)
    if f.type == "array":
        item: Any = (
            _model(f.fields or [], path)
            if f.items == "object"
            else _scalar(f.items or "string", f.pattern)
        )
        return Annotated[list[item], Field(max_length=MAX_ARRAY_ITEMS)]
    return _scalar(f.type, f.pattern)


def field_annotation(f: FieldDef, *, scalar: bool = False) -> Any:
    """The compiled type of one field; ``scalar`` gives an array's item type instead."""
    if scalar and f.type == "array" and f.items != "object":
        return _scalar(f.items or "string", f.pattern)
    return _annotation(f, f.name)


def _scalar(kind: str, pattern: str | None) -> Any:
    if pattern is not None:
        return Annotated[str, StringConstraints(pattern=pattern)]
    return _SCALARS[kind]


def _model(fields: list[FieldDef], path: str) -> type[BaseModel]:
    spec: dict[str, Any] = {}
    for f in fields:
        annotation = _annotation(f, f"{path}_{f.name}")
        spec[f.name] = (annotation, ...) if f.required else (annotation | None, None)
    return create_model(path, __config__=ConfigDict(extra="forbid", strict=False), **spec)


def compile_model(definition: SchemaDefinition) -> type[BaseModel]:
    """FR-EXT-2: the runtime model that decides whether extracted output is valid."""
    return _model(definition.fields, f"Extracted_{definition.name}_v{definition.version}")


def errors_of(exc: ValidationError) -> list[dict[str, Any]]:
    """Field-level errors without pydantic's input echo (it may hold user content)."""
    return [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
