"""Dense embeddings and hybrid ranking (SECOND_HALF_PLAN M5, G-2, G-3).

Optional: only when ``embedding_provider = "ollama"``. Vectors come from the approved local
model through the same loopback-only HTTP client as extraction (SECURITY T23). They are
stored as float32 BLOBs and scored by numpy brute force: a local corpus of thousands of
chunks is a few MB and a millisecond scan, so no vector database is added.

Failure never breaks search: with Ollama down, hybrid search returns the lexical ranking
and says ``dense: unavailable``. Chunks not embedded yet simply have no dense rank.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

import numpy as np
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import Chunk, ChunkEmbedding
from app.extraction.ollama import http_post
from app.pipeline import PipelineError
from app.retrieval.chunker import CHUNKER_VERSION

log = logging.getLogger("saarthi.hybrid")

BATCH = 16
TIMEOUT_S = 60.0
QUERY_TIMEOUT_S = 15.0
DENSE_CANDIDATES = 50
# qwen3-embedding expects an instruction on the query side only (model card).
QUERY_PREFIX = "Instruct: Given a question, retrieve passages that answer it\nQuery: "
DenseState = Literal["used", "disabled", "unavailable", "not_built"]


def embed(settings: Settings, texts: list[str], timeout: float = TIMEOUT_S) -> np.ndarray:
    """L2-normalised float32 matrix, one row per text. Raises PipelineError."""
    body = http_post(
        settings.ollama_url.rstrip("/") + "/api/embed",
        {"model": settings.embedding_model, "input": texts, "truncate": True},
        timeout,
    )
    vectors = np.asarray(body.get("embeddings"), dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != len(texts) or vectors.shape[1] == 0:
        raise PipelineError("provider_output_invalid")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.all(np.isfinite(vectors)) or np.any(norms == 0):
        raise PipelineError("provider_output_invalid")
    return vectors / norms


def embed_pending(sessions: sessionmaker[Session], settings: Settings, limit: int = BATCH) -> int:
    """Embed up to ``limit`` chunks that have no vector for the current model. Returns how
    many were stored; 0 when there is nothing to do, the provider is off or unavailable."""
    if settings.embedding_provider != "ollama":
        return 0
    with sessions() as session:
        done = select(ChunkEmbedding.chunk_id).where(
            ChunkEmbedding.model == settings.embedding_model
        )
        rows = session.execute(
            select(Chunk.id, Chunk.text)
            .where(Chunk.id.not_in(done), Chunk.index_version == CHUNKER_VERSION)
            .order_by(Chunk.created_at, Chunk.id)
            .limit(limit)
        ).all()
    if not rows:
        return 0
    try:
        vectors = embed(settings, [r.text for r in rows])
    except PipelineError as e:
        log.warning("embedding_unavailable", extra={"code": e.code})
        return 0
    with sessions() as session:
        live = set(session.scalars(select(Chunk.id).where(Chunk.id.in_([r.id for r in rows]))))
        for row, vector in zip(rows, vectors, strict=True):
            if row.id in live:  # the chunk may have been replaced or deleted meanwhile
                session.add(
                    ChunkEmbedding(
                        chunk_id=row.id,
                        model=settings.embedding_model,
                        dim=int(vector.shape[0]),
                        vector=vector.astype("<f4").tobytes(),
                    )
                )
        session.commit()
    return len(live)


def delete_for_chunks(session: Session, chunk_ids: Any) -> None:
    session.execute(delete(ChunkEmbedding).where(ChunkEmbedding.chunk_id.in_(chunk_ids)))


def coverage(session: Session, settings: Settings) -> tuple[int, int]:
    """(embedded, total) over searchable chunks."""
    row = session.execute(
        text(
            "SELECT count(*), count(e.chunk_id) FROM chunks c"
            " JOIN document_index di ON di.document_id = c.document_id AND di.run_id = c.run_id"
            " AND di.index_version = :v"
            " LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.model = :m"
        ),
        {"v": CHUNKER_VERSION, "m": settings.embedding_model},
    ).one()
    return int(row[1]), int(row[0])


def dense_ranking(
    session: Session, settings: Settings, query: str, candidates: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], float]]:
    """Candidates with a vector, best cosine first (at most ``DENSE_CANDIDATES``)."""
    ids = [c["id"] for c in candidates]
    if not ids:
        return []
    stored = dict(
        session.execute(
            select(ChunkEmbedding.chunk_id, ChunkEmbedding.vector).where(
                ChunkEmbedding.chunk_id.in_(ids), ChunkEmbedding.model == settings.embedding_model
            )
        ).all()
    )
    have = [c for c in candidates if c["id"] in stored]
    if not have:
        return []
    q = embed(settings, [QUERY_PREFIX + query], QUERY_TIMEOUT_S)[0]
    matrix = np.stack([np.frombuffer(stored[c["id"]], dtype="<f4") for c in have])
    if matrix.shape[1] != q.shape[0]:
        raise PipelineError("provider_output_invalid")
    scores = matrix @ q
    order = np.argsort(-scores, kind="stable")[:DENSE_CANDIDATES]
    return [(have[i], float(scores[i])) for i in order]


def fuse(
    settings: Settings,
    lexical: list[dict[str, Any]],
    dense: list[tuple[dict[str, Any], float]],
) -> list[dict[str, Any]]:
    """Weighted reciprocal rank fusion: score = w_l/(k + rank_l) + w_d/(k + rank_d)."""
    k = settings.hybrid_rrf_k
    merged: dict[str, dict[str, Any]] = {}
    for rank, row in enumerate(lexical, start=1):
        merged[row["id"]] = {
            **row,
            "lexical_rank": rank,
            "rrf": settings.hybrid_lexical_weight / (k + rank),
        }
    for rank, (row, cosine) in enumerate(dense, start=1):
        entry = merged.setdefault(row["id"], {**row, "lexical_rank": None, "rrf": 0.0})
        entry["dense_rank"], entry["cosine"] = rank, round(cosine, 6)
        entry["rrf"] += settings.hybrid_dense_weight / (k + rank)
    return sorted(merged.values(), key=lambda r: (-r["rrf"], r["id"]))


def hybrid(
    session: Session,
    settings: Settings,
    query: str,
    lexical: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], DenseState]:
    if settings.embedding_provider != "ollama":
        return lexical, "disabled"
    try:
        dense = dense_ranking(session, settings, query, candidates)
    except PipelineError as e:
        log.warning("dense_query_failed", extra={"code": e.code})
        return lexical, "unavailable"
    if not dense:
        return lexical, "not_built"
    return fuse(settings, lexical, dense), "used"
