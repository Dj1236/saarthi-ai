from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.services.stats import Stats, compute_stats

router = APIRouter(tags=["system"])


@router.get("/stats")
def stats(session: Annotated[Session, Depends(get_session)]) -> Stats:
    return compute_stats(session)
