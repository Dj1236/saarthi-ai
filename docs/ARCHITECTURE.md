# Architecture

Status: **APPROVED 2026-12-06; status line updated at the M4 freeze.** M1–M4 are built. Section labels **(M3)** and **(M4)** say which milestone added a part. The interview-level walkthrough of the code as built at the freeze is [portfolio/ARCHITECTURE.md](portfolio/ARCHITECTURE.md); where the two differ, the code and that walkthrough are current.

## 1. Shape: modular monolith

There is one FastAPI process, one SQLite file and one directory of stored files. A background worker thread lives inside the API process. Each risky job (parse, OCR, extraction) runs in a short-lived child process with a timeout.

Kafka, Celery, Redis and microservices are not used. A single local operator does not justify their operational cost. Every boundary below is a Python module interface, so any of them can become a separate service later without a rewrite.

```
 Browser (React SPA: M1 dashboard; document UI is M4)
      │ REST/JSON  (/api, localhost only)
      ▼
 FastAPI ── middleware.py   request ID, body-size cap, Origin check, simultaneous-upload cap
      │     api/            thin routes: validate → call service → map result
      │
      ├── services/        documents.py (ingest, list, versions) · runs.py (status, reprocess,
      │     │              cancel, persist results, pages) · maintenance.py (orphans) · stats.py
      │     ├── ingestion/     stream → size cap → sha256 → sniff → validate → stage in var/tmp
      │     ├── storage/       content-addressed objects (var/storage/objects/ab/<sha256>)
      │     │                  + derived previews (var/storage/derived/<run_id>/page-<n>.png)
      │     └── db/            SQLAlchemy models, Alembic migrations (SQLite, WAL)
      │
      └── orchestration/   queue.py (SQLite rows) · worker.py (thread in the API process)
            │ runner.py spawns ONE child process per run (own process group, timeout, kill)
            ▼
        child.py → pipeline.process(spec, report)      (no DB access in the child)
          parsers/{txt,docx,pdf,image}.py ──► parsers/ocr.py ──► ocr/tesseract.py
            │                                                  (tesseract CLI subprocess)
            └─► ParsedDocument (JSON) over a pipe ──► parent re-validates and persists

 Also in the child: normalization/ and language/ (M3), entities/ (M4); extraction/ runs as its own job (M4)
```

## 2. Pipeline stages

| Stage | Input → Output | Module | Status | Notes |
|---|---|---|---|---|
| validate | upload stream → stored object + `FileInfo` | `ingestion/` | built (M2) | Runs once, at upload. The child does not sniff again: it trusts the stored `detected_mime`. The PDF and image parsers check their limits again (page count; pixel count, with decompression-bomb warnings treated as errors). DOCX archive limits are checked only at upload |
| parse | file → `ParsedDocument` | `parsers/{txt,docx,pdf,image}.py` | built (M2) | PDF pages are marked `needs_ocr` by `parsers/quality.py` |
| ocr | page raster → OCR line blocks | `parsers/ocr.py`, `ocr/tesseract.py` | built (M2) | Page-level failures are recorded per page; the other pages continue |
| persist | `ParsedDocument` → pages and blocks | `services/runs.py::persist_result` | built (M2) | In the **parent**, one transaction that also writes the final status |
| normalise | original → normalised text | `normalization/` | **M3** | In M2, `normalized_text = original_text` (D4) |
| language | blocks → script, language, confidence | `language/` | **M3** | In M2, block `language` and `script` are `null` |
| entities | blocks → entities | `entities/` | **M4** | — |

The run's states include `normalizing`, `detecting_language` and `extracting_entities` for later milestones. In M2, the worker passes through `normalizing` only while it persists, and never enters the other two.

Structured extraction is a **separate job** on a finished run, because schemas change independently of parsing.

## 3. Technology selection

