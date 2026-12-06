from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import sessionmaker

from app import __version__
from app.api import health, stats
from app.config import Settings
from app.db.migrate import current_revision, head_revision
from app.db.session import database_url, make_engine
from app.errors import register_error_handlers
from app.logging import configure_logging
from app.middleware import RequestContextMiddleware


class SchemaNotMigratedError(RuntimeError):
    pass


def create_app(settings: Settings | None = None) -> FastAPI:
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
        app.state.engine = engine
        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
        yield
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
        allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    # Added last so it is outermost: wraps CORS and every handler.
    app.add_middleware(RequestContextMiddleware, allowed_hosts=settings.allowed_hosts)
    app.include_router(health.router, prefix="/api")
    app.include_router(stats.router, prefix="/api")
    return app
