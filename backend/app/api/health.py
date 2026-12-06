from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app import __version__
from app.config import Settings
from app.ocr.tesseract import OcrProbe, probe

router = APIRouter(tags=["system"])


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    ocr: OcrProbe


@router.get("/health")
def health(request: Request) -> Health:
    settings: Settings = request.app.state.settings
    ocr = probe(settings.tesseract_cmd, settings.ocr_languages, settings.tessdata_prefix)
    return Health(
        status="ok" if ocr.status == "available" else "degraded",
        version=__version__,
        ocr=ocr,
    )
