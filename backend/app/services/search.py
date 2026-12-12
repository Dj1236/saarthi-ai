"""Passage search over the retrieval index (docs/SECOND_HALF_PLAN.md M5, AC-5.5..5.7).

Results are real chunks of each document's indexed run at the current chunker version;
nothing else is searchable (no deleted documents, no stale index). Display text has
sensitive identifiers masked (FR-ENT-3); masking keeps the length, so offsets still hold.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.entities import patterns
from app.errors import AppError
from app.retrieval import query as q
from app.retrieval.chunker import CHUNKER_VERSION
from app.services import hybrid, index

Mode = Literal["lexical", "hybrid"]
LANGUAGES = ("en", "hi", "gu", "mr", "ne")


class BlockRef(BaseModel):
    block_id: str
    block_start: int = Field(description="Slice start in the block's normalized_text.")
    block_end: int
    chunk_start: int = Field(description="Where the slice starts in the passage text.")


class Passage(BaseModel):
    chunk_ids: list[str] = Field(description="One id, or two or more adjacent merged chunks.")
    document_id: str
    display_name: str
    run_id: str
    page_number: int
    text: str = Field(description="Passage text; sensitive identifiers are masked.")
    blocks: list[BlockRef]
    language: str | None
    rank: int
    lexical_rank: int | None = Field(description="Rank in the BM25 list; null if not in it.")
    dense_rank: int | None = Field(description="Rank in the embedding list; null if not in it.")
    lexical_score: float | None = Field(
        description="FTS5 BM25 score negated (higher is better); not a probability."
    )
    dense_score: float | None = Field(description="Cosine similarity; not a probability.")
    matched_terms: list[str] = Field(description="Query terms found as words in the passage.")


class SearchResult(BaseModel):
    query_terms: list[str]
    mode: Mode
    dense: Literal["used", "disabled", "unavailable", "not_built"]
    results: list[Passage]
    reason: str | None = Field(description="Why there are no results, when there are none.")
    stale_documents: int = Field(
        description="Documents with a completed run whose index is missing or stale; they are"
        " not searched until re-indexed."
    )


def mask_sensitive(value: str) -> str:
    out = list(value)
    for hit in patterns.find_entities(value):
        if hit.entity_type in patterns.SENSITIVE:
            out[hit.start : hit.end] = patterns.mask_text(value[hit.start : hit.end])
    return "".join(out)


def _filters(document_ids: list[str] | None, language: str | None) -> tuple[str, dict[str, Any]]:
    sql, params = "", {}
    if document_ids:
        keys = [f"d{i}" for i in range(len(document_ids))]
        sql += f" AND c.document_id IN ({', '.join(':' + k for k in keys)})"
        params.update(dict(zip(keys, document_ids, strict=True)))
    if language:
        sql += " AND c.language = :language"
        params["language"] = language
    return sql, params


_SELECT = (
    "SELECT c.id, c.document_id, c.run_id, c.page_number, c.sequence, c.text, c.spans,"
    " c.language, d.display_name{extra} FROM {source}"
    " JOIN document_index di ON di.document_id = c.document_id AND di.run_id = c.run_id"
    " AND di.index_version = :version"
    " JOIN documents d ON d.id = c.document_id"
)


def lexical(
    session: Session,
    terms: list[str],
    limit: int,
    document_ids: list[str] | None = None,
    language: str | None = None,
) -> list[dict[str, Any]]:
    expression = q.match_expression(terms)
    if expression is None:
        return []
    where, params = _filters(document_ids, language)
    sql = (
        _SELECT.format(
            extra=", bm25(chunks_fts) AS bm25",
            source="chunks_fts JOIN chunks c ON c.rowid = chunks_fts.rowid",
        )
        + " WHERE chunks_fts MATCH :expr"
        + where
        + " ORDER BY bm25, c.id LIMIT :limit"
    )
    rows = session.execute(
        text(sql), {"expr": expression, "version": CHUNKER_VERSION, "limit": limit, **params}
    ).mappings()
    return [dict(r) for r in rows]


def candidate_chunks(
    session: Session, document_ids: list[str] | None, language: str | None
) -> list[dict[str, Any]]:
    """Every searchable chunk (for dense scoring), with the same visibility rules."""
    where, params = _filters(document_ids, language)
    sql = _SELECT.format(extra="", source="chunks c") + " WHERE 1" + where
    rows = session.execute(text(sql), {"version": CHUNKER_VERSION, **params}).mappings()
    return [dict(r) for r in rows]


def _spans(value: Any) -> list[dict[str, Any]]:
    return json.loads(value) if isinstance(value, str) else list(value)


def merge_adjacent(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hits that are consecutive chunks of the same run and page become one passage at the
    best rank among them. Text is joined with a newline; block offsets are shifted."""
    out: list[dict[str, Any]] = []
    owner: dict[tuple[str, int], dict[str, Any]] = {}  # (run_id, sequence) -> merged row
    for row in rows:
        row = {**row, "ids": [row["id"]], "seqs": [row["sequence"]], "spans": _spans(row["spans"])}
        seq, run = row["sequence"], row["run_id"]
        target = next(
            (
                owner[(run, n)]
                for n in (seq - 1, seq + 1)
                if (run, n) in owner and owner[(run, n)]["page_number"] == row["page_number"]
            ),
            None,
        )
        if target is None:
            out.append(row)
            owner[(run, seq)] = row
            continue
        first, second = (target, row) if target["seqs"][-1] < seq else (row, target)
        shift = len(first["text"]) + 1
        target.update(
            ids=first["ids"] + second["ids"],
            seqs=first["seqs"] + second["seqs"],
            text=first["text"] + "\n" + second["text"],
            spans=first["spans"]
            + [{**sp, "chunk_start": sp["chunk_start"] + shift} for sp in second["spans"]],
            lexical_rank=_best(target.get("lexical_rank"), row.get("lexical_rank")),
            dense_rank=_best(target.get("dense_rank"), row.get("dense_rank")),
        )
        owner[(run, seq)] = target
    return out


