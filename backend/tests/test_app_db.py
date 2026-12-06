from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings
from app.enums import RunStatus
from app.main import SchemaNotMigratedError, create_app
from tests.factories import add_document, add_run


def test_startup_refuses_unmigrated_database(settings: Settings) -> None:
    with pytest.raises(SchemaNotMigratedError, match="alembic upgrade head"):  # noqa: SIM117
        with TestClient(create_app(settings)):
            pass


def test_health_reports_database_at_head(client: TestClient) -> None:
    db = client.get("/api/health").json()["database"]
    assert db["status"] == "ok"
    assert db["revision"] == db["head"]
    assert db["revision"] is not None


def test_health_503_when_database_unusable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: object) -> None:
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr("app.api.health.current_revision", broken)
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json()["status"] == "error"
    assert "disk I/O" not in r.text


def test_stats_empty_database(client: TestClient) -> None:
    body = client.get("/api/stats").json()
    assert body["documents"] == 0
    assert body["versions"] == 0
    assert body["recent_documents"] == []
    assert set(body["runs_by_status"]) == {s.value for s in RunStatus}
    assert all(v == 0 for v in body["runs_by_status"].values())


def test_stats_reflect_database_rows(client: TestClient, session: Session) -> None:
    v1 = add_document(session, "first.pdf", seed="a")
    add_run(session, v1, status=RunStatus.FAILED)
    add_run(session, v1, run_number=2, status=RunStatus.COMPLETED)
    add_document(session, "second.pdf", seed="b")
    session.commit()

    body = client.get("/api/stats").json()
    assert body["documents"] == 2
    assert body["versions"] == 2
    assert body["runs_by_status"]["completed"] == 1
    assert body["runs_by_status"]["failed"] == 1
    by_name = {d["display_name"]: d for d in body["recent_documents"]}
    assert by_name["first.pdf"]["latest_run_status"] == "completed"
    assert by_name["second.pdf"]["latest_run_status"] is None
