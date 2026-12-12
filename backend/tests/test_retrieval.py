"""M5 retrieval: chunker, query, index lifecycle, search and deletion (SECOND_HALF_PLAN M5)."""

from __future__ import annotations

import time
import unicodedata
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import settings as hsettings
from hypothesis import strategies as st
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from app.config import Limits, Settings
from app.db import migrate
from app.db.models import Block, Chunk, DocumentVersion
from app.db.session import database_url, make_engine
from app.main import create_app
from app.retrieval import chunker
from app.retrieval.chunker import BlockIn, chunk_page, select_blocks
from app.retrieval.query import match_expression, terms
from app.services import index
from app.storage.objects import ObjectStore

TERMINAL = {"completed", "partially_completed", "failed", "cancelled"}

# --- chunker (pure) ---------------------------------------------------------------------------

LETTERS = st.sampled_from(list("abc xyz.।\nकिंप्रशं\u200dગુજ\u200c 12"))
TEXTS = st.text(LETTERS, min_size=1, max_size=1200)


def _block(i: int, text: str, **kw: Any) -> BlockIn:
    return BlockIn(
        id=f"b{i}",
        sequence=i,
        block_type=kw.get("block_type", "paragraph"),
        extraction_method=kw.get("method", "plain_text"),
        text=text,
        language=kw.get("language"),
    )


@hsettings(max_examples=200, deadline=None)
@given(st.lists(TEXTS, min_size=1, max_size=8), st.integers(min_value=40, max_value=900))
def test_chunk_text_is_only_real_block_slices(texts: list[str], limit: int) -> None:
    """AC-5.1: every chunk character maps back to its block's normalized_text."""
    blocks = [_block(i, t) for i, t in enumerate(texts)]
    by_id = {b.id: b.text for b in blocks}
    for chunk in chunk_page(blocks, limit):
        rebuilt = ""
        for span in chunk.spans:
            if rebuilt:
                rebuilt += "\n"
            assert span.chunk_start == len(rebuilt)
            rebuilt += by_id[span.block_id][span.block_start : span.block_end]
        assert rebuilt == chunk.text
        assert len(chunk.text) <= limit or len(chunk.spans) == 1


SYLLABLES = st.sampled_from(["कि", "प्र", "क्ष\u200d", "क़", "ગુ", "જ\u200cરા", "ं", "abc"])


@hsettings(max_examples=100, deadline=None)
@given(st.lists(SYLLABLES, min_size=400, max_size=900).map("".join))
def test_hard_cuts_never_split_a_cluster(text_: str) -> None:
    for chunk in chunk_page([_block(0, text_)], 100):
        for span in chunk.spans:
            if span.block_start:
                first = text_[span.block_start]
                assert not unicodedata.category(first).startswith("M") or span.block_start == 0
                assert text_[span.block_start - 1] not in "\u200c\u200d"


def test_chunks_cover_every_character_of_every_block() -> None:
    blocks = [_block(0, "One. " * 300), _block(1, "दो। " * 200), _block(2, "short")]
    covered: dict[str, int] = {}
    for chunk in chunk_page(blocks):
        for s in chunk.spans:
            covered[s.block_id] = covered.get(s.block_id, 0) + s.block_end - s.block_start
    assert covered["b2"] == 5
    assert covered["b0"] >= len(("One. " * 300).strip())


def test_mixed_page_uses_ocr_blocks_and_skips_headers() -> None:
    blocks = [
        _block(0, "(cid:3)(cid:4) garbled", method="native_pdf"),
        _block(1, "Company header", block_type="header", method="ocr_tesseract"),
        _block(2, "Real OCR text", method="ocr_tesseract"),
    ]
    assert [b.id for b in select_blocks("mixed", blocks)] == ["b2"]
    assert [b.id for b in select_blocks("native", blocks)] == ["b0", "b2"]


def test_chunk_language_is_the_dominant_known_language() -> None:
    chunks = chunk_page(
        [_block(0, "Hello there", language="en"), _block(1, "नमस्ते दुनिया भाई", language="hi")]
    )
    assert chunks[0].language == "hi"
    assert chunk_page([_block(0, "x", language="und")])[0].language is None


