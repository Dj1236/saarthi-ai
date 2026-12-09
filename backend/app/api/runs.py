from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import get_session
from app.entities.patterns import TYPES
from app.services import runs as svc

router = APIRouter(tags=["runs"])
SessionDep = Annotated[Session, Depends(get_session)]


def _wake(request: Request) -> None:
    request.app.state.worker.wake()


@router.get("/runs/{run_id}")
def get_run(run_id: str, session: SessionDep) -> svc.RunOut:
    return svc.get_run(session, run_id)


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_run(run_id: str, session: SessionDep) -> svc.RunOut:
    return svc.cancel_run(session, run_id)


@router.post("/versions/{version_id}/runs", status_code=status.HTTP_202_ACCEPTED)
def reprocess(version_id: str, request: Request, session: SessionDep) -> svc.RunOut:
    settings: Settings = request.app.state.settings
    run = svc.reprocess(session, settings, version_id)
    _wake(request)
    return run


@router.get("/documents/{document_id}/runs")
def list_runs(document_id: str, session: SessionDep) -> list[svc.RunOut]:
    return svc.list_runs(session, document_id)


@router.get("/runs/{run_id}/pages")
def list_pages(run_id: str, request: Request, session: SessionDep) -> list[svc.PageOut]:
    return svc.list_pages(session, request.app.state.settings, run_id)


@router.get("/runs/{run_id}/pages/{page_number}")
def get_page(
    run_id: str, page_number: Annotated[int, Path(ge=1)], request: Request, session: SessionDep
) -> svc.PageDetail:
    return svc.get_page(session, request.app.state.settings, run_id, page_number)


@router.get("/runs/{run_id}/pages/{page_number}/image", response_class=FileResponse)
def page_image(
    run_id: str, page_number: Annotated[int, Path(ge=1)], request: Request, session: SessionDep
) -> FileResponse:
    """A PNG rendered in the worker child (D5); the API never parses documents."""
    path = svc.page_image(session, request.app.state.settings, run_id, page_number)
    return FileResponse(path, media_type="image/png")


EntityType = Literal[TYPES]  # type: ignore[valid-type]


@router.get("/runs/{run_id}/entities")
def list_entities(
    run_id: str,
    session: SessionDep,
    type: Annotated[EntityType | None, Query()] = None,
    reveal: bool = False,
) -> list[svc.EntityOut]:
    """Sensitive values (Aadhaar-like, PAN, phone) are masked unless ``reveal=true``."""
    return svc.list_entities(session, run_id, type, reveal)
