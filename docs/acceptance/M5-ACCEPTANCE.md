# M5 acceptance record (2026-12-12)

**Scope:** M5 of [SECOND_HALF_PLAN.md](../SECOND_HALF_PLAN.md): chunking and indexing, lexical (FTS5) search, optional hybrid search with local embeddings, document deletion, the retrieval evaluation and the search UI. Q&A (M6) has not started.

**Data:** every evaluation input is SYNTHETIC and **NOT REVIEWED** by any human. Nothing below claims retrieval quality on real documents, production readiness or accessibility compliance.

**How it was built:** with an AI coding assistant (Claude Code) under the owner's specification and approvals (G-1 to G-8, 2026-12-12). GitHub records no formal PR reviews.

**Status key:** PASS = the named evidence exists and passed. PARTIAL = some evidence passed; the missing part is stated. FAIL = the evidence shows the criterion is not met. NOT TESTED = no evidence.

## 1. PRs and gates

| PR | Title | Merge commit | Gate |
|---|---|---|---|
| #38 | 5.0 Second-half audit and plan | `cece27e` | local gates |
| #39 | Regression fix: `locate` across a Latin hyphenated line end (found by a first-half Hypothesis test) | `a1fd401` | local gates |
| #40 | 5.1 Chunk index, FTS5 search, index status, deletion | `5e55e9c` | local gates (`d9c7988`) |
| #41 | 5.2 Optional hybrid search, retrieval evaluation | `0b37300` | local gates (`d38ff85`) |
| this PR | 5.3 Search UI, index and delete controls, this record | the squash commit that adds this file | local gates |

GitHub Actions is still refused for billing reasons. As approved, PRs merge on `scripts/local_ci.sh <commit>`, which mirrors the 5 CI jobs in a fresh clone (fresh setup, backend with coverage, frontend, e2e with axe, licences). The differences from CI are listed in M4-ACCEPTANCE §1.

## 2. Acceptance criteria

| AC | Status | Evidence |
|---|---|---|
| AC-5.1 chunk text = its block slices; no chunk crosses pages or runs | PASS | `test_retrieval.py::test_chunk_text_is_only_real_block_slices` (Hypothesis), `test_hard_cuts_never_split_a_cluster` (Hypothesis), `test_chunks_cover_every_character_of_every_block`. `chunk_page` takes one page's blocks only; `chunks.run_id`/`page_id` are set from that page |
| AC-5.2 reprocess: only the latest run is searched; old chunks go in the same transaction | PASS | `test_reprocess_replaces_the_index_atomically`; indexing runs inside `persist_result`'s transaction |
| AC-5.3 delete removes rows, FTS, embeddings, object, previews; 409 during a job | PASS | `test_delete_removes_everything_and_frees_the_bytes`, `test_delete_is_refused_while_a_job_runs`; embeddings deleted before chunks (`deletion.py`). UI: `search.spec.ts` deletes and the search no longer finds the document |
| AC-5.4 chunker-version change marks stale; stale excluded and reported | PASS | `test_stale_index_is_excluded_and_reported_then_rebuilt`; UI shows the stale state and rebuilds (`DocumentDetail.test.tsx`) |
| AC-5.5 every result's document, page and blocks resolve through the pages API | PASS | `test_search_returns_real_passages_with_resolvable_references` resolves every block id |
| AC-5.6 Hindi and Gujarati queries match; ZWJ/ZWNJ text searchable unstripped | PASS | `test_hindi_query_matches_hindi_document_only`, `test_query_terms_keep_matras_joiners_and_neutralise_fts_syntax`; evaluation: Recall@10 = 1.0 for same-language HI and GU queries (synthetic) |
| AC-5.7 empty or no-match query → 200, zero results, a reason | PASS | `test_empty_and_no_match_queries_are_200_with_a_reason`; UI maps `no_terms`/`no_match` to text (`Search.test.tsx`) |
| AC-5.8 evaluation report, lexical and hybrid side by side | PARTIAL | [RETRIEVAL.md](../evaluation/RETRIEVAL.md) reports Recall@1/5/10, Precision@5, MRR, nDCG@10, empty-result rate (0 of 156), latency p50/p95, upload-to-indexed time per notice and DB size after the run. **Missing:** DB growth is not measured against an empty baseline, and index time is per notice, not per page. Hybrid is reported as worse, not better |
| AC-5.9 first-half tests pass; migrations up/down/up over M4 data | PASS, with two disclosed test edits | Full suite passes. `test_m5_migrations_go_down_and_up_over_existing_data` downgrades a DB holding a document to the M4 head (`3b7e9c1d5a28`) and back; startup re-indexes it. `test_documents_from_before_m5_are_indexed_at_startup` covers an M4 DB without index rows. **Edits to first-half tests:** `test_migrations.py` lists the new tables and excludes the FTS5 shadow tables from the drift check; `test_normalization.py` allows `retrieval/query.py` to use `compare_form` (query-side only, as FR-NORM-5 intends). Neither loosens an assertion on first-half behaviour |

## 3. Measured results (synthetic, not reviewed)

From [RETRIEVAL.md](../evaluation/RETRIEVAL.md), 156 queries over 31 notices:

| Mode | Recall@1 | Recall@10 | MRR | nDCG@10 | p50 latency |
|---|---|---|---|---|---|
| lexical (default) | 0.840 | 0.923 | 0.900 | 0.905 | 0.0105 s |
| hybrid (`qwen3-embedding:0.6b`, RRF 60, weights 1/1) | 0.744 | 0.923 | 0.842 | 0.863 | 0.0478 s |

- Cross-lingual queries (English question, Hindi or Gujarati fact): 0/12 in the top 10 in both modes. This is a known gap.
- Unanswerable questions: lexical search returned passages for 18 of 18. Search does not decide whether an answer exists; M6 must abstain.
- Weights were fixed before the run. Any tuning must be judged on the M7 held-out set.

## 4. Known limits carried forward

- Brute-force cosine over all chunk vectors; fine at local scale, not measured beyond the evaluation corpus.
- Gujarati and Hindi words with attached suffixes match only in the same surface form (no stemming).
- `test_ocr.py::test_engine_timeout_kills_process` failed once in a full local run (FileNotFoundError) and passed on rerun and in every local CI run. Not yet explained; tracked for M7 reliability.
