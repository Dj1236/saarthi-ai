from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def database_url(data_dir: Path) -> str:
    return f"sqlite:///{data_dir / 'saarthi.sqlite3'}"


def make_engine(data_dir: Path) -> Engine:
    # Owner-only: the data dir holds uploaded documents and extracted personal data.
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    # hide_parameters: SQL errors would otherwise log filenames and other user values.
    engine = create_engine(database_url(data_dir), hide_parameters=True)

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn: Any, _: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    return engine


def get_session(request: Request) -> Iterator[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        yield session