def _best(a: int | None, b: int | None) -> int | None:
    return min(x for x in (a, b) if x is not None) if a is not None or b is not None else None


def _passage(row: dict[str, Any], rank: int, terms: list[str]) -> Passage:
    found = set(q.terms(row["text"]))
    return Passage(
        chunk_ids=row["ids"],
        document_id=row["document_id"],
        display_name=row["display_name"],
        run_id=row["run_id"],
        page_number=row["page_number"],
        text=mask_sensitive(row["text"]),
        blocks=[BlockRef(**sp) for sp in row["spans"]],
        language=row["language"],
        rank=rank,
        lexical_rank=row.get("lexical_rank"),
        dense_rank=row.get("dense_rank"),
        lexical_score=None if row.get("bm25") is None else -float(row["bm25"]),
        dense_score=row.get("cosine"),
        matched_terms=[t for t in terms if t in found],
    )


def search(
    session: Session,
    settings: Settings,
    query_text: str,
    k: int,
    document_ids: list[str] | None = None,
    language: str | None = None,
    mode: Mode = "lexical",
) -> SearchResult:
    if language is not None and language not in LANGUAGES:
        raise AppError("validation_error", "Unsupported language filter.", 422)
    terms = q.terms(query_text)
    stale = index.stale_count(session)
    if not terms and mode == "lexical":
        return SearchResult(
            query_terms=[],
            mode=mode,
            dense="disabled",
            results=[],
            reason="no_terms",
            stale_documents=stale,
        )
    pool = max(k, hybrid.DENSE_CANDIDATES) if mode == "hybrid" else k
    rows = lexical(session, terms, pool, document_ids, language)
    for i, row in enumerate(rows, start=1):
        row["lexical_rank"] = i
    dense_state: hybrid.DenseState = "disabled"
    if mode == "hybrid":
        candidates = candidate_chunks(session, document_ids, language)
        rows, dense_state = hybrid.hybrid(session, settings, query_text, rows, candidates)
    merged = merge_adjacent(rows[:k])
    passages = [_passage(r, i, terms) for i, r in enumerate(merged, start=1)]
    return SearchResult(
        query_terms=terms,
        mode=mode,
        dense=dense_state,
        results=passages,
        reason=None if passages else "no_match",
        stale_documents=stale,
    )
