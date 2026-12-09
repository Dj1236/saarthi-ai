"""M3 PR 3.4: language fields, the language filter and versioning through the real API
and the real job child (SPEC AC-3.2, AC-3.4; docs/M3-PLAN.md §5)."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Limits, Settings
from app.db.session import make_engine
from app.main import create_app
from app.orchestration.states import TERMINAL

EN = "The invoice must be paid within thirty days of the delivery date."
HI = "इस महीने की बिजली का बिल अगले सप्ताह तक भरना होगा।"
MR = "या महिन्याचे वीज बिल पुढच्या आठवड्यापर्यंत भरावे लागेल."
NE = "यो महिनाको बिजुलीको बिल अर्को हप्तासम्म तिर्नुपर्नेछ।"
GU = "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે."
BN = "অনুগ্রহ করে আবেদনপত্রের সাথে পরিচয়পত্র জমা দিন।"
TA = "தயவுசெய்து விண்ணப்பத்துடன் உங்கள் அடையாள அட்டையை சமர்ப்பிக்கவும்."
SHORT = "Total ₹500"


@pytest.fixture
def live(migrated: Settings) -> Iterator[TestClient]:
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


def _wait(client: TestClient, run_id: str) -> dict[str, Any]:
    end = time.monotonic() + 60
    while time.monotonic() < end:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in TERMINAL:
            return run  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _upload(client: TestClient, name: str, *paragraphs: str) -> dict[str, Any]:
    data = "\n\n".join(paragraphs).encode()
    r = client.post("/api/documents", files={"file": (name, data, "text/plain")})
    assert r.status_code == 201, r.text
    run = _wait(client, r.json()["run"]["id"])
    assert run["status"] == "completed", run["error_code"]
    return run


def test_block_page_and_run_languages(live: TestClient) -> None:
    """AC-3.2 at API level on en, hi, gu, mr, ne, en+hi, en+gu and abstention fixtures."""
    paragraphs = [EN, HI, GU, MR, NE, f"{EN} {HI}", f"{EN} {GU}", SHORT, BN, TA]
    run = _upload(live, "langs.txt", *paragraphs)
    blocks = live.get(f"/api/runs/{run['id']}/pages/1").json()["blocks"]
    got = [
        (
            b["language"],
            b["script"],
            b["language_uncertain"],
            b["is_mixed"],
            sorted(x["code"] for x in b["languages"]),
        )
        for b in blocks
    ]
    assert got == [
        ("en", "Latn", False, False, ["en"]),
        ("hi", "Deva", False, False, ["hi"]),
        ("gu", "Gujr", False, False, ["gu"]),
        ("mr", "Deva", False, False, ["mr"]),
        ("ne", "Deva", False, False, ["ne"]),
        ("en", "Latn", False, True, ["en", "hi"]),
        ("en", "Latn", False, True, ["en", "gu"]),
        ("und", "Latn", True, False, []),  # fewer than 20 letters
        ("und", "Beng", True, False, []),  # unsupported script
        ("und", "Taml", True, False, []),
    ]
    by_language = {b["language"]: b for b in blocks[:5]}
    assert by_language["gu"]["language_confidence"] is None  # assigned by script
    for code in ("en", "hi", "mr", "ne"):
        assert 0.5 <= by_language[code]["language_confidence"] <= 1
    assert all(b["language_confidence"] is None for b in blocks[7:])  # und: never invented
    for b in blocks:
        assert sum(x["share"] for x in b["languages"]) <= 1

    page = live.get(f"/api/runs/{run['id']}/pages").json()[0]
    assert page["primary_language"] == run["primary_language"]
    assert page["languages"] == run["languages"]
    assert {x["code"] for x in run["languages"]} == {"en", "hi", "gu", "mr", "ne"}
    assert re.fullmatch("[0-9a-f]{64}", run["content_hash"])


def test_language_filter_uses_latest_run(live: TestClient) -> None:
    hindi = _upload(live, "hi.txt", HI, HI)
    english = _upload(live, "en.txt", EN)
    found = {
        code: [d["id"] for d in live.get(f"/api/documents?language={code}").json()["items"]]
        for code in ("hi", "en", "gu")
    }
    assert found == {"hi": [hindi["document_id"]], "en": [english["document_id"]], "gu": []}
    assert live.get("/api/documents?language=xx").status_code == 422


def test_m2_run_stays_m2_and_reprocess_creates_an_m3_run(
    live: TestClient, migrated: Settings
) -> None:
    """AC-3.4: an M2 run is never rewritten; reprocessing creates run #2 with M3 components;
    "latest" resolves to run #2."""
    first = _upload(live, "doc.txt", HI)
    # Turn run #1 into exactly what M2 stored (identity normaliser, no language fields).
    engine = make_engine(migrated.data_dir)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE processing_runs SET components = :c, primary_language = NULL,"
                " languages = NULL, content_hash = NULL WHERE id = :id"
            ),
            {
                "c": '{"parser": {"name": "txt", "version": "1"}, "normalizer": "identity@m2",'
                ' "normalization_applied": false}',
                "id": first["id"],
            },
        )
        conn.execute(
            text("UPDATE pages SET primary_language = NULL, languages = NULL WHERE run_id = :id"),
            {"id": first["id"]},
        )
        conn.execute(
            text(
                "UPDATE blocks SET normalized_text = original_text, script = NULL,"
                " language = NULL, language_confidence = NULL, languages = NULL,"
                " language_uncertain = NULL, is_mixed = 0 WHERE run_id = :id"
            ),
            {"id": first["id"]},
        )
    engine.dispose()

    r = live.post(f"/api/versions/{first['document_version_id']}/runs")
    assert r.status_code == 202, r.text
    second = _wait(live, r.json()["id"])
    assert (second["run_number"], second["status"]) == (2, "completed")
    assert second["components"]["normalizer"] == "saarthi-norm/1"
    assert second["primary_language"] == "hi"

    old = live.get(f"/api/runs/{first['id']}").json()
    assert old["components"]["normalizer"] == "identity@m2"
    assert (old["primary_language"], old["languages"], old["content_hash"]) == (None, None, None)
    [block] = live.get(f"/api/runs/{first['id']}/pages/1").json()["blocks"]
    assert (block["language"], block["language_uncertain"], block["is_mixed"]) == (
        None,
        None,
        None,
    )
    assert block["languages"] is None

    doc = live.get(f"/api/documents/{first['document_id']}").json()
    assert doc["latest_run"]["id"] == second["id"]
    listed = live.get("/api/documents?language=hi").json()["items"]
    assert [d["id"] for d in listed] == [first["document_id"]]


def test_openapi_states_confidence_is_uncalibrated(live: TestClient) -> None:
    schema = live.app.openapi()["components"]["schemas"]  # type: ignore[attr-defined]
    note = schema["BlockOut"]["properties"]["language_confidence"]["description"]
    assert "Uncalibrated" in note
    assert "not a probability" in note