def test_query_terms_keep_matras_joiners_and_neutralise_fts_syntax() -> None:
    assert terms("क्ष\u200dत्रिय ग्राहक!") == ["क्ष\u200dत्रिय", "ग्राहक"]
    assert terms('NEAR(a b) OR c* : "x"') == ["near", "a", "b", "or", "c", "x"]
    assert match_expression(['a"b']) == '"a""b"'
    assert terms("!!! ...") == []
    assert match_expression([]) is None


# --- through the real API, worker and job child ---------------------------------------------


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


def _wait_run(client: TestClient, run_id: str) -> dict[str, Any]:
    end = time.monotonic() + 60
    while (run := client.get(f"/api/runs/{run_id}").json())["status"] not in TERMINAL:
        assert time.monotonic() < end
        time.sleep(0.05)
    return run  # type: ignore[no-any-return]


def _upload(client: TestClient, name: str, body: str) -> tuple[str, str]:
    r = client.post("/api/documents", files={"file": (name, body.encode(), "text/plain")})
    assert r.status_code == 201, r.text
    run = _wait_run(client, r.json()["run"]["id"])
    assert run["status"] == "completed", run["error_code"]
    return r.json()["document"]["id"], run["id"]


M4_HEAD = "3b7e9c1d5a28"  # last first-half migration

EN = (
    "Quarterly maintenance report\n\nThe boiler inspection is due in March."
    "\n\nContact the facilities desk."
)
HI = "मासिक रिपोर्ट\n\nबॉयलर निरीक्षण मार्च में होना है।\n\nग्राहक सेवा केंद्र से संपर्क करें।"


def test_search_returns_real_passages_with_resolvable_references(live: TestClient) -> None:
    doc_id, run_id = _upload(live, "en.txt", EN)
    _upload(live, "hi.txt", HI)
    body = live.get("/api/search", params={"q": "boiler inspection"}).json()
    assert body["results"], body
    top = body["results"][0]
    assert top["document_id"] == doc_id
    assert top["run_id"] == run_id
    assert set(top["matched_terms"]) == {"boiler", "inspection"}
    page = live.get(f"/api/runs/{run_id}/pages/{top['page_number']}").json()
    texts = {b["id"]: b["normalized_text"] for b in page["blocks"]}
    for ref in top["blocks"]:  # AC-5.5: every reference resolves to real block text
        piece = texts[ref["block_id"]][ref["block_start"] : ref["block_end"]]
        assert top["text"][ref["chunk_start"] : ref["chunk_start"] + len(piece)] == piece


def test_hindi_query_matches_hindi_document_only(live: TestClient) -> None:
    _upload(live, "en.txt", EN)
    hi_id, _ = _upload(live, "hi.txt", HI)
    body = live.get("/api/search", params={"q": "निरीक्षण"}).json()
    assert [r["document_id"] for r in body["results"]] == [hi_id]
    assert body["results"][0]["language"] == "hi"
    assert live.get("/api/search", params={"q": "boiler", "language": "hi"}).json()["results"] == []


def test_empty_and_no_match_queries_are_200_with_a_reason(live: TestClient) -> None:
    _upload(live, "en.txt", EN)
    nothing = live.get("/api/search", params={"q": "?!"}).json()
    assert nothing["results"] == []
    assert nothing["reason"] == "no_terms"
    miss = live.get("/api/search", params={"q": "zeppelin"}).json()
    assert miss["results"] == []
    assert miss["reason"] == "no_match"
    assert live.get("/api/search", params={"q": "x" * 501}).status_code == 422


def test_document_filter_and_sensitive_masking(live: TestClient) -> None:
    a, _ = _upload(live, "a.txt", "Applicant phone +91 98765 43210 for boiler access")
    b, _ = _upload(live, "b.txt", "Boiler manual second copy")
    only_b = live.get("/api/search", params={"q": "boiler", "document_id": b}).json()
    assert [r["document_id"] for r in only_b["results"]] == [b]
    hit = live.get("/api/search", params={"q": "boiler", "document_id": a}).json()["results"][0]
    assert "98765" not in hit["text"]
    assert "3210" in hit["text"]