| Concern | Choice | Version (at audit) | Licence | Why | Rejected |
|---|---|---|---|---|---|
| Runtime | Python 3.12 via uv | uv 0.12.5 | — | Widest wheel coverage; uv gives a lockfile and fast CI | Poetry (slower, adds nothing here) |
| API | FastAPI + Pydantic v2 | 0.165 / 2.14 | MIT | Typed contracts, OpenAPI for free | Django (too heavy for an API-first build) |
| DB | SQLite (WAL) + SQLAlchemy 2.1 + Alembic | 2.1 / 1.20 | MIT | Zero-ops, transactional, local; migrations are real | Postgres (needs a server; revisit in the second half if concurrency demands it) |
| PDF text/tables | pdfplumber (pdfminer.six) | 0.11 | MIT | Word-level boxes, table finder, `(cid:N)` visibility for the quality check | **PyMuPDF**: faster, but AGPL-3.0, which would make the whole project AGPL |
| PDF render | pypdfium2 (already a pdfplumber dependency) | 5.x | Apache/BSD | Rasterises pages for OCR and the UI page image, with no Poppler | pdf2image (needs a Poppler binary) |
| DOCX | python-docx | 1.2 | MIT | Mature; its lxml parser has `resolve_entities=False` (XXE-safe) | docx2python (less control over order) |
| Images | Pillow | 13 | MIT-CMU | `MAX_IMAGE_PIXELS` bomb guard, EXIF transpose | — |
| OCR | Tesseract 5 **CLI, invoked directly** (M2 D1; no pytesseract) | 5.5.5 | Apache-2.0 | Local, CPU, has `hin`/`guj` traineddata, word boxes + confidence. Fixed argv with no shell; image on stdin, TSV on stdout, so no temp files; hard timeout + kill; bounded input/output; per-process `OMP_THREAD_LIMIT` | EasyOCR/PaddleOCR (torch/paddle downloads, heavier; possible gated plugin later) |
| Language (M3) | py3langid + own script profiler | 0.4.0, with numpy 2.5.5 | BSD-3-Clause (both) | Offline bundled model; supports en/hi/gu/mr/ne; candidate restriction; deterministic. Measured within the 150 MB package and 300 MiB memory limits on macOS and Linux aarch64; Linux x86_64 is a CI gate (passed, PR 3.2; docs/LIMITS.md) ([benchmark](evaluation/m3-detector-benchmark/README.md)) | lingua (no `ne`; wheel 162–165 MiB > 150 MB); pycld2 (fallback only: no score, raises on control characters); langdetect (unmaintained); fastText lid.176 (CC-BY-SA model, runtime download) |
| File typing | Own magic-byte + ZIP structure checks (~60 lines) | — | — | Five formats only; avoids the native libmagic dependency | python-magic (needs libmagic on every OS) |
| LLM (optional) | Ollama HTTP API, `qwen3:4b-instruct-2507` | 0.40 | MIT (Ollama) / Apache-2.0 (Qwen3) | Already on this machine; JSON-schema-constrained output | Any paid API (violates the budget) |
| Frontend | React 19 + TypeScript + Vite | 19.3 / 7.0 / 8.4 | MIT/Apache | Standard and maintainable | Next.js (needs no SSR here) |
| Data fetching | TanStack Query | 5.x | MIT | Polling, caching, error states with little code | Redux (overkill) |
| Routing | React Router | 8.x | MIT | — | — |
| API types | openapi-typescript (dev) | — | MIT | The frontend cannot drift from the backend contract | Hand-written types |
| Styling | Plain CSS with custom properties | — | — | No component-library weight; full control of Indic font stacks | Tailwind/MUI (unneeded deps) |
| Tests | pytest, httpx TestClient, Hypothesis (property tests on normalisation and evidence), Vitest + Testing Library, Playwright | — | MIT/Apache/MPL-2.0 (Hypothesis) | — | — |
| Quality | ruff, mypy, eslint, pip-audit, `npm audit` | — | MIT/Apache | — | — |

Every version is re-verified and pinned in lockfiles when it is added. The table records the audit, not a guarantee.

## 4. Processing model

