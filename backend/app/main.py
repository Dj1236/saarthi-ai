from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import sessionmaker

from app import __version__
from app.api import documents, extractions, health, questions, runs, schemas, search, stats
from app.config import Settings
from app.db.migrate import current_revision, head_revision
from app.db.session import database_url, make_engine
from app.errors import register_error_handlers
from app.logging import configure_logging
from app.middleware import RequestContextMiddleware
from app.orchestration.worker import DEFAULT_EXTRACTOR, DEFAULT_PIPELINE, Worker
from app.services.index import index_pending
from app.services.maintenance import reconcile_orphans
from app.storage.objects import ObjectStore

# Multipart framing overhead allowed on top of the file-size limit.
MULTIPART_OVERHEAD = 64 * 1024


class SchemaNotMigratedError(RuntimeError):
    pass


def create_app(
    settings: Settings | None = None,
    *,
    pipeline: str = DEFAULT_PIPELINE,
    extractor: str = DEFAULT_EXTRACTOR,
) -> FastAPI:
    """``pipeline`` and ``extractor`` are the child's entry points (``module:function``);
    tests inject fakes."""
    settings = settings or Settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.data_dir)
        current = current_revision(engine)
        head = head_revision(database_url(settings.data_dir))
        if current != head:
            engine.dispose()
            # Refuse to run on a stale schema: Alembic is the only schema owner.
            raise SchemaNotMigratedError(
                f"Database schema is at {current!r}, expected {head!r}. "
                "Run: uv run alembic upgrade head"
            )
        ObjectStore(settings.data_dir).sweep_tmp()
        app.state.engine = engine
        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
        reconcile_orphans(app.state.session_factory, settings)
        index_pending(app.state.session_factory)  # documents processed before M5
        worker = Worker(app.state.session_factory, settings, pipeline=pipeline, extractor=extractor)
        app.state.worker = worker
        if settings.worker_enabled:
            worker.start()
        try:
            yield
        finally:
            worker.stop()  # kills running children; their runs go back to the queue
            engine.dispose()

    app = FastAPI(
        title="Saarthi AI",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    register_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    # Added last so it is outermost: wraps CORS and every handler.
    app.add_middleware(
        RequestContextMiddleware,
        allowed_hosts=settings.allowed_hosts,
        max_body_bytes=settings.limits.max_upload_bytes + MULTIPART_OVERHEAD,
        allowed_origins=settings.cors_origins,
        max_concurrent_uploads=settings.limits.max_concurrent_uploads,
    )
    app.include_router(health.router, prefix="/api")
    app.include_router(stats.router, prefix="/api")
    app.include_router(documents.router, prefix="/api")
    app.include_router(runs.router, prefix="/api")
    app.include_router(schemas.router, prefix="/api")
    app.include_router(extractions.router, prefix="/api")
    app.include_router(search.router, prefix="/api")
    app.include_router(questions.router, prefix="/api")
    return app
