"""M4 PR 4.2: entities (SPEC FR-ENT-1..3, AC-4.4) and the inferred page/document language
(docs/M4-PLAN.md §8, AC-4.8), through the pure functions, the database and the real API."""

from __future__ import annotations

import importlib.util
import itertools
import json
import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Limits, Settings
from app.db import migrate
from app.db.models import INFERENCE_CHECKS
from app.db.session import database_url
from app.entities.checksums import gstin_check_char, gstin_valid, verhoeff_valid
from app.entities.patterns import find_entities, mask
from app.entities.values import parse_date, parse_number
from app.language import aggregate, detect
from app.main import create_app
from app.orchestration.states import TERMINAL
from tests import factories

VERSIONS = Path(__file__).parents[1] / "app" / "db" / "migrations" / "versions"
PRE_M4_2 = "5c1e7a9d2b40"

HI = "इस महीने की बिजली का बिल अगले सप्ताह तक भरना होगा।"
GU = "આ મહિનાનું વીજળી બિલ આવતા અઠવાડિયા સુધીમાં ભરવાનું રહેશે."
BN = "অনুগ্রহ করে আবেদনপত্রের সাথে পরিচয়পত্র জমা দিন।"
HI_SHORT = ["नाम: राम कुमार", "पिता: श्याम", "गाँव: रामपुर", "जिला: पटना", "पिन: ८०००१"]
GU_SHORT = ["નામ: રામ પટેલ", "ગામ: આણંદ", "જિલ્લો: ખેડા", "પિન: ૩૮૮૦૦૧"]
EN_SHORT = ["Name: Ram Kumar", "Father: Shyam", "Village: Rampur", "District: Patna"]
BN_SHORT = ["নাম: রাম কুমার", "পিতা: শ্যাম", "গ্রাম: রামপুর", "জেলা: পাটনা", "পিন কোড"]

# Synthetic identifiers only. The Aadhaar-like numbers are made-up 12-digit strings; the
# GSTIN is the widely published format example; nothing here belongs to anyone.
AADHAAR_OK = "2345 6789 0124"  # Verhoeff-valid
AADHAAR_BAD = "2345 6789 0123"
PAN = "ABCPE1234F"
PHONE = "+91 98765 43210"


# --- checksums and typed values ------------------------------------------------------------


def test_checksums_on_known_values() -> None:
    assert verhoeff_valid("2363")
    assert not verhoeff_valid("2364")
    assert verhoeff_valid(AADHAAR_OK.replace(" ", ""))
    assert not verhoeff_valid(AADHAAR_BAD.replace(" ", ""))
    assert not verhoeff_valid("२३६३")  # Indic digits are not accepted as a checksum input
    assert gstin_valid("27AAPFU0939F1ZV")
    assert not gstin_valid("27AAPFU0939F1ZX")
    assert not gstin_valid("27aapfu0939f1zv")
    assert gstin_check_char("27AAPFU0939F1Z") == "V"


@pytest.mark.parametrize(
    ("raw", "iso"),
    [
        ("31/12/2026", "2026-12-31"),
        ("31-12-2026", "2026-12-31"),
        ("2026-12-31", "2026-12-31"),
        ("12 March 2026", "2026-03-12"),
        ("March 12, 2026", "2026-03-12"),
        ("१५ मार्च २०२६", "2026-03-15"),
        ("15 फ़रवरी 2026", "2026-02-15"),
        ("5 ફેબ્રુઆરી 2026", "2026-02-05"),
        ("30/02/2026", None),  # not a real day
        ("12/31/2026", None),  # month first is not read
        ("March 2026", None),  # never a partial date
    ],
)
def test_parse_date(raw: str, iso: str | None) -> None:
    day = parse_date(raw)
    assert (day.isoformat() if day else None) == iso


@pytest.mark.parametrize(
    ("raw", "value"),
    [("1,00,000", "100000"), ("1,234.50", "1234.50"), ("१२,५००", "12500"), ("12,34", None)],
)
def test_parse_number(raw: str, value: str | None) -> None:
    number = parse_number(raw)
    assert (str(number) if number is not None else None) == value


# --- entity extractors ------------------------------------------------------------------------

INVOICE = (
    "Invoice No: INV-2026-001 dated 15/03/2026. Seller: Asha Traders Pvt. Ltd., "
    "GSTIN 27AAPFU0939F1ZV, IFSC SBIN0001234. Total ₹1,25,000.50 (Rs. 5 lakh cap). "
    f"Contact asha@example.com or {PHONE}, see https://example.com/inv. "
    f"PAN {PAN}. Aadhaar {AADHAAR_OK}. Paid 500 INR."
)


