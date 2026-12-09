from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.services import extractions as svc

router = APIRouter(tags=["extractions"])
SessionDep = Annotated[Session, Depends(get_session)]


@router.post("/runs/{run_id}/extractions", status_code=status.HTTP_202_ACCEPTED)
def start_extraction(
    run_id: str, body: svc.ExtractionRequest, request: Request, session: SessionDep
) -> svc.ExtractionRunOut:
    """409 ``run_not_ready`` unless the run is completed or partially completed; 409
    ``provider_unavailable`` for ``ollama`` unless the server enables it."""
    out = svc.start_extraction(session, request.app.state.settings, run_id, body)
    request.app.state.worker.wake()
    return out


@router.get("/runs/{run_id}/extractions")
def list_extractions(run_id: str, session: SessionDep) -> list[svc.ExtractionRunOut]:
    return svc.list_extractions(session, run_id)


@router.get("/extractions/{extraction_id}")
def get_extraction(
    extraction_id: str, session: SessionDep, reveal: bool = False
) -> svc.ExtractionDetail:
    """Fields of a schema marked ``sensitive`` are masked unless ``reveal=true``."""
    return svc.get_extraction(session, extraction_id, reveal)


@router.patch("/extractions/{extraction_id}/fields/{field_id}")
def review_field(
    extraction_id: str,
    field_id: str,
    body: svc.ReviewRequest,
    session: SessionDep,
    reveal: bool = False,
) -> svc.FieldOut:
    """Sets ``review_status`` only. ``accepted`` is refused (409) for a field with no evidence."""
    return svc.review_field(session, extraction_id, field_id, body, reveal)