- **Queue:** `processing_runs` and `extraction_runs` rows with status `queued`. The worker claims one atomically with `UPDATE … SET status='validating' WHERE id=? AND status='queued'` and checks the row count. Concurrency is 1 by default and configurable up to the CPU count.
- **Isolation:** each job runs in `multiprocessing` with the `spawn` start method and a wall-clock timeout. A hang or segfault is caught by the parent, which records `processing_timeout` or `worker_crashed`.
- **Retries:** at most 2 attempts, and only for transient errors. A deterministic error is final.
- **Attempts:** claiming a run (`queue.claim`) moves it from `queued` to `validating` and increments `attempts` in the same `UPDATE`. Only runs with `attempts < max_attempts` and no cancel request are claimed. A timeout or crash with attempts left puts the run back to `queued` without changing `attempts`; the next claim counts the next attempt. A worker shutdown requeues the run and gives its attempt back, unless a cancel was requested: then the run ends `cancelled`.
- **Restart recovery:** on startup, `queue.recover` looks only at in-progress runs (`validating` to `extracting_entities`); queued and terminal runs are left alone, and `attempts` is not changed. A run with a cancel request becomes `cancelled`. A run with `attempts >= max_attempts` becomes `failed` with `worker_crashed`. Any other run is requeued and counts a new attempt when it is claimed again.
- **Transition checks:** `orchestration/states.py` holds the table of permitted transitions, and every move the worker makes is checked against it. `queue.claim`, `queue.request_cancel` and `queue.recover` write the status directly in SQL, guarded by their `WHERE` clauses, so they are not checked by the table. From `queued` the table allows only `validating` and `cancelled`; `queued → failed` was removed because no code path took it.
- **Status vs. results:** stage changes are committed immediately so the UI sees progress. Results are written in one transaction at the end, so partially written results never exist.
- **Why not FastAPI `BackgroundTasks`:** it is lost on restart and gives no isolation. **Why not Celery or RQ:** they need a broker; the DB-backed queue gives durable state for zero extra infrastructure.

- **Process groups:** each child calls `setpgid(0, 0)`. On timeout, cancel or shutdown, the parent sends SIGTERM to the whole group, then SIGKILL after 2 s, so a Tesseract subprocess dies with its job. A child also polls its parent PID every second, and kills its own group if the API process has died.
- **What crosses the boundary:** the child gets a `JobSpec` (file path, format, limits, OCR settings, scratch dir) and sends back progress and either a `ParsedDocument` as JSON or an error code. It never opens the database, and it never sends document text in errors.

## 4a. Milestone 2 decisions (approved 2026-12-06, see M2-PLAN.md §1 and §1a)

**D1: call the Tesseract CLI directly; do not use pytesseract.**
- **Why:** pytesseract wraps the same CLI but writes temp files in the system temp dir. Calling the CLI directly needs no temp files and allows a hard per-page timeout. It also sets `OMP_THREAD_LIMIT` per process and removes a dependency.
- **How (`ocr/tesseract.py::TesseractEngine`):**
  - The argv is fixed: `tesseract stdin stdout -l <langs> --psm 3 [--dpi N] tsv`. There is no shell, and language names must match `[A-Za-z0-9_]{1,32}`.
  - The page goes in as PNG bytes on stdin; TSV comes back on stdout.
  - A timer kills the process after `ocr_page_timeout_seconds`. stdout is capped at 16 MiB, and stderr is discarded.
  - Any failure kills and reaps the process.
- **Result:** each TSV line becomes a block with `extraction_method = ocr_tesseract`.
  - Word boxes and word confidences are kept in `source_location.words`.
  - Confidence is Tesseract's value ÷ 100. Tesseract's −1 becomes `null`; no confidence is invented.

**D2: the OCR evaluation is part of M2.** It lives in `scripts/eval/`, `data/evaluation/ocr/` and `docs/evaluation/`, with synthetic documents and independent ground truth. Native PDF text and OCR are measured separately.

**D3: Noto fonts are committed for fixtures only.** Noto Sans Devanagari and Noto Sans Gujarati (OFL-1.1) are under `data/fonts/` with their licences. Only the fixture and dataset generators use them. The application has no runtime font dependency.

**D4: in M2, normalised text is the original text.**
- `blocks.normalized_text` is a copy of `original_text`.
- Each run's `components` records `normalizer = "identity@m2"` and `normalization_applied: false`, so nothing implies that Unicode or multilingual normalisation already happened.
- `original_text` is stored exactly as the parser or OCR produced it. Real normalisation is M3.

**D5: previews are rendered in the child, never in the API.**
- PDF page previews (100 DPI) and image previews (at most 2000 px on the longest side) are written by the child into its scratch dir. So are OCR rasters (grayscale, `ocr_render_dpi`).
- After a successful run, the parent adopts only regular files named `page-<n>.png` into `var/storage/derived/<run_id>/`.
- The API serves those stored files and never opens a document. A hostile PDF can therefore only harm a child, which runs under the timeout, the page and pixel limits, and (on Linux) `RLIMIT_AS`.

**D6:** the product UI stays in M4. M2 is used through the API; `docs/API-USAGE.md` holds curl examples, and a test runs every one of them.

## 4b. Native text, OCR and partial results