def test_reprocess_replaces_the_index_atomically(live: TestClient, migrated: Settings) -> None:
    doc_id, run1 = _upload(live, "en.txt", EN)
    version_id = live.get(f"/api/documents/{doc_id}").json()["versions"][0]["id"]
    run2 = live.post(f"/api/versions/{version_id}/runs").json()["id"]
    assert _wait_run(live, run2)["status"] == "completed"
    status = live.get(f"/api/documents/{doc_id}/index").json()
    assert status["status"] == "indexed"
    assert status["indexed_run_id"] == run2
    hits = live.get("/api/search", params={"q": "boiler"}).json()["results"]
    assert {h["run_id"] for h in hits} == {run2}  # AC-5.2
    engine = make_engine(migrated.data_dir)
    with Session(engine) as s:
        assert s.scalar(select(Chunk.id).where(Chunk.run_id == run1)) is None
    engine.dispose()


def test_stale_index_is_excluded_and_reported_then_rebuilt(
    live: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc_id, _ = _upload(live, "en.txt", EN)
    monkeypatch.setattr("app.services.index.CHUNKER_VERSION", "saarthi-chunk/test-next")
    monkeypatch.setattr("app.services.search.CHUNKER_VERSION", "saarthi-chunk/test-next")
    assert live.get(f"/api/documents/{doc_id}/index").json()["status"] == "stale"
    body = live.get("/api/search", params={"q": "boiler"}).json()
    assert body["results"] == []
    assert body["stale_documents"] == 1
    monkeypatch.setattr("app.retrieval.chunker.CHUNKER_VERSION", "saarthi-chunk/test-next")
    monkeypatch.setattr("app.services.index.CHUNKER_VERSION", "saarthi-chunk/test-next")
    rebuilt = live.post(f"/api/documents/{doc_id}/index").json()
    assert rebuilt["status"] == "indexed"
    assert live.get("/api/search", params={"q": "boiler"}).json()["results"]


def test_documents_from_before_m5_are_indexed_at_startup(migrated: Settings) -> None:
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings)) as client:
        doc_id, _ = _upload(client, "en.txt", EN)
    engine = make_engine(migrated.data_dir)
    with engine.begin() as conn:  # simulate an M4 database: no index rows
        conn.execute(text("DELETE FROM chunks"))
        conn.execute(text("DELETE FROM document_index"))
    engine.dispose()
    with TestClient(create_app(settings)) as client:
        assert client.get(f"/api/documents/{doc_id}/index").json()["status"] == "indexed"
        assert client.get("/api/search", params={"q": "boiler"}).json()["results"]


def test_m5_migrations_go_down_and_up_over_existing_data(migrated: Settings) -> None:
    """AC-5.9: down to the M4 head and back keeps documents; startup re-indexes them."""
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings)) as client:
        doc_id, _ = _upload(client, "en.txt", EN)
    url = database_url(migrated.data_dir)
    migrate.downgrade(url, M4_HEAD)
    engine = make_engine(migrated.data_dir)
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
        assert "chunks" not in tables
        assert "chunk_embeddings" not in tables
        assert conn.execute(text("SELECT count(*) FROM documents")).scalar() == 1
    engine.dispose()
    migrate.upgrade(url)
    with TestClient(create_app(settings)) as client:
        assert client.get(f"/api/documents/{doc_id}/index").json()["status"] == "indexed"
        assert client.get("/api/search", params={"q": "boiler"}).json()["results"]