def _found(text: str) -> dict[str, list[tuple[str, str, bool | None]]]:
    out: dict[str, list[tuple[str, str, bool | None]]] = {}
    for h in find_entities(text):
        assert text[h.start : h.end] == h.text
        out.setdefault(h.entity_type, []).append((h.text, h.normalized_value, h.checksum_valid))
    return out


def test_english_invoice_entities() -> None:
    found = _found(INVOICE)
    assert found["document_number"] == [("INV-2026-001", "INV-2026-001", None)]
    assert found["date"] == [("15/03/2026", "2026-03-15", None)]
    assert found["organisation"] == [("Asha Traders Pvt. Ltd.", "Asha Traders Pvt. Ltd.", None)]
    assert found["gstin"] == [("27AAPFU0939F1ZV", "27AAPFU0939F1ZV", True)]
    assert found["ifsc"] == [("SBIN0001234", "SBIN0001234", None)]
    assert [v for _, v, _ in found["money"]] == ["INR 125000.50", "INR 500000", "INR 500"]
    assert found["email"] == [("asha@example.com", "asha@example.com", None)]
    assert found["phone"] == [(PHONE, "+919876543210", None)]
    assert found["url"] == [("https://example.com/inv", "https://example.com/inv", None)]
    assert found["pan"] == [(PAN, PAN, None)]
    assert found["aadhaar_like"] == [(AADHAAR_OK, "234567890124", True)]


def test_hindi_and_gujarati_entities() -> None:
    hi = _found("बीजक संख्या: HI-77 दिनांक १५ मार्च २०२६ कुल ₹ १२,५०० आशा ट्रेडर्स प्राइवेट लिमिटेड")
    assert hi["document_number"][0][1] == "HI-77"
    assert hi["date"][0][1] == "2026-03-15"
    assert hi["money"][0][1] == "INR 12500"
    assert hi["organisation"][0][0] == "आशा ट्रेडर्स प्राइवेट लिमिटेड"
    gu = _found("બિલ નંબર: GU-12 તારીખ 5 ફેબ્રુઆરી 2026 કુલ 2,500 રૂપિયા")
    assert gu["document_number"][0][1] == "GU-12"
    assert gu["date"][0][1] == "2026-02-05"
    assert gu["money"][0][1] == "INR 2500"


def test_checksum_failures_are_reported_not_dropped() -> None:
    found = _found(f"Aadhaar {AADHAAR_BAD}, GSTIN 27AAPFU0939F1ZX")
    assert found["aadhaar_like"][0][2] is False
    assert found["gstin"][0][2] is False


def test_no_false_hits_and_no_overlaps() -> None:
    assert find_entities("The meeting is on Monday at the usual place.") == []
    assert "pan" not in _found("GSTIN 27AAPFU0939F1ZV")  # the PAN inside a GSTIN is not a PAN
    hits = find_entities(INVOICE)
    spans = sorted((h.start, h.end) for h in hits)
    assert all(a[1] <= b[0] for a, b in itertools.pairwise(spans))


def test_masking_keeps_only_the_last_four() -> None:
    assert mask("aadhaar_like", AADHAAR_OK) == "XXXX XXXX 0124"
    assert mask("pan", PAN) == "XXXXXX234F"
    assert mask("phone", "+919876543210") == "+XXXXXXXX3210"
    assert mask("email", "asha@example.com") == "asha@example.com"  # not sensitive


def test_pathological_block_is_linear() -> None:
    """T22: 1 MiB of digit-and-separator noise scans in well under the job timeout."""
    noise = ("1,2 3-4/5.6 " * 90_000)[: 1 << 20]
    start = time.perf_counter()
    find_entities(noise)
    assert time.perf_counter() - start < 20


# --- inferred language (rule saarthi-lang-agg/1) ----------------------------------------------


def _blocks(*texts: str) -> list[tuple[detect.BlockLanguage, str]]:
    return [(detect.detect_block(t), t) for t in texts]


def test_form_like_page_m3_und_but_inferred_from_its_paragraph() -> None:
    blocks = _blocks(*HI_SHORT, HI)
    assert detect.distribution(r for r, _ in blocks)[0] == "und"  # M3 rule, unchanged
    result = aggregate.infer(blocks)
    assert (result.language, result.reason) == ("hi", None)
    assert all(r.language == "und" for r, _ in blocks[:-1])  # short blocks keep und


def test_gujarati_form() -> None:
    result = aggregate.infer(_blocks(*GU_SHORT, GU))
    assert (result.language, result.reason) == ("gu", None)


def test_all_short_lines_abstain() -> None:
    result = aggregate.infer(_blocks(*HI_SHORT))
    assert (result.language, result.reason) == ("und", "insufficient_evidence")


