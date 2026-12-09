"""AC-2.7.1: every curl example in docs/API-USAGE.md runs against the real app, in order.

Each example is a fenced ``sh`` block holding one curl command, preceded by
``<!-- example: expect=<status>[|<status>] [save=VAR:json.path,...] [wait=VAR] [code=...] -->``.
"""

from __future__ import annotations

import re
import shlex
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Limits, Settings
from app.main import create_app
from app.orchestration.states import TERMINAL

DOC = Path(__file__).resolve().parents[2] / "docs" / "API-USAGE.md"
FIXTURES = Path(__file__).parent / "fixtures" / "ocr"
EXAMPLE = re.compile(r"<!-- example: (.*?) -->\n```sh\n(.*?)```", re.S)
FILES = {  # SYNTHETIC sample files named in the doc
    "invoice.txt": b"SYNTHETIC invoice INV-2026-001\n\nTotal due 500 INR\n",
    "invoice-v2.txt": b"SYNTHETIC invoice INV-2026-001 (corrected)\n\nTotal due 450 INR\n",
    "scan.png": (FIXTURES / "en.png").read_bytes(),
    "program.pdf": b"MZ\x90\x00" + b"\x00" * 60 + b"PE\x00\x00",
}
JSON_BODIES: dict[str, Any] = {  # the JSON files the doc sends with -d @<name>
    "receipt-schema.json": {
        "name": "receipt",
        "version": 1,
        "document_type": "receipt",
        "fields": [
            {"name": "receipt_number", "type": "string", "required": True,
             "labels": ["Receipt No", "रसीद संख्या"]},
            {"name": "paid_on", "type": "date", "required": True, "labels": ["Date", "તારીખ"]},
            {"name": "amount", "type": "number", "required": True, "labels": ["Amount"]},
        ],
    },
    "bad-schema.json": {
        "name": "receipt",
        "version": 2,
        "document_type": "receipt",
        "fields": [{"name": "mode", "type": "enum", "labels": ["Mode"]}],
    },
    "extract.json": {"schema_id": "6f0c2f7e-4b7a-4c1e-9d3a-000000000001"},
    "review.json": {"review_status": "rejected"},
}  # fmt: skip


def examples() -> list[tuple[dict[str, str], str]]:
    found = []
    for directive, body in EXAMPLE.findall(DOC.read_text(encoding="utf-8")):
        opts = dict(part.split("=", 1) for part in directive.split())
        found.append((opts, body.replace("\\\n", " ").strip()))
    return found


def to_request(command: str, env: dict[str, str]) -> dict[str, Any]:
    args = shlex.split(re.sub(r"\$([A-Z0-9_]+)", lambda m: env[m[1]], command))
    assert args[0] == "curl"
    req: dict[str, Any] = {"method": "GET", "headers": {}, "files": None, "json": None}
    it = iter(args[1:])
    for arg in it:
        if arg == "-s":
            continue
        if arg == "-X":
            req["method"] = next(it)
        elif arg == "-H":
            name, value = next(it).split(": ", 1)
            req["headers"][name] = value
        elif arg == "-d":
            req["json"] = JSON_BODIES[next(it).lstrip("@")]
            if req["method"] == "GET":  # curl: -d means POST unless -X says otherwise
                req["method"] = "POST"
        elif arg == "-o":
            next(it)
        elif arg == "-F":
            field, spec = next(it).split("=", 1)
            path, _, mime = spec.lstrip("@").partition(";type=")
            req["files"] = {field: (path, FILES[path], mime)}
            req["method"] = "POST"
        elif arg.startswith("http://127.0.0.1:8000"):
            req["url"] = arg.removeprefix("http://127.0.0.1:8000")
        else:
            raise AssertionError(f"unsupported curl argument in API-USAGE.md: {arg}")
    return req


def dig(data: Any, path: str) -> str:
    for key in path.split("."):
        data = data[int(key)] if isinstance(data, list) else data[key]
    return str(data)


@pytest.fixture
def app_client(migrated: Settings) -> Iterator[TestClient]:
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


def test_every_api_usage_example_runs(app_client: TestClient) -> None:
    cases = examples()
    assert len(cases) == 31, "examples were added or lost: update this count"
    env: dict[str, str] = {}
    for opts, command in cases:
        req = to_request(command, env)
        if "wait" in opts:  # poll until the run is finished, like a client would
            end = time.monotonic() + 60
            while app_client.get(req["url"]).json().get("status") not in TERMINAL:
                assert time.monotonic() < end, f"run did not finish: {command}"
                time.sleep(0.1)
        r = app_client.request(
            req["method"], req["url"], headers=req["headers"], files=req["files"], json=req["json"]
        )
        allowed = {int(s) for s in opts["expect"].split("|")}
        assert r.status_code in allowed, f"{command}\n-> {r.status_code} {r.text[:300]}"
        if "code" in opts:
            assert r.json()["error"]["code"] == opts["code"]
        for item in opts.get("save", "").split(",") if "save" in opts else []:
            var, path = item.split(":")
            env[var] = dig(r.json(), path)
