from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.config import Limits, Settings
from app.db import migrate
from app.db.session import database_url, make_engine
from app.main import create_app


@pytest.fixture
def settings(tmp_path: Path, request: pytest.FixtureRequest) -> Settings:
    """Indirect parametrisation passes Limits overrides: ``{"max_concurrent_uploads": 8}``."""
    overrides = getattr(request, "param", None)
    return Settings(  # type: ignore[call-arg]
        data_dir=tmp_path / "var",
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
        worker_enabled=False,  # worker tests opt in (tests/test_worker.py)
        limits=Limits(**overrides) if overrides else Limits(),
        _env_file=None,
    )


@pytest.fixture
def migrated(settings: Settings) -> Settings:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    migrate.upgrade(database_url(settings.data_dir))
    return settings


@pytest.fixture
def client(migrated: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(migrated), raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def session(migrated: Settings) -> Iterator[Session]:
    engine = make_engine(migrated.data_dir)
    with sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    engine.dispose()


@pytest.fixture(autouse=True)
def _temp_dir_left_clean(request: pytest.FixtureRequest) -> Iterator[None]:
    """PR 2.7: after every test that used an app data dir, ``var/tmp`` must be empty
    (upload staging files and job scratch dirs are always cleaned up). Tests that plant
    temp files on purpose opt out with ``@pytest.mark.leaves_tmp``."""
    if "settings" not in request.fixturenames or request.node.get_closest_marker("leaves_tmp"):
        yield
        return
    tmp = request.getfixturevalue("settings").data_dir / "tmp"  # captured before teardown
    yield
    if tmp.is_dir():
        assert sorted(p.name for p in tmp.iterdir()) == [], "temp files left in var/tmp"