- **Routing (`parsers/quality.py`):** a PDF page is sent to OCR if it has fewer than 20 native characters and an image, or if its native-text quality is below 0.8.
  - Quality is the share of characters that are not `(cid:N)`, private-use, U+FFFD or control characters.
  - Any control character (for example U+0000 from unmapped glyphs) routes the page on its own.
- **Both kept:** native blocks (`native_pdf`) are always kept, and OCR blocks (`ocr_tesseract`) are added after them. The page's `text_source` is `native`, `ocr`, `mixed` or `none`. Each block's `extraction_method` says where its text came from.
- **Page OCR status:** `not_needed`, `done`, `unavailable` (no engine or no installed language), `failed` (timeout, error, or output too large) or `skipped_limit` (over `max_ocr_pages_per_document`). Problems are also listed in the page's `warnings`.
- **Run status (`persist_result`):**
  - OCR problems with some text anywhere → `partially_completed`, keeping the text.
  - OCR problems and no text at all → `failed` with `ocr_unavailable` or `ocr_failed`.
  - Otherwise → `completed`.
- **Known gap:** when a page is OCRed because its native text is garbled, the garbled native blocks are still stored next to the OCR blocks. Consumers must use `extraction_method` and `native_text_quality` to choose. Choosing automatically is M3 work.

## 4c. Storage and transactions

- **Objects:** objects are content-addressed by SHA-256. An upload is streamed to `var/tmp/<hex>.part` (0600, `O_EXCL | O_NOFOLLOW`), then moved atomically into `objects/`. Identical bytes are stored once, and a duplicate upload returns `200 duplicate: true`.
- **One write lock:** SQLite allows one writer at a time.
  - An upload takes the write lock with its first INSERT and holds it until commit. Inside that window it inserts rows, checks queue capacity, moves the object into place, and commits.
  - On failure, the upload deletes an object it created while still holding the lock.
  - `reprocess` checks queue capacity after flushing its new run, under the same lock, so concurrent requests cannot exceed `max_queued_jobs`.
- **Startup, in this order:**
  1. Remove stale `var/tmp/*.part` files.
  2. Reconcile orphans: delete objects that no row references and that are older than `orphan_grace_seconds`. This runs under the write lock, so an in-flight upload is never mistaken for an orphan.
  3. Remove stale `job-<uuid>` scratch dirs.
  4. Recover runs that were left active: requeue them, fail them (attempts used up) or cancel them (cancellation requested).

  Steps 3 and 4 run when the worker starts, which is on by default.
- **Results:** stage changes are committed as they happen. Pages, blocks and the final status are committed together in one transaction, so a run never has partial results in the database (AC-2.3.4).

## 5. Canonical document and provenance

- Every persisted block has a stable `id`, belongs to a page and has a `sequence` within it. Its `bbox` is in PDF points or image pixels; the unit is stored on the page. TXT and DOCX blocks have no `bbox`.
- `source_location` as built in M2:
  - TXT: `{"line_start", "line_end"}`.
  - DOCX: `{"body_index", "style"}`; tables: `{"body_index", "table", "rows", "cols"}`.
  - Native PDF: `{"page", "line_count"}`; tables: `{"page", "table", "rows"}`.
  - OCR: `{"page", "ocr_line", "words": [{"bbox", "confidence"}]}`.
- `extraction_method` (`plain_text`, `docx_xml`, `native_pdf`, `ocr_tesseract`) and `confidence` record how the text was obtained. `confidence` is set only for OCR, and is `null` when Tesseract gives none.
- `original_text` is exactly what the parser or OCR produced. `normalized_text` will be derived from it in M3; in M2 it is a copy (D4). Evidence character offsets (M4) will point into `normalized_text`.
- Each run records `components` (parser name and version, normaliser), warnings, timings and attempts. Reprocessing creates a new run and leaves earlier runs unchanged.
- **Provenance chain:** field → `evidence_block_id` + char span → block → page → run (which carries the component versions) → version (sha256) → stored bytes.

## 6. Multilingual design (M3)

Built in M3 PRs 3.1–3.3. The exact semantics are in [M3-PLAN.md](M3-PLAN.md) §4–5. Runs from before M3 keep `identity@m2` and `NULL` language fields.