def test_unsupported_short_lines_count_against_the_label() -> None:
    result = aggregate.infer(_blocks(*BN_SHORT, *BN_SHORT, HI))
    assert (result.language, result.reason) == ("und", "low_coverage")


def test_unsupported_long_block_counts_against_the_label() -> None:
    result = aggregate.infer(_blocks(BN, BN, HI))
    assert (result.language, result.reason) == ("und", "low_coverage")


def test_other_script_short_lines_are_a_conflict() -> None:
    result = aggregate.infer(_blocks(*EN_SHORT, *EN_SHORT, HI))
    assert (result.language, result.reason) == ("und", "script_conflict")


def test_skipped_blocks_are_ignored() -> None:
    result = aggregate.infer(_blocks(*HI_SHORT, f"{HI}\x00", HI))
    assert result.language == "hi"
    assert result.denominator_letters == detect.detect_block(HI).letters


def test_plain_document_matches_m3() -> None:
    for texts in ([HI], [GU], [HI, GU]):
        blocks = _blocks(*texts)
        primary, langs = detect.distribution(r for r, _ in blocks)
        result = aggregate.infer(blocks)
        assert (result.language, result.languages) == (primary, langs)


# --- database: CHECKs and migration ----------------------------------------------------------


def _migration() -> Any:
    [path] = VERSIONS.glob("*_inferred_language.py")
    spec = importlib.util.spec_from_file_location("inferred_language", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_holds_a_literal_copy_of_the_model_checks() -> None:
    assert _migration().CHECKS == INFERENCE_CHECKS


GOOD = {
    "rule": "saarthi-lang-agg/1",
    "language": "hi",
    "languages": [{"code": "hi", "share": 1.0}],
    "assigned_letters": 40,
    "denominator_letters": 40,
    "short_supported_letters": 50,
    "reason": None,
}
REJECTED: dict[str, tuple[str | None, dict[str, Any] | None]] = {
    "inf_both_or_neither": ("hi", None),
    "inf_label": ("xx", {**GOOD, "language": "xx"}),
    "inf_matches": ("gu", GOOD),
    "inf_reason": ("und", {**GOOD, "language": "und"}),
}


@pytest.mark.parametrize("table", ["processing_runs", "pages"])
@pytest.mark.parametrize("name", sorted(REJECTED))
def test_inference_checks_reject_contradictions(session: Session, table: str, name: str) -> None:
    run = factories.add_run(session, factories.add_document(session))
    row_id = run.id if table == "processing_runs" else factories.add_page(session, run).id
    session.commit()
    language, inference = REJECTED[name]
    # The table name comes from the fixed parametrisation above, never from input.
    sql = (
        f"UPDATE {table} SET inferred_language = :l,"  # noqa: S608
        " language_inference = json(:j) WHERE id = :id"
    )
    params = {"l": language, "j": None if inference is None else json.dumps(inference)}
    with pytest.raises(IntegrityError, match=f"ck_{table}_{name}\n"):
        _write(session, sql, {**params, "id": row_id})


def _write(session: Session, sql: str, params: dict[str, Any]) -> None:
    session.execute(text(sql), params)
    session.flush()


def test_up_down_up_keeps_rows_and_adds_nulls(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True)
    url = database_url(settings.data_dir)
    migrate.upgrade(url)
    engine = create_engine(url)
    with Session(engine) as session:
        run = factories.add_run(session, factories.add_document(session))
        factories.add_page(session, run)
        session.commit()

    def rows() -> list[tuple[Any, ...]]:
        with engine.connect() as conn:
            q = "SELECT r.id, p.id FROM processing_runs r JOIN pages p ON p.run_id = r.id"
            return [tuple(r) for r in conn.execute(text(q))]

    def new_columns() -> list[tuple[Any, ...]]:
        with engine.connect() as conn:
            q = (
                "SELECT r.inferred_language, r.language_inference, p.inferred_language,"
                " p.language_inference FROM processing_runs r JOIN pages p ON p.run_id = r.id"
            )
            return [tuple(r) for r in conn.execute(text(q))]

    before = rows()
    for _ in range(2):
        migrate.downgrade(url, PRE_M4_2)
        assert rows() == before
        migrate.upgrade(url)
        assert rows() == before
        assert new_columns() == [(None, None, None, None)]  # no backfill
    engine.dispose()


# --- end to end through the real API and job child ------------------------------------------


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


def _process(client: TestClient, name: str, *paragraphs: str) -> dict[str, Any]:
    data = "\n\n".join(paragraphs).encode()
    r = client.post("/api/documents", files={"file": (name, data, "text/plain")})
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]
    end = time.monotonic() + 60
    while (run := client.get(f"/api/runs/{run_id}").json())["status"] not in TERMINAL:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert run["status"] == "completed", run["error_code"]
    return run  # type: ignore[no-any-return]