def test_delete_removes_everything_and_frees_the_bytes(
    live: TestClient, migrated: Settings
) -> None:
    doc_id, run_id = _upload(live, "en.txt", EN)
    keep_id, _ = _upload(live, "keep.txt", "Boiler log kept")
    engine = make_engine(migrated.data_dir)
    with Session(engine) as s:
        key = s.scalars(
            select(DocumentVersion.storage_key).where(DocumentVersion.document_id == doc_id)
        ).one()
    store = ObjectStore(migrated.data_dir)
    assert store.path_for(key).is_file()
    r = live.delete(f"/api/documents/{doc_id}")
    assert r.status_code == 200
    assert r.json()["runs"] == 1
    assert live.get(f"/api/documents/{doc_id}").status_code == 404
    assert live.get(f"/api/runs/{run_id}").status_code == 404
    hits = live.get("/api/search", params={"q": "boiler"}).json()["results"]
    assert [h["document_id"] for h in hits] == [keep_id]  # AC-5.3
    assert not store.path_for(key).exists()
    with engine.connect() as conn:
        fts = conn.execute(
            text("SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'facilities'")
        )
        assert fts.scalar() == 0
    with Session(engine) as s:
        assert s.scalar(select(Block.id).where(Block.run_id == run_id)) is None
    engine.dispose()
    # the same bytes can be uploaded again as a new document
    again = live.post("/api/documents", files={"file": ("en.txt", EN.encode(), "text/plain")})
    assert again.status_code == 201
    assert again.json()["document"]["id"] != doc_id
    _wait_run(live, again.json()["run"]["id"])
    assert live.delete("/api/documents/missing").status_code == 404