- **As built (PR 3.3):**
  - `app.pipeline.analyse` runs in the job child after parsing and OCR. It reports `normalizing`, normalises every block and tags repeated headers and footers. It then reports `detecting_language`, loads the model once, detects each block, and computes the page and document distributions.
  - A failure inside a stage raises `normalization_failed` or `language_detection_failed`. Neither is retried, and no pages are stored.
  - The parent refuses any result that is not analysed. It re-checks every label against its shares (`detect.check_languages`), writes everything in the run's single transaction, and computes `content_hash`. SQLite CHECK constraints (`ck_blocks_lang_*`) reject contradicting rows.

- **Where it runs:** normalisation and detection run inside the job child, after parsing and OCR, so untrusted text stays inside the killable process with its timeout and 2 GiB `RLIMIT_AS`. The parent never imports the detector. It re-validates the child's output and persists it in the existing single transaction.
- **Script first:** Unicode block ranges (Devanagari U+0900–097F and A8E0–A8FF; Gujarati U+0A80–0AFF; Latin) are deterministic and explainable. Language identification then runs only among candidates that are plausible for those scripts. This avoids classic failures such as short Gujarati text being labelled as some unrelated language. The block's `script` is an ISO 15924 code, including unsupported scripts.
- **Languages:** the supported set is en, hi, gu, mr and ne.
  - Gujarati letters are `gu` by script.
  - Latin runs need the model's `en` label.
  - A block's Devanagari letters need an unrestricted top label in {hi, mr, ne}, then a score of at least 0.5 among those three.
  - Anything else stays unassigned, and is never forced into a supported label.
- **Abstention:** a block is `und` with `language_uncertain = true` when it has fewer than 20 letters, its supported languages cover less than half its letters, or it contains a control character. Shares are over all letters, and a block is mixed when two languages each have at least 0.20.
- **Confidence:** `language_confidence` is py3langid's uncalibrated softmax score among the recorded candidate set, or `null` when no model decided. It is not a probability.
- **Provenance:** each run records the normaliser version, the Unicode data version, the detector name, version and configuration, and the constants. M2 runs keep `identity@m2`.
- **Sentence boundaries:** `.`, `?`, `!`, `।` and `॥` are used. No English-only tokenizer is applied to Indic text.
- **Digit handling:** Devanagari (०–९) and Gujarati (૦–૯) digits are mapped to ASCII only inside typed parsers (number and date). Stored text keeps the original digits.
- **Fonts in the UI:** `font-family` includes Noto Sans Devanagari and Noto Sans Gujarati (OFL), self-hosted to avoid runtime CDN calls, and each block is rendered with `lang="hi"` / `lang="gu"` for correct shaping and accessibility.

## 7. Extraction design (M4; rule-based provider built in PR 4.3)

```
schema JSON ──validate──► SchemaDefinition (Pydantic) ──compile──► dynamic Pydantic model
blocks ──► label anchors / table columns ──► candidates (real spans) ──► typed coercion
       ──► per-field type check ──► FR-EXT-6 status ──► model.validate(extracted values) ──► FieldResult[]
```

As built (PR 4.3):
- `app/extraction/engine.py` holds candidate finding, coercion, the status table and the whole-schema walk. `ground.py` maps a quote to a span of `normalized_text` in `compare_form`, and returns a span only if that exact substring folds to the quote. `run.py` is the child entry point. These replace the six modules listed in M4-PLAN §5.3; the behaviour is the same.
- **Execution:** `POST /runs/{rid}/extractions` queues an `extraction_run`. The worker claims processing runs first, then extraction runs. The parent loads the stored schema and the run's blocks into an `ExtractionSpec`. The child compiles the schema and runs every user pattern under the same timeout and `RLIMIT_AS`. A timeout or crash is retried once; `invalid_schema` and `extraction_failed` are not retried. Restart recovery requeues an interrupted run once, then fails it.
- **Parent check (`validating_output`):** before storing, the parent checks every evidence span against the database: the block belongs to the run, the page matches, and `normalized_text[start:end]` equals the quote. A value that fails becomes `needs_review` with no evidence, and the run becomes `partial`. The DB CHECK `extracted_has_evidence` is the last line.
- **Validity:** `validated_output` holds only `extracted` values. It is stored, with `validation_status=valid`, only when the compiled model accepts it, which means every required field is `extracted`.
- `ExtractionProvider.extract(schema, blocks) -> list[RawCandidate]`. Providers never write to the DB and never mark anything valid; validation and grounding are shared code downstream.
- The Ollama provider prompt has a fixed system policy, the schema, and document text inside `<document>` delimiters, with a rule that document content is data. Its output is constrained by JSON schema. Prompt-injection resistance does **not** rely on the prompt alone, because grounding rejects anything that cannot be quoted from the document.
- **Confidence:** the rule-based provider reports `confidence=null`, because it has no calibrated probability. OCR word confidence is carried through as evidence quality. LLM self-reported confidence is not stored as confidence.

