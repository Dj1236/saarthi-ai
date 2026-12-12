from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.services import qa as svc

router = APIRouter(tags=["questions"])
SessionDep = Annotated[Session, Depends(get_session)]


@router.post("/questions", status_code=status.HTTP_202_ACCEPTED)
def ask(body: svc.QuestionIn, request: Request, session: SessionDep) -> svc.QaOut:
    """Queue a question. Poll ``GET /questions/{id}`` until the status is terminal."""
    out = svc.create(session, body)
    request.app.state.worker.wake()
    return out


@router.get("/questions/{qa_id}")
def get_question(qa_id: str, session: SessionDep) -> svc.QaOut:
    """Only code-validated citations are returned; claims without one are listed apart."""
    return svc.get(session, qa_id)