def test_delete_is_refused_while_a_job_runs(client: TestClient, session: Session) -> None:
    r = client.post("/api/documents", files={"file": ("a.txt", b"hello boiler", "text/plain")})
    doc_id, run_id = r.json()["document"]["id"], r.json()["run"]["id"]
    session.execute(
        text("UPDATE processing_runs SET status='parsing' WHERE id=:id"), {"id": run_id}
    )
    session.commit()
    resp = client.delete(f"/api/documents/{doc_id}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    session.execute(text("UPDATE processing_runs SET status='queued' WHERE id=:id"), {"id": run_id})
    session.commit()
    assert client.delete(f"/api/documents/{doc_id}").status_code == 200  # queued runs go too


def test_chunks_are_immutable(live: TestClient, migrated: Settings) -> None:
    _upload(live, "en.txt", EN)
    engine = make_engine(migrated.data_dir)
    with engine.begin() as conn, pytest.raises(Exception, match="immutable"):
        conn.execute(text("UPDATE chunks SET text = 'x'"))
    engine.dispose()


def test_chunker_version_is_recorded() -> None:
    assert chunker.CHUNKER_VERSION == "saarthi-chunk/1"


# --- hybrid (dense via a fake transport; the genuine model is measured by the evaluation) ----

VOCAB = ("boiler", "heater", "inspection", "check", "water", "fee")


def _fake_embed(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Bag of concepts: 'heater' and 'boiler' share one dimension, like a synonym."""
    vecs = []
    for t in body["input"]:
        low = t.lower()
        v = [float(low.count(w)) for w in VOCAB] + [0.01]
        v[0] += v[1]
        v[1] = 0.0
        vecs.append(v)
    return {"embeddings": vecs}


@pytest.fixture
def hybrid_live(migrated: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.services.hybrid.http_post", _fake_embed)
    settings = migrated.model_copy(
        update={
            "worker_enabled": True,
            "embedding_provider": "ollama",
            "limits": Limits(worker_concurrency=1, ocr_threads_per_job=1),
        }
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        yield client


def _wait_embedded(migrated: Settings, n: int) -> None:
    engine = make_engine(migrated.data_dir)
    end = time.monotonic() + 30
    while True:
        with engine.connect() as conn:
            if conn.execute(text("SELECT count(*) FROM chunk_embeddings")).scalar() >= n:
                break
        assert time.monotonic() < end
        time.sleep(0.1)
    engine.dispose()


def test_hybrid_finds_a_synonym_that_lexical_misses(
    hybrid_live: TestClient, migrated: Settings
) -> None:
    doc_id, _ = _upload(hybrid_live, "en.txt", EN)
    _upload(hybrid_live, "fee.txt", "The water fee is due in May.")
    _wait_embedded(migrated, 2)
    assert hybrid_live.get("/api/search", params={"q": "heater"}).json()["results"] == []
    body = hybrid_live.get("/api/search", params={"q": "heater", "mode": "hybrid"}).json()
    assert body["dense"] == "used"
    top = body["results"][0]
    assert top["document_id"] == doc_id
    assert top["lexical_rank"] is None
    assert top["dense_rank"] == 1
    assert top["matched_terms"] == []
    _ = hybrid_live.delete(f"/api/documents/{doc_id}")  # embeddings go with the document
    hits = hybrid_live.get("/api/search", params={"q": "heater", "mode": "hybrid"}).json()
    assert all(h["document_id"] != doc_id for h in hits["results"])


def test_hybrid_falls_back_to_lexical_when_the_model_is_down(
    hybrid_live: TestClient, migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _upload(hybrid_live, "en.txt", EN)
    _wait_embedded(migrated, 1)

    def down(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        from app.pipeline import PipelineError

        raise PipelineError("provider_unavailable")

    monkeypatch.setattr("app.services.hybrid.http_post", down)
    body = hybrid_live.get("/api/search", params={"q": "boiler", "mode": "hybrid"}).json()
    assert body["dense"] == "unavailable"
    assert body["results"][0]["lexical_rank"] == 1
    monkeypatch.setattr(
        "app.services.hybrid.http_post", lambda *_: {"embeddings": [[float("nan")] * 7]}
    )
    bad = hybrid_live.get("/api/search", params={"q": "boiler", "mode": "hybrid"}).json()
    assert bad["dense"] == "unavailable"


def test_hybrid_is_disabled_without_the_provider(live: TestClient) -> None:
    _upload(live, "en.txt", EN)
    body = live.get("/api/search", params={"q": "boiler", "mode": "hybrid"}).json()
    assert body["dense"] == "disabled"
    assert body["results"]


def test_rrf_fusion_orders_by_weighted_reciprocal_rank(migrated: Settings) -> None:
    from app.services.hybrid import fuse

    a, b, c = ({"id": x} for x in "abc")
    out = fuse(migrated, [a, b], [(c, 0.9), (b, 0.5)])
    assert [r["id"] for r in out] == ["b", "a", "c"]  # b is in both lists
    heavy = migrated.model_copy(update={"hybrid_dense_weight": 5.0})
    # b: 1/62 + 5/62 stays first; c (5/61) now beats a (1/61)
    assert [r["id"] for r in fuse(heavy, [a, b], [(c, 0.9), (b, 0.5)])] == ["b", "c", "a"]


def test_indexing_failure_rolls_back_the_whole_run(
    live: TestClient, migrated: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M7 reliability: an error after some chunks were written leaves no pages, blocks or
    chunks of that run; the run is failed and the previous index still serves search."""
    doc_id, first = _upload(live, "en.txt", EN)
    real = index.index_document

    def broken(session: Session, document_id: str, run: Any = None) -> None:
        real(session, document_id, run)
        session.flush()  # chunks are written, then the stage fails
        raise RuntimeError("boom")

    monkeypatch.setattr("app.services.runs.index.index_document", broken)
    version = live.get(f"/api/documents/{doc_id}").json()["versions"][0]["id"]
    run = _wait_run(live, live.post(f"/api/versions/{version}/runs").json()["id"])
    assert (run["status"], run["error_code"]) == ("failed", "internal_error")
    engine = make_engine(migrated.data_dir)
    with engine.connect() as conn:
        for table in ("pages", "blocks", "chunks"):
            sql = f"SELECT count(*) FROM {table} WHERE run_id = :r"  # noqa: S608 - fixed names
            n = conn.execute(text(sql), {"r": run["id"]})
            assert n.scalar() == 0, table
    engine.dispose()
    status = live.get(f"/api/documents/{doc_id}/index").json()
    assert status["indexed_run_id"] == first
    assert live.get("/api/search", params={"q": "boiler"}).json()["results"]
