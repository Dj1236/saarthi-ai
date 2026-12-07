from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import get_session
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
