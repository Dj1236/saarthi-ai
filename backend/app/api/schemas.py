from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.services import schemas as svc

router = APIRouter(prefix="/extraction-schemas", tags=["extraction-schemas"])
SessionDep = Annotated[Session, Depends(get_session)]
# The body is validated in the service, so failures carry the stable code invalid_schema
# (SPEC §7); the OpenAPI document still names its shape.
DefinitionBody = Annotated[
    Any, Body(json_schema_extra={"$ref": "#/components/schemas/SchemaDefinition"})
]


@router.get("")
def list_schemas(session: SessionDep) -> list[svc.SchemaOut]:
    return svc.list_schemas(session)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_schema(
    session: SessionDep,
    definition: DefinitionBody,
) -> svc.SchemaOut:
    return svc.create_schema(session, definition)


@router.get("/{schema_id}")
def get_schema(schema_id: str, session: SessionDep) -> svc.SchemaOut:
    return svc.get_schema(session, schema_id)