def test_entities_are_masked_by_default_and_never_logged(
    live: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    run = _process(live, "invoice.txt", INVOICE)
    assert run["components"]["entity_extractor"] == "saarthi-ent/1"
    assert run["entity_count"] == len(find_entities(INVOICE))

    masked = live.get(f"/api/runs/{run['id']}/entities").json()
    by_type = {e["entity_type"]: e for e in masked}
    assert by_type["aadhaar_like"]["text"] == "XXXX XXXX 0124"
    assert by_type["aadhaar_like"]["normalized_value"] == "XXXXXXXX0124"
    assert by_type["aadhaar_like"]["masked"] is True
    assert by_type["pan"]["text"] == "XXXXXX234F"
    assert by_type["phone"]["normalized_value"] == "+XXXXXXXX3210"
    assert by_type["gstin"]["masked"] is False
    for raw in (AADHAAR_OK, "234567890124", PAN, PHONE, "9876543210"):
        assert raw not in str(masked)

    revealed = live.get(f"/api/runs/{run['id']}/entities?reveal=true").json()
    by_type = {e["entity_type"]: e for e in revealed}
    assert by_type["aadhaar_like"]["text"] == AADHAAR_OK
    assert by_type["aadhaar_like"]["normalized_value"] == "234567890124"
    assert by_type["phone"]["normalized_value"] == "+919876543210"
    assert by_type["aadhaar_like"]["masked"] is False

    only = live.get(f"/api/runs/{run['id']}/entities?type=gstin").json()
    assert [e["entity_type"] for e in only] == ["gstin"]
    assert live.get(f"/api/runs/{run['id']}/entities?type=bogus").status_code == 422

    logged = caplog.text
    for raw in (AADHAAR_OK, "234567890124", PAN, PHONE, "asha@example.com", "Asha Traders"):
        assert raw not in logged


def test_sensitive_values_are_stored_masked(live: TestClient, migrated: Settings) -> None:
    run = _process(live, "ids.txt", f"Aadhaar {AADHAAR_OK} and PAN {PAN} and phone {PHONE}.")
    engine = create_engine(database_url(migrated.data_dir))
    with engine.connect() as conn:
        stored = conn.execute(
            text("SELECT text, normalized_value FROM entities WHERE run_id = :r AND sensitive"),
            {"r": run["id"]},
        ).all()
    engine.dispose()
    assert len(stored) == 3
    for raw in (AADHAAR_OK, "234567890124", PAN, PHONE, "+919876543210"):
        assert all(raw not in v for row in stored for v in row)


def test_form_like_document_gets_an_inferred_language_and_a_separate_filter(
    live: TestClient,
) -> None:
    run = _process(live, "form.txt", *HI_SHORT, HI)
    assert run["primary_language"] == "und"  # M3 field and rule unchanged
    assert run["inferred_language"] == "hi"
    assert run["language_inference"]["rule"] == "saarthi-lang-agg/1"
    page = live.get(f"/api/runs/{run['id']}/pages").json()[0]
    assert (page["primary_language"], page["inferred_language"]) == ("und", "hi")

    plain = _process(live, "plain.txt", GU)
    assert (plain["primary_language"], plain["inferred_language"]) == ("gu", "gu")

    def names(query: str) -> set[str]:
        items = live.get(f"/api/documents?{query}").json()["items"]
        return {i["display_name"] for i in items}

    assert names("inferred_language=hi") == {"form.txt"}
    assert names("language=hi") == set()  # language= keeps its M3 meaning
    assert names("language=und") == {"form.txt"}
    assert live.get("/api/documents?inferred_language=xx").status_code == 422


def test_pre_m4_runs_report_not_computed(session: Session, client: TestClient) -> None:
    run = factories.add_run(session, factories.add_document(session))
    session.commit()
    out = client.get(f"/api/runs/{run.id}").json()
    assert out["entity_count"] is None
    assert out["inferred_language"] is None
    assert client.get(f"/api/runs/{run.id}/entities").json() == []


def test_library_rows_carry_latest_run_summary(live: TestClient) -> None:
    run = _process(live, "lib.txt", "This is a plain English paragraph with enough letters.")
    [item] = live.get("/api/documents").json()["items"]
    assert item["page_count"] == run["page_count"] == 1
    assert item["primary_language"] == run["primary_language"] == "en"
    assert item["inferred_language"] == run["inferred_language"]
