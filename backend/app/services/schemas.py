"""Extraction-schema use cases: list, read, create (SPEC FR-EXT-1; schemas are immutable)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import ExtractionSchema
from app.errors import AppError
from app.extraction.schema import MAX_DEFINITION_BYTES, SchemaDefinition, errors_of


class SchemaOut(BaseModel):
    id: str
    name: str
    version: int
    document_type: str
    definition: SchemaDefinition
    created_at: datetime


def _out(row: ExtractionSchema) -> SchemaOut:
    return SchemaOut(
        id=row.id,
        name=row.name,
        version=row.version,
        document_type=row.document_type,
        definition=SchemaDefinition.model_validate(row.definition),
        created_at=row.created_at,
    )


def list_schemas(session: Session) -> list[SchemaOut]:
    rows = session.scalars(
        select(ExtractionSchema).order_by(ExtractionSchema.name, ExtractionSchema.version)
    )
    return [_out(r) for r in rows]


def get_schema(session: Session, schema_id: str) -> SchemaOut:
    row = session.get(ExtractionSchema, schema_id)
    if row is None:
        raise AppError("not_found", "Schema not found.", 404)
    return _out(row)


def _invalid(errors: list[dict[str, Any]]) -> AppError:
    return AppError("invalid_schema", "The schema definition is invalid.", 422, {"errors": errors})


def create_schema(session: Session, payload: Any) -> SchemaOut:
    size = len(json.dumps(payload, ensure_ascii=False).encode())
    if size > MAX_DEFINITION_BYTES:
        msg = f"definition is larger than {MAX_DEFINITION_BYTES} bytes"
        raise _invalid([{"loc": [], "msg": msg, "type": "too_large"}])
    try:
        definition = SchemaDefinition.model_validate(payload)
    except ValidationError as exc:
        raise _invalid(errors_of(exc)) from None
    row = ExtractionSchema(
        name=definition.name,
        version=definition.version,
        document_type=definition.document_type,
        definition=definition.stored(),
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise AppError(
            "conflict",
            "A schema with this name and version already exists; publish a new version.",
            409,
        ) from None
    return _out(row)
