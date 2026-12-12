from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import get_session
from app.enums import RunStatus
from app.services import deletion, index
from app.services import documents as svc

router = APIRouter(prefix="/documents", tags=["documents"])
SessionDep = Annotated[Session, Depends(get_session)]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(_settings)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Duplicate: identical bytes already stored"}},
)
def upload_document(
    file: Annotated[UploadFile, File()],
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
) -> svc.UploadResult:
    result = svc.ingest(session, settings, file.file, file.filename, file.content_type)
    request.app.state.worker.wake()
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    return result


@router.get("")
def list_documents(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    type: Annotated[str | None, Query(pattern="^(pdf|docx|txt|png|jpg|jpeg)$")] = None,
    status: RunStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    language: Annotated[
        str | None,
        Query(
            pattern="^(en|hi|gu|mr|ne|und)$",
            description="Primary language of the document's latest run (M3 rule).",
        ),
    ] = None,
    inferred_language: Annotated[
        str | None,
        Query(
            pattern="^(en|hi|gu|mr|ne|und)$",
            description="Inferred language of the document's latest run (rule"
            " saarthi-lang-agg/1, docs/M4-PLAN.md §8). Runs from before M4 never match.",
        ),
    ] = None,
) -> svc.DocumentPage:
    return svc.list_documents(
        session,
        q=q,
        file_type=type,
        status=status,
        limit=limit,
        cursor=cursor,
        language=language,
        inferred_language=inferred_language,
    )


@router.get("/{document_id}")
def get_document(document_id: str, session: SessionDep) -> svc.DocumentOut:
    return svc.get_document(session, document_id)


@router.post("/{document_id}/versions", status_code=status.HTTP_201_CREATED)
def upload_version(
    document_id: str,
    file: Annotated[UploadFile, File()],
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
) -> svc.UploadResult:
    result = svc.ingest(
        session, settings, file.file, file.filename, file.content_type, document_id=document_id
    )
    request.app.state.worker.wake()
    return result


@router.get("/{document_id}/file", response_class=FileResponse)
def download_original(
    document_id: str,
    session: SessionDep,
    settings: SettingsDep,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> FileResponse:
    path, found = svc.original_file(session, settings, document_id, version)
    return FileResponse(
        path,
        media_type=found.detected_mime,
        filename=found.original_filename,
        content_disposition_type="attachment",
    )


@router.delete("/{document_id}")
def delete_document(
    document_id: str, session: SessionDep, settings: SettingsDep
) -> deletion.DeleteResult:
    """Permanent: rows, index, stored file and previews. 409 while a job for it is running."""
    return deletion.delete_document(session, settings, document_id)


@router.get("/{document_id}/index")
def get_index_status(document_id: str, session: SessionDep) -> index.IndexStatus:
    return index.status(session, document_id)


@router.post("/{document_id}/index")
def rebuild_index(document_id: str, session: SessionDep) -> index.IndexStatus:
    """Rebuild the document's chunks from its latest completed run."""
    return index.reindex(session, document_id)
