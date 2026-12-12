from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.services import search as svc

router = APIRouter(tags=["search"])
SessionDep = Annotated[Session, Depends(get_session)]


@router.get("/search")
def search(
    request: Request,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    k: Annotated[int, Query(ge=1, le=50)] = 10,
    document_id: Annotated[list[str] | None, Query(max_length=50)] = None,
    language: Annotated[str | None, Query(pattern="^(en|hi|gu|mr|ne)$")] = None,
    mode: svc.Mode = "lexical",
) -> svc.SearchResult:
    """Passages from each document's indexed run. Zero results is 200 with a ``reason``."""
    return svc.search(session, request.app.state.settings, q, k, document_id, language, mode)