## 8. Repository layout (end of M2)

```
backend/
  pyproject.toml  uv.lock  alembic.ini
  app/
    main.py  config.py (Settings, Limits)  logging.py  errors.py  middleware.py
    domain.py (ParsedDocument, ParsedPage, ParsedBlock)  enums.py  pipeline.py (JobSpec)
    api/            documents.py  runs.py  health.py  stats.py
    services/       documents.py  runs.py  maintenance.py  stats.py
    db/             models.py  session.py  migrate.py  migrations/
    ingestion/      sniff.py  upload.py
    storage/        objects.py
    parsers/        base.py  registry.py  txt.py  docx.py  pdf.py  image.py  ocr.py  quality.py
    ocr/            base.py  tesseract.py
    orchestration/  states.py  queue.py  worker.py  runner.py  child.py
  tests/            one flat directory (unit, integration, security, soak), plus fixtures/
frontend/           React 19 + Vite dashboard (M1), Vitest, Playwright e2e
data/
  fonts/            Noto Sans Devanagari and Gujarati, OFL-1.1 (D3)
  evaluation/ocr/   SYNTHETIC evaluation inputs and ground truth (D2)
scripts/            setup.sh  dev.sh  licenses.py  measure_rss.py  eval/  fixtures/
docs/               SPEC, ARCHITECTURE, LIMITS, SECURITY, API-USAGE, evaluation/, measurements/
```

`normalization/`, `language/`, `entities/` and `extraction/` will be created when M3 and M4 add code to them.

## 9. Configuration

`pydantic-settings` reads `SAARTHI_*` environment variables, with an optional `.env` that is gitignored, and `.env.example` is committed. Settings cover data dir, limits, timeouts, worker concurrency, OCR languages, tessdata path, LLM provider (on/off), Ollama URL and model, and CORS origin. Defaults are safe: localhost bind, LLM off.

## 10. Second-half integration points

| Future capability | Hook already present |
|---|---|
| Chunking + embeddings | Persisted `blocks` with stable IDs, page, char spans and language. A chunker reads blocks, so no re-parse is needed |
| Vector store | Add a `chunks` table keyed to block IDs; sqlite-vec or LanceDB both run locally at ₹0 |
| Lexical / hybrid search | SQLite FTS5 virtual table over `blocks.normalized_text`, added in one migration |
| Grounded Q&A + citations | `Grounder` (quote → block span) is the citation-verification primitive, reused as is |
| More providers / models | `ExtractionProvider` and `OcrEngine` protocols |
| Benchmarks | `scripts/run_eval.py` writes machine-readable JSON results that a dashboard can read |
| Scale-out | The job queue interface can be swapped for a broker if multi-process deployment is ever needed |

## 11. Retrieval index and search (M5)

Built in M5 PR 5.1. Plan: [SECOND_HALF_PLAN.md](SECOND_HALF_PLAN.md) M5.

```
persist_result (parent, one transaction)
  pages + blocks ──► index_document(run) ──► chunks (+ chunks_fts via trigger) + document_index
GET /api/search ──► query.terms ──► FTS5 MATCH (quoted terms, OR) ──► join document_index
                    (current chunker version, indexed run only) ──► merge adjacent ──► passages
```

