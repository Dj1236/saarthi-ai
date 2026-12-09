"""M3 PR 3.3: analysis stage, persistence checks, database CHECKs and the migration
(docs/M3-PLAN.md §4, §5.2, §5.6, §5.8)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Limits, Settings
from app.db import migrate
from app.db.models import LANGUAGE_CHECKS, Block
from app.db.session import database_url
from app.domain import ParsedBlock, ParsedDocument, ParsedPage
from app.enums import BlockSource, BlockType, TextSource
from app.language import detect
from app.pipeline import JobSpec, PipelineError, analyse, process
from app.services.runs import _check_analysis, content_hash
from tests import factories

M2_REVISION = "ecff915bbd8b"
VERSIONS = Path(__file__).parents[1] / "app" / "db" / "migrations" / "versions"
HINDI = "यह एक परीक्षण वाक्य है जो हिंदी भाषा में लिखा गया है और इसमें पर्याप्त अक्षर हैं।"
ENGLISH = "This invoice covers the consulting services delivered during the month of March."


def _block(original: str, bbox: list[float] | None = None) -> ParsedBlock:
    return ParsedBlock(
        block_type=BlockType.PARAGRAPH,
        original_text=original,
        bbox=bbox,
        extraction_method=BlockSource.PLAIN_TEXT,
    )


def _doc(*pages: list[ParsedBlock], height: float | None = None) -> ParsedDocument:
    return ParsedDocument(
        source_format="txt",
        parser="test",
        parser_version="0",
        pages=[
            ParsedPage(page_number=i, text_source=TextSource.NATIVE, height=height, blocks=b)
            for i, b in enumerate(pages, start=1)
        ],
    )


def _analyse(doc: ParsedDocument) -> tuple[ParsedDocument, list[str]]:
    stages: list[str] = []
    return analyse(doc, lambda **p: stages.append(p["stage"])), stages


# --- analysis stage ----------------------------------------------------------------------


def test_analyse_normalises_detects_and_reports_stages() -> None:
    doc, stages = _analyse(_doc([_block(f"  {HINDI}\u00ad  "), _block(ENGLISH)]))
    assert stages == ["normalizing", "detecting_language", "extracting_entities"]
    hi, en = doc.pages[0].blocks
    assert hi.original_text == f"  {HINDI}\u00ad  "  # never changed
    assert hi.normalized_text == HINDI
    assert (hi.language, hi.script, hi.language_uncertain) == ("hi", "Deva", False)
    assert (en.language, en.script) == ("en", "Latn")
    assert doc.pages[0].primary_language == doc.primary_language
    assert doc.analysed
    assert set(doc.timings_ms) == {
        "normalize_ms",
        "language_model_load_ms",
        "detect_ms",
        "entities_ms",
    }
    assert doc.warnings == [
        {"code": "normalization_removed_characters", "character_class": "soft_hyphen", "count": 1}
    ]
    _check_analysis(doc)


def test_control_character_block_is_skipped_and_excluded() -> None:
    """E5: und, uncertain, excluded from the distributions; the warning is a count only."""
    doc, _ = _analyse(_doc([_block(f"{ENGLISH}\x00"), _block(HINDI)]))
    skipped, hindi = doc.pages[0].blocks
    assert (skipped.language, skipped.language_uncertain, skipped.languages) == ("und", True, [])
    assert skipped.language_confidence is None
    assert "\x00" not in (skipped.normalized_text or "")
    assert hindi.language == "hi"
    # Only the Hindi block counts, so the page and document are entirely Hindi.
    assert [(x.code, x.share) for x in doc.languages or []] == [("hi", 1.0)]
    assert {"code": "language_skipped_control_chars", "blocks": 1} in doc.warnings
    assert all(set(w) <= {"code", "blocks", "character_class", "count"} for w in doc.warnings)


def test_headers_and_footers_are_tagged_not_deleted() -> None:
    pages = [
        [_block("ACME Ltd", [0, 10, 100, 30]), _block(ENGLISH, [0, 300, 100, 400])]
        for _ in range(3)
    ]
    doc, _ = _analyse(_doc(*pages, height=800))
    assert [[b.block_type for b in p.blocks] for p in doc.pages] == [
        [BlockType.HEADER, BlockType.PARAGRAPH]
    ] * 3


def test_empty_document_is_und() -> None:
    doc, _ = _analyse(_doc([]))
    assert (doc.primary_language, doc.languages) == ("und", [])
    _check_analysis(doc)


@pytest.mark.parametrize(
    ("target", "code"),
    [
        ("app.normalization.text.normalize", "normalization_failed"),
        ("app.language.detect.detect_block", "language_detection_failed"),
    ],
)
def test_stage_exception_becomes_deterministic_code(
    monkeypatch: pytest.MonkeyPatch, target: str, code: str
) -> None:
    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("document text")

    monkeypatch.setattr(target, boom)
    with pytest.raises(PipelineError) as err:
        _analyse(_doc([_block(HINDI)]))
    assert err.value.code == code


def test_memory_error_is_not_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    def oom(*_: Any, **__: Any) -> Any:
        raise MemoryError

    monkeypatch.setattr("app.language.detect.detect_block", oom)
    with pytest.raises(MemoryError):
        _analyse(_doc([_block(HINDI)]))


def test_processing_twice_is_reproducible(tmp_path: Path) -> None:
    """Same file, same components: same normalized text, languages and content_hash."""
    path = tmp_path / "f.txt"
    path.write_bytes(f"{HINDI}\n\n{ENGLISH} {HINDI}\n\n\u00ad".encode())
    spec = JobSpec(
        "r", path, "txt", "", tmp_path, Limits(worker_concurrency=1, ocr_threads_per_job=1), ()
    )
    first, second = (ParsedDocument.model_validate(process(spec, lambda **_: None)) for _ in "12")
    first.timings_ms = second.timings_ms = {}
    assert first == second
    assert content_hash(first) == content_hash(second)


def test_content_hash_covers_page_sequence_and_text() -> None:
    doc, _ = _analyse(_doc([_block("a"), _block("b")]))
    base = content_hash(doc)
    doc.pages[0].blocks.reverse()
    assert content_hash(doc) != base


# --- parent-side checks (data that crossed the process boundary) --------------------------


@pytest.mark.parametrize(
    ("language", "languages"),
    [
        ("hi", [("hi", 0.4)]),  # below coverage must be und
        ("und", [("hi", 0.6)]),  # covered must be the top code
        ("en", [("en", 0.3), ("hi", 0.7)]),  # not sorted
        ("hi", [("hi", 0.55555)]),  # not 4 dp
        ("hi", [("hi", 0.7), ("en", 0.4)]),  # sum above 1
        ("sa", [("sa", 1.0)]),  # unsupported code
        ("hi", [("hi", 0.5), ("hi", 0.5)]),  # duplicate code
    ],
)
def test_check_languages_rejects(language: str, languages: list[tuple[str, float]]) -> None:
    with pytest.raises(ValueError, match=r"^languages?: "):
        detect.check_languages(language, languages)


def test_check_analysis_rejects_inconsistent_block() -> None:
    doc, _ = _analyse(_doc([_block(HINDI)]))
    block = doc.pages[0].blocks[0]
    block.language_uncertain = True
    with pytest.raises(ValueError, match="language_uncertain"):
        _check_analysis(doc)
    block.language_uncertain = False
    block.normalized_text = None
    with pytest.raises(ValueError, match="not analysed"):
        _check_analysis(doc)


# --- database CHECKs (M3-PLAN §5.8) ---------------------------------------------------------

VALID = ("hi", False, [{"code": "hi", "share": 0.7}, {"code": "en", "share": 0.3}], True)


def _write(session: Session, block: Block, row: tuple[str | None, Any, Any, bool]) -> None:
    language, uncertain, languages, mixed = row
    session.execute(
        text(
            "UPDATE blocks SET language = :l, language_uncertain = :u, languages = :j,"
            " is_mixed = :m WHERE id = :id"
        ),
        {
            "l": language,
            "u": uncertain,
            "j": languages
            if languages is None or isinstance(languages, str)
            else json.dumps(languages),
            "m": mixed,
            "id": block.id,
        },
    )


@pytest.fixture
def block(session: Session) -> Block:
    version = factories.add_document(session)
    return factories.add_block(session, factories.add_run(session, version))


def test_m2_style_row_is_accepted(session: Session, block: Block) -> None:
    session.commit()
    row = session.execute(
        text("SELECT languages, language_uncertain, is_mixed FROM blocks WHERE id = :id"),
        {"id": block.id},
    ).one()
    assert tuple(row) == (None, None, 0)


@pytest.mark.parametrize(
    "row",
    [
        VALID,
        ("und", True, [], False),
        ("hi", False, [{"code": "hi", "share": 0.5}], False),  # coverage exactly 0.5
        ("en", False, [{"code": "en", "share": 0.8}, {"code": "hi", "share": 0.2}], True),
        (  # 0.1 + 0.2 + 0.7 is not exactly 1.0 in binary floating point
            "mr",
            False,
            [
                {"code": "mr", "share": 0.7},
                {"code": "hi", "share": 0.2},
                {"code": "en", "share": 0.1},
            ],
            True,
        ),
    ],
)
def test_consistent_rows_are_accepted(session: Session, block: Block, row: Any) -> None:
    _write(session, block, row)
    session.commit()


REJECTED = {
    "lang_both_or_neither": ("und", None, [], False),
    "lang_uncertain_is_und": ("und", False, [], False),
    "lang_array": ("und", True, '{"code": "hi"}', False),
    "lang_array_length": ("hi", False, [{"code": "hi", "share": 0.1}] * 6, False),
    "lang_is_mixed": (*VALID[:3], False),
    "lang_shares_order": (
        "en",
        False,
        [{"code": "en", "share": 0.3}, {"code": "hi", "share": 0.7}],
        True,
    ),
    "lang_shares_range": ("und", True, [{"code": "hi", "share": -0.1}], False),
    "lang_sum": ("hi", False, [{"code": "hi", "share": 0.7}, {"code": "en", "share": 0.4}], True),
    "lang_label": ("hi", False, [{"code": "hi", "share": 0.4}], False),
}


@pytest.mark.parametrize("case", sorted(REJECTED))
def test_each_check_rejects_a_contradicting_row(session: Session, block: Block, case: str) -> None:
    constraint = case.removesuffix("_length").removesuffix("_order").removesuffix("_range")
    with pytest.raises(IntegrityError, match=f"CHECK constraint failed: ck_blocks_{constraint}\\n"):
        _write(session, block, REJECTED[case])


# --- migration ----------------------------------------------------------------------------


def test_migration_holds_a_literal_copy_of_the_model_checks() -> None:
    [path] = VERSIONS.glob("*_block_languages.py")
    spec = importlib.util.spec_from_file_location("block_languages", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.CHECKS == LANGUAGE_CHECKS


def test_up_down_up_keeps_m2_rows(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True)
    url = database_url(settings.data_dir)
    migrate.upgrade(url)
    engine = create_engine(url)
    with Session(engine) as session:
        version = factories.add_document(session)
        factories.add_block(session, factories.add_run(session, version), text=HINDI)
        session.commit()

    def snapshot() -> list[tuple[Any, ...]]:
        with engine.connect() as conn:
            return [tuple(r) for r in conn.execute(text("SELECT id, original_text FROM blocks"))]

    def new_columns() -> list[tuple[Any, ...]]:
        with engine.connect() as conn:
            q = "SELECT languages, language_uncertain FROM blocks"
            return [tuple(r) for r in conn.execute(text(q))]

    before = snapshot()
    migrate.downgrade(url, M2_REVISION)  # the row now sits in the M2 schema
    assert snapshot() == before
    with engine.connect() as conn:
        columns = [r[1] for r in conn.execute(text("PRAGMA table_info(blocks)"))]
    assert "languages" not in columns
    assert "language_uncertain" not in columns
    migrate.upgrade(url)  # up over real M2 data
    assert snapshot() == before
    assert new_columns() == [(None, None)]  # no backfill
    migrate.downgrade(url, M2_REVISION)
    migrate.upgrade(url)
    assert snapshot() == before
    assert new_columns() == [(None, None)]
    engine.dispose()


# --- 50-page acceptance timing (M3-PLAN PR 3.3; SPEC NFR-3) ---------------------------------


def _scan_pdf(pages: int) -> bytes:
    """A grayscale 300 DPI A4 'scan' of the committed eval PNGs (as scripts/measure_rss.py)."""
    import io

    from PIL import Image

    sources = sorted((Path(__file__).parents[2] / "data" / "evaluation" / "ocr").glob("*.png"))
    sheets = []
    for i in range(pages):
        sheet = Image.new("L", (2480, 3508), 255)
        with Image.open(sources[i % len(sources)]) as src:
            sheet.paste(src.convert("L"), (0, 0))
        sheets.append(sheet)
    buf = io.BytesIO()
    sheets[0].save(buf, "PDF", resolution=300, save_all=True, append_images=sheets[1:])
    return buf.getvalue()


def test_fifty_page_scan_completes_within_base_timeout(migrated: Settings) -> None:
    """The unchanged 120 s base timeout covers a 50-page scan with M3 stages (OCR included);
    model load and stage durations are recorded. Runs in Linux CI (Tesseract required)."""
    import os
    import shutil
    import time

    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.orchestration.states import TERMINAL

    if shutil.which("tesseract") is None:
        if os.environ.get("SAARTHI_REQUIRE_TESSERACT") == "1":
            pytest.fail("tesseract required but not installed")
        pytest.skip("tesseract not installed on this machine")
    settings = migrated.model_copy(update={"worker_enabled": True})
    base = settings.limits.job_timeout_base_seconds
    assert base == 120  # unchanged
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        r = client.post(
            "/api/documents", files={"file": ("scan.pdf", _scan_pdf(50), "application/pdf")}
        )
        assert r.status_code == 201, r.text
        run_id = r.json()["run"]["id"]
        end = time.monotonic() + 1800
        while (run := client.get(f"/api/runs/{run_id}").json())["status"] not in TERMINAL:
            assert time.monotonic() < end
            time.sleep(0.5)
    assert (run["status"], run["page_count"]) == ("completed", 50), run["error_code"]
    timings = run["stage_timings_ms"]
    assert {"normalize_ms", "language_model_load_ms", "detect_ms"} <= set(timings)
    assert timings["child_ms"] < base * 1000
    print("50-page scan stage_timings_ms:", json.dumps(timings))  # recorded in the CI log


# --- pathological Unicode (SECURITY; M3-PLAN PR 3.6) -------------------------------------


@pytest.mark.parametrize(
    ("text", "language", "script"),
    [
        pytest.param((HINDI * 4000)[: 1024 * 1024 // 3], "hi", "Deva", id="1MiB-single-line-hi"),
        pytest.param(("abcdefghij " * 100000)[: 1024 * 1024], "und", "Latn", id="1MiB-latin"),
        pytest.param("क" + "़ु" * 100000, "und", "Deva", id="combining-200k"),
        pytest.param("\u202ea\u202cb" * 60000, "und", "Latn", id="bidi-flood"),
    ],
)
def test_pathological_unicode_stays_fast_and_bounded(text: str, language: str, script: str) -> None:
    """Measured at 0.05-0.45 s on macOS; the budget is far below the 120 s job timeout."""
    import time

    start = time.perf_counter()
    doc, _ = _analyse(_doc([_block(text)]))
    assert time.perf_counter() - start < 5
    block = doc.pages[0].blocks[0]
    assert (block.language, block.script) == (language, script)
    assert block.original_text == text
    _check_analysis(doc)
