from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.config import Settings
from app.db.migrate import current_revision, head_revision
from app.db.session import database_url
from app.extraction import ollama
from app.ocr.tesseract import OcrProbe, probe

router = APIRouter(tags=["system"])


class DatabaseHealth(BaseModel):
    status: Literal["ok", "error"]
    revision: str | None = None
    head: str | None = None


class LlmHealth(BaseModel):
    enabled: bool
    reachable: bool | None = Field(description="null when the provider is disabled.")
    model: str | None


class Health(BaseModel):
    status: Literal["ok", "degraded", "error"]
    version: str
    database: DatabaseHealth
    ocr: OcrProbe
    llm: LlmHealth


def _database_health(engine: Engine, settings: Settings) -> DatabaseHealth:
    head = head_revision(database_url(settings.data_dir))
    try:
        revision = current_revision(engine)
    except SQLAlchemyError:
        return DatabaseHealth(status="error", head=head)
    return DatabaseHealth(
        status="ok" if revision == head else "error", revision=revision, head=head
    )


@router.get("/health")
def health(request: Request, response: Response) -> Health:
    """Readiness. Degraded = works without OCR, or the enabled LLM is unreachable;
    error = database unusable (503)."""
    settings: Settings = request.app.state.settings
    database = _database_health(request.app.state.engine, settings)
    ocr = probe(settings.tesseract_cmd, settings.ocr_languages, settings.tessdata_prefix)
    enabled = settings.llm_provider == "ollama"
    llm = LlmHealth(
        enabled=enabled,
        reachable=ollama.reachable(settings.ollama_url, settings.ollama_model) if enabled else None,
        model=settings.ollama_model if enabled else None,
    )
    status: Literal["ok", "degraded", "error"] = "ok"
    if database.status == "error":
        status = "error"
        response.status_code = 503
    elif ocr.status != "available" or llm.reachable is False:
        status = "degraded"
    return Health(status=status, version=__version__, database=database, ocr=ocr, llm=llm)