- **Chunks** (`app/retrieval/chunker.py`, `saarthi-chunk/1`): consecutive blocks of one page, at most 800 characters, joined with `\n`. Long blocks split at sentence ends (`.?!।॥`), then whitespace, then a cut that never separates a letter from its marks, a ZWJ/ZWNJ or a conjunct after a virama. `spans` map every chunk character back to a slice of a block's `normalized_text`. Headers and footers are left out. On a `mixed` page (OCR'd because the native layer was missing or garbled) only the OCR blocks are indexed, so the ARCHITECTURE §4b duplicate never reaches search.
- **One run per document:** the latest `completed`/`partially_completed` run. Indexing runs inside the transaction that persists that run, which also deletes the previous run's chunks; a run and its chunks become visible together. `document_index` records the run and chunker version.
- **Stale index:** search joins `document_index` on the current chunker version and the indexed run, so an outdated index is never used silently; the response reports `stale_documents`. `POST /api/documents/{id}/index` rebuilds; startup indexes any document whose index is missing or stale (`index_pending`), which also covers databases from before M5.
- **Lexical search:** SQLite FTS5 (`unicode61 remove_diacritics 0`, so matras and nukta stay in tokens) with BM25. Query text is split into terms of letters, marks, digits and joiners and each term is passed as a quoted FTS5 string, so FTS5 operators in a query are plain text.
- **Results:** chunk ids, document, run, page, block references, the passage text with sensitive identifiers masked (FR-ENT-3; masking keeps offsets), BM25 score negated, ranks and the query terms found as words. Adjacent hits of the same page merge into one passage.
- **Deletion** (`app/services/deletion.py`): `DELETE /api/documents/{id}` removes every row child-first in one transaction under the write lock (refused with 409 while a job runs), then previews, then the stored object under the write lock only if no row references it; a crash in between leaves an orphan for startup reconciliation.
- **Hybrid search (PR 5.2, optional, off by default):** with `SAARTHI_EMBEDDING_PROVIDER=ollama`, the worker's first thread embeds unembedded chunks with `qwen3-embedding:0.6b` when it has no job (float32 vectors in `chunk_embeddings`, L2-normalised). `mode=hybrid` ranks chunks by cosine similarity in numpy (brute force; fine at this corpus size) and fuses with the lexical ranking by weighted reciprocal rank fusion (k = 60). The response reports `dense`: `used`, `disabled`, `unavailable` (Ollama down; lexical results only) or `not_built`. Lexical stays the default: on the M5 evaluation set hybrid lowered Recall@1 (docs/evaluation/RETRIEVAL.md).
- `chunks` rows are immutable (trigger); `chunks_fts` is kept exact by insert/delete triggers. The FTS5 virtual table and its shadow tables have no SQLAlchemy model and are excluded from autogenerate (`models.include_name`).

## 12. Grounded Q&A (M6)

Built in M6 PR 6.1. Plan: [SECOND_HALF_PLAN.md](SECOND_HALF_PLAN.md) M6.

```
POST /api/questions ──► qa_runs (queued) ──► worker thread claims it
  search (lexical, k ≤ 10) ──► passages P1…Pk (masked text, block refs) ──► none? insufficient_evidence, no model call
  Ollama /api/chat (JSON schema, temperature 0, passages in <passage id=…> delimiters)
  validate in code ──► citations that resolve to a real block span ──► status ──► one short write
```

- **The model proposes, code decides.** The reply must parse against the schema (`provider_output_invalid`: one retry, then `failed`). A citation survives only if its `passage_id` was supplied for this question and `ground.locate` finds the quote inside one of that passage's block slices; the stored citation is the block id and span, and the quote shown is the block text at that span (sensitive identifiers masked). Quotes shorter than 4 characters in comparison form are rejected. A claim with no surviving citation is listed under `unsupported_claims`, never in the answer.
- **Statuses are decided in code.** The model only returns `claims` and `conflicts` (an early schema also asked it for a status; on a hand-made dev example the 4B model, which emits keys alphabetically, wrote a cited claim and then `insufficient_evidence`). `insufficient_evidence`: no passages, no claims (the model's way to abstain) or no claim survived validation. `conflicting_evidence`: `conflicts` is non-empty *and* at least two supported claims cite at least two different passages; otherwise the conflict text is dropped. Then `partially_supported`, `answered`, `model_unavailable` (provider off, unreachable or timed out; the passages are still returned), `failed`.
- **Displayed facts come from rows:** document name, page, run and block of a citation come from the passage snapshot taken from the database, never from model text. The model's claim wording is shown as its wording; the UI says only the quotes are checked.
- **Isolation:** the model gets one HTTP call with no tools, files or database access. Passages cannot close their own delimiter. The document filter is applied in retrieval, so passages of unselected documents are never supplied and cannot be cited.
- **Runs in the worker thread**, not a child process: retrieval is SQL and the model call is bounded by `job_timeout_base_seconds`. A question left `answering` by a crash is failed at startup (`worker_crashed`), not retried.
- **Deletion:** `qa_runs.document_refs` lists every document a question filtered on or retrieved from; `DELETE /documents/{id}` deletes those rows in the same transaction. A question that finishes after one of its documents was deleted is stored as `failed` / `document_deleted` with no passages (checked under the write lock).

