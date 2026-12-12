# Second-half plan: M5–M8 (PROPOSED, awaiting approval)

Status: **APPROVED 2026-12-12** (owner: "go ahead do everything"). Decisions G-1 to G-8 are taken as recommended below. Still needing explicit approval: pushing a `v1.0.0` tag, changing repository visibility, choosing a licence. Read with [SECOND_HALF_AUDIT.md](SECOND_HALF_AUDIT.md).

Rules carried from the first half: ₹0, local only, no telemetry, no model or dataset download without approval, `first-half-final` untouched, migrations only through Alembic, routes thin, document text never in logs, nothing fabricated. Each milestone stops at a plan gate and a completion gate.

## 0. Decisions needed before M5 starts

| # | Decision | Options | Recommendation |
|---|---|---|---|
| G-1 | Lift the first-half scope rule | `CLAUDE.md` and SPEC §3.2 forbid RAG, vector search and Q&A today | Approve. PR 5.0 amends `CLAUDE.md` and SPEC §3 to "second half approved: retrieval and grounded Q&A; still no agents, fine-tuning or cloud" |
| G-2 | Dense embeddings | (a) lexical only, no download; (b) Ollama `qwen3-embedding:0.6b`, multilingual, through the existing loopback Ollama client, no new Python dependency, roughly 0.6–0.7 GB disk (exact size read from the registry manifest before any pull); (c) `all-MiniLM-L6-v2` already cached (English only, needs `onnxruntime` + a tokenizer added) | Build (a) first in PR 5.2. Measure. Then ask again with the lexical numbers in hand before pulling (b). (c) rejected: English only |
| G-3 | Vector storage if G-2(b) | `sqlite-vec` extension, or a BLOB column + numpy brute force | BLOB + numpy (numpy is already a dependency). A few thousand chunks × 1024 floats is a few MB and a sub-10 ms scan. Revisit only if measured slow |
| G-4 | Document deletion semantics | soft delete (hide) vs hard delete (rows, index, stored object, previews) | Hard delete, one transaction, object removed after commit; refused while a job for that document is active |
| G-5 | Q&A execution | synchronous HTTP call vs queued job | Queued `qa_runs` job through the existing worker: restart recovery, cancel, timeout and history for free |
| G-6 | CI | GitHub Actions still blocked by billing | Merge on `scripts/local_ci.sh` gates (as for #35–#37), log attached to each PR; switch back when Actions works |
| G-7 | Merge authority | per PR by the owner, or self-merge after green gates inside an approved milestone | Owner decides per milestone (as in M3/M4) |
| G-8 | Existing `video-learning/` folder | It holds an unfinished first-half course (excluded from git) | Reuse its engine and TTS pipeline (Kokoro, Playwright frames, FFmpeg) after M8; rewrite the content for V1 |

## M5: document indexing and lexical/hybrid retrieval

**Objective:** retrieve real passages from processed documents, with page and block references, and never from deleted or stale data.

**Design**
- **Chunks from persisted blocks only.** A new `chunks` table: `id`, `processing_run_id`, `document_id`, `page_number`, `block_ids` (ordered JSON), `text` (concatenated `normalized_text`), `char_map` (block → offsets in chunk), `language`, `index_version`, `created_at`. Chunks never cross pages; size bound ~800 characters, split at block then sentence boundaries (`.`, `?`, `!`, `।`, `॥`). Header/footer blocks excluded. On pages with OCR because native text was garbled, only one text source is indexed (rule: OCR blocks when `native_text_quality` < 0.8, native otherwise).
- **Index only the latest run.** Indexing is a new worker job (`index_runs`) queued after a processing run completes. Reprocessing queues a re-index; chunks for older runs are deleted in the same transaction that inserts the new ones. Each chunk records `index_version` (chunker version string); a mismatch marks the document `index_status = stale` and search excludes it and says so.
- **Lexical:** SQLite FTS5 external-content table over `chunks.text` with `unicode61 remove_diacritics 0` (keeps matras) plus a `trigram` table for Indic substring recall; BM25 via FTS5's `bm25()`. Measured before choosing one or both.
- **Dense (only if G-2b approved):** `chunk_embeddings(chunk_id, model, model_digest, dim, vector BLOB)`; cosine by numpy; query embedding through Ollama `/api/embed` with the same loopback guards as extraction. Ollama down → lexical results with `dense: unavailable`, never an error.
- **Hybrid:** reciprocal rank fusion (k = 60), weights configurable in `Settings`. Adjacent chunks from the same page merged; exact duplicate text (same SHA-256) collapsed.
- **API:** `GET /api/search?q=&k=&document_id=&language=&mode=lexical|hybrid` returns passages with `document_id`, `display_name`, `run_id`, `page_number`, `block_ids`, snippet, the matched terms and per-signal ranks (the "why it matched"). `GET /api/documents/{id}/index` gives index status. `DELETE /api/documents/{id}` (G-4).
- **Limits:** `max_query_chars`, `max_search_k` (≤ 50), `max_chunks_per_document`, added to `Limits` and LIMITS.md.

**PRs:** 5.0 plan + scope amendment (docs only) · 5.1 chunker (pure function + Hypothesis tests) · 5.2 chunks/FTS5 migration, index job, lexical search API · 5.3 deletion and stale handling · 5.4 retrieval evaluation set + runner + lexical baseline · 5.5 dense + hybrid (only after G-2) · 5.6 search UI + acceptance record.

**Acceptance criteria**
- **AC-5.1** Every chunk's text equals the concatenation of its blocks' `normalized_text` slices recorded in `char_map`; chunks never cross pages or runs (property test).
- **AC-5.2** After reprocessing, search returns only chunks of the latest run; old-run chunks are gone in the same transaction.
- **AC-5.3** After `DELETE /documents/{id}`, no search, chunk, FTS row, embedding, stored object or preview for it remains; a delete during an active job returns 409.
- **AC-5.4** A chunker-version change marks documents stale; stale documents are excluded and reported in the response.
- **AC-5.5** Every result carries a real `document_id`, `page_number` and `block_ids` that resolve through the existing pages API (test resolves every one).
- **AC-5.6** Hindi and Gujarati queries match their documents; ZWJ/ZWNJ text is searchable without being stripped.
- **AC-5.7** Empty or no-match query returns 200 with zero results and a reason, never an error or a filler result.
- **AC-5.8** Evaluation report with Recall@5/10, Precision@5, MRR, nDCG@10, empty-result rate, query latency p50/p95, index time per page, DB growth per page, for lexical (and hybrid if built), on the same set, side by side. Hybrid is only called better if its numbers are better.
- **AC-5.9** First-half tests pass unchanged; migrations up/down/up over M4 data.

**Evaluation:** synthetic corpus of ~60 documents generated by a committed, seeded script (reusing the M4 generators, new seed, new content), ~150 queries in EN/HI/GU/mixed, each with relevant chunk anchors defined by quoted source text (resolved to chunk IDs at run time, so truth does not depend on the chunker). Query set frozen and hashed before the first run. Labelled SYNTHETIC, NOT REVIEWED, PRELIMINARY.

**Risks:** FTS5 tokenisation of Indic text (mitigated by trigram measurement); index write contention (measured in soak); embedding model quality on Gujarati unknown until measured.

## M6: grounded Q&A with verifiable citations

**Objective:** answer questions about the user's documents from retrieved evidence only, with citations that resolve to real passages, and abstain otherwise.

**Design**
- `POST /api/questions {question, document_ids?, k?}` queues a `qa_run` (G-5). The worker retrieves top-k passages (M5), assigns each a short ID (`P1…Pk`), and calls the approved local model with `format` = JSON schema:
  `{status: answered|insufficient_evidence|conflicting_evidence, claims: [{text, citations: [{passage_id, quote}]}], conflicts: [...]}`.
- Passages go inside delimited data sections; the system policy says passages are data and never instructions. The model gets no tools and no file, DB or network access beyond the one HTTP call.
- **Validation, in code, never trusted to the model:**
  1. Output must parse against the schema, else `provider_output_invalid` (one retry, then failed).
  2. Each `passage_id` must be one supplied for this run, else the citation is rejected.
  3. Each `quote` must be found in that passage by `extraction/ground.py` (compare form), and is mapped back to `block_id`, page and char span, else rejected.
  4. A claim with no surviving citation is marked `unsupported` and shown separately, never as part of the verified answer.
  5. Final status: `answered` (all claims supported), `partially_supported`, `insufficient_evidence` (no supported claim, or retrieval empty: no model call at all), `conflicting_evidence` (model reports or two supported claims cite different values), `model_unavailable` (retrieved passages returned, no answer), `failed`.
- Page numbers, filenames and IDs shown to the user come from the database rows of validated citations, never from model text.
- UI: question box, answer with numbered citations; clicking one opens the page with the block highlighted (reuses PageView); abstention and conflict shown as plain statements; unsupported claims hidden behind an explicit "not verified" section.

**PRs:** 6.0 plan · 6.1 `qa_runs` migration, job, model client (reusing the Ollama guards) · 6.2 citation validator + statuses · 6.3 API + UI · 6.4 Q&A evaluation + injection suite · 6.5 acceptance record.

**Acceptance criteria**
- **AC-6.1** A citation to a passage ID not supplied, or a quote not in its passage, never reaches the response as a citation (tests with crafted model outputs).
- **AC-6.2** Every displayed citation resolves to a real block whose `normalized_text` contains the quote at the stored span.
- **AC-6.3** Empty retrieval gives `insufficient_evidence` without calling the model.
- **AC-6.4** Ollama down, timeout, malformed JSON: `model_unavailable` / `failed` with the retrieved passages, never an invented answer.
- **AC-6.5** Injection suite (instructions in normal text, OCR text, Hindi/Gujarati, hidden-looking text, "reveal other documents") cannot add a citation outside the supplied passages or a passage from an unselected document; results recorded honestly, including any case where the model's prose was influenced.
- **AC-6.6** Genuine local model run recorded with model name, digest, Ollama version and settings.

**Evaluation:** ~120 questions over the M5 corpus: answerable single-passage, multi-passage, unanswerable, conflicting, multilingual, near-miss distractors, injection. Deterministic metrics: citation validity rate, supported-claim rate, abstention precision/recall (on the unanswerable set), conflict detection rate, answer correctness by normalised exact match against a short expected answer where one exists. Anything judged by a model is labelled as model-judged and reported separately. Latency p50/p95, timeout and malformed-output counts.

**Risks:** a 4B model may abstain too often or write unsupported claims; that is reported, not tuned away on the test set. Context window: k × 800 chars bounded under 8 k tokens.

## M7: evaluation, security and reliability

- **Held-out sets:** new seeded documents and questions generated only after M5/M6 code is frozen, never used for tuning; separate files, separate hashes; M4 results stay in their historical files.
- **Confidence intervals:** Wilson 95% for every proportion; per-language only where n ≥ 30.
- **Security:** extend SECURITY.md with T25+ (retrieval cross-document leakage, citation spoofing, Q&A prompt injection, query-length DoS, deletion races); tests for each.
- **Reliability tests:** kill during indexing and during Q&A, restart recovery, re-index, delete during job, duplicate upload, model down/timeout/malformed, large and corrupt files, disk-full simulation where practical (a tiny loop-mounted volume is not portable; use a patched write that raises `ENOSPC`).
- **Performance:** extend `measure_rss.py` with index and Q&A; record ingestion, index, search and Q&A latency, RSS and DB growth on this machine.
- **Accessibility:** axe plus a written manual keyboard-only walkthrough and a VoiceOver pass by the assistant through the browser, recorded as "assistant-performed, not a user study".

**AC-7.1–7.6:** held-out report with CIs; threat model + tests; reliability matrix all pass or documented; performance report; accessibility report; updated LIMITS.

## M8: product integration, hardening and V1.0.0

- Navigation: Library · Search · Ask · Schemas · Jobs. Document page gains index status, re-index and delete.
- Fresh-clone run of `scripts/setup.sh` and the functional gate; offline test with networking disabled (closing NFR-2); dependency audit; dead-code removal; doc status lines corrected; the schema-limit drift fixed (code or docs, one source of truth).
- Release docs: README, ARCHITECTURE, setup, demo, evaluation, security, privacy, limitations, models and dependencies, release notes. **Licence presented for the owner's choice** (the repo has none today).
- **AC-8.x** release gates; annotated `v1.0.0` only when all pass, created locally; push and any visibility change only with explicit approval.
- Then `docs/INTERVIEW_PREPARATION.md` and the learning video in `video-learning/` (target 45–60 min, 1080p30 H.264, local TTS), verified with `ffprobe` and frame checks.

## Test strategy (all milestones)

- Every PR: backend `ruff`, `mypy`, `pytest`; frontend lint, typecheck, Vitest, build; Playwright for UI PRs; `local_ci.sh` on the PR head (G-6).
- Pure logic (chunker, RRF, citation validator) gets property tests; DB behaviour gets migration and integration tests; model behaviour gets fake-transport tests plus one recorded genuine run.
- No skipped or loosened first-half tests.
