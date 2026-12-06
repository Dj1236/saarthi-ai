from __future__ import annotations

import io
import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.ocr import tesseract
from app.ocr.tesseract import OcrProbe


class Payload(BaseModel):
    n: int


def test_health_ok_when_ocr_available(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.health.probe",
        lambda *a: OcrProbe(status="available", version="5.5.5", languages=["eng"]),
    )
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["ocr"]["version"] == "5.5.5"


def test_health_reports_missing_ocr_truthfully(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tesseract.shutil, "which", lambda _: None)
    body = client.get("/api/health").json()
    assert body["status"] == "degraded"
    assert body["ocr"]["status"] == "unavailable"
    assert body["ocr"]["reason"] == "not_installed"


def test_security_headers_and_request_id(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    assert len(r.headers["x-request-id"]) == 32


def test_valid_incoming_request_id_is_echoed(client: TestClient) -> None:
    r = client.get("/api/health", headers={"X-Request-ID": "abc-123"})
    assert r.headers["x-request-id"] == "abc-123"


def test_malicious_request_id_is_replaced(client: TestClient) -> None:
    r = client.get("/api/health", headers={"X-Request-ID": "bad\nid {injected}"})
    assert r.headers["x-request-id"] != "bad\nid {injected}"
    assert len(r.headers["x-request-id"]) == 32


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    assert r.json()["error"]["request_id"] == r.headers["x-request-id"]


def test_validation_error_does_not_echo_input(client: TestClient) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]

    @app.post("/api/_test/validate")
    def _validate(p: Payload) -> dict[str, int]:
        return {"n": p.n}

    r = client.post("/api/_test/validate", json={"n": "<script>secret</script>"})
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "validation_error"
    assert "secret" not in r.text
    assert body["details"]["errors"][0]["loc"] == ["body", "n"]


def test_unhandled_exception_returns_safe_envelope(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]

    @app.get("/api/_test/boom")
    def _boom() -> None:
        raise RuntimeError("secret internal detail /etc/passwd")

    with caplog.at_level(logging.ERROR):
        r = client.get("/api/_test/boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal_error"
    assert "secret" not in r.text
    assert r.headers["content-security-policy"]
    # The detail stays server-side, correlated by request ID.
    assert any("unhandled_exception" in rec.getMessage() for rec in caplog.records)


def test_access_log_is_json_and_omits_query_string(client: TestClient) -> None:
    stream = io.StringIO()
    handler = logging.getLogger().handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(stream)
    client.get("/api/health?q=confidential-search-term")
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    ours = [line for line in lines if line["logger"].startswith("saarthi")]
    assert ours, lines
    assert ours[-1]["msg"] == "request"
    assert ours[-1]["path"] == "/api/health"
    assert ours[-1]["status"] == 200
    assert "request_id" in ours[-1]
    assert "confidential-search-term" not in json.dumps(ours)


def test_cors_allows_only_configured_origin(client: TestClient) -> None:
    ok = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


def test_openapi_is_served(client: TestClient) -> None:
    assert client.get("/api/openapi.json").json()["info"]["title"] == "Saarthi AI"


def test_rejects_foreign_host_header_dns_rebinding(client: TestClient) -> None:
    r = client.get("/api/health", headers={"Host": "attacker.example"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_host"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200
