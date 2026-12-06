# Architecture

Status: **DRAFT — awaiting review**.

## 1. Shape: modular monolith

There is one FastAPI process, one SQLite file and one directory of stored files. A background worker thread lives inside the API process. Each risky job (parse, OCR, extraction) runs in a short-lived child process with a timeout.

Kafka, Celery, Redis and microservices are not used. A single local operator does not justify their operational cost. Every boundary below is a Python module interface, so any of them can become a separate service later without a rewrite.

```
 Browser (React SPA)
      │ REST/JSON
      ▼
 FastAPI ── api/ (routes: validate → call service → map result)
      │
      ├── services/        use cases: upload, reprocess, extract, review, stats
      │     │
      │     ├── ingestion/     stream → size cap → sha256 → sniff → validate → store
      │     ├── storage/       content-addressed object store (var/storage/objects/ab/<sha>)
      │     └── db/            SQLAlchemy models, repositories, Alembic migrations
      │
      └── orchestration/   job queue (SQLite rows) + worker thread
            │ spawns child process per job (timeout, kill on cancel)
            ▼
        pipeline (pure functions over Pydantic models)
          parsers/ ──► ocr/ ──► normalization/ ──► language/ ──► entities/
                                                         │
          extraction/ (schema compile → provider → coerce → validate → ground)
```

## 2. Pipeline stages

| Stage | Input → Output | Module | Notes |
|---|---|---|---|
| validate | stored file → `FileInfo` | `ingestion/sniff.py` | Re-checks the stored file; does not trust the upload-time result |
| parse | file → `ParsedDocument` | `parsers/{pdf,docx,txt,image}.py` | Pages are marked `needs_ocr` here |
| ocr | pages needing OCR → OCR blocks | `ocr/tesseract.py` | Page-level failures are recorded per page |
| normalise | original → normalised text, header/footer tags | `normalization/` | Script-aware rules |
| language | blocks → script, lang, confidence, mix | `language/` | Script profile + lingua |
| entities | blocks → entities | `entities/` | Deterministic, checksum-validated |
| persist | everything → DB in **one transaction per run** | `services/runs.py` | A run is either fully written or not at all; its status is written separately |

Structured extraction is a **separate job** on a finished run, because schemas change independently of parsing.

## 3. Technology selection

| Concern | Choice | Version (at audit) | Licence | Why | Rejected |
|---|---|---|---|---|---|
| Runtime | Python 3.12 via uv | uv 0.12.5 | — | lingua needs ≥3.12; uv gives a lockfile and fast CI | Poetry (slower, adds nothing here) |
| API | FastAPI + Pydantic v2 | 0.165 / 2.14 | MIT | Typed contracts, OpenAPI for free | Django (too heavy for an API-first build) |
| DB | SQLite (WAL) + SQLAlchemy 2.1 + Alembic | 2.1 / 1.20 | MIT | Zero-ops, transactional, local; migrations are real | Postgres (needs a server; revisit in the second half if concurrency demands it) |
| PDF text/tables | pdfplumber (pdfminer.six) | 0.11 | MIT | Word-level boxes, table finder, `(cid:N)` visibility for the quality check | **PyMuPDF**: faster, but AGPL-3.0, which would make the whole project AGPL |
| PDF render | pypdfium2 (already a pdfplumber dependency) | 5.x | Apache/BSD | Rasterises pages for OCR and the UI page image, with no Poppler | pdf2image (needs a Poppler binary) |
| DOCX | python-docx | 1.2 | MIT | Mature; its lxml parser has `resolve_entities=False` (XXE-safe) | docx2python (less control over order) |
| Images | Pillow | 13 | MIT-CMU | `MAX_IMAGE_PIXELS` bomb guard, EXIF transpose | — |
| OCR | Tesseract 5 **CLI, invoked directly** (M2 D1; no pytesseract) | 5.5.5 | Apache-2.0 | Local, CPU, has `hin`/`guj` traineddata, word boxes + confidence. Fixed argv with no shell; image on stdin, TSV on stdout, so no temp files; hard timeout + kill; bounded input/output; per-process `OMP_THREAD_LIMIT` | EasyOCR/PaddleOCR (torch/paddle downloads, heavier; possible gated plugin later) |
| Language | lingua-language-detector + own script profiler | 2.2 | Apache-2.0 | Offline, supports hi/gu/mr/ne, gives confidence values and multi-language spans | fastText lid.176 (CC-BY-SA model, package archived); langdetect (unmaintained, non-deterministic) |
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
- **Restart recovery:** on startup, runs in non-terminal states increment `attempts` and are requeued, or failed if they have used all attempts.
- **Status vs. results:** stage changes are committed immediately so the UI sees progress. Results are written in one transaction at the end, so partially written results never exist.
- **Why not FastAPI `BackgroundTasks`:** it is lost on restart and gives no isolation. **Why not Celery or RQ:** they need a broker; the DB-backed queue gives durable state for zero extra infrastructure.

## 4a. Milestone 2 decisions (approved 2026-12-06, see M2-PLAN.md)
- **D1:** OCR calls the Tesseract CLI directly, as above.
- **D4:** in M2, `normalized_text` equals `original_text`, recorded as `components.normalizer = "identity@m2"` and `normalization_applied: false`. Real normalisation is M3.
- **D5:** page previews (100 DPI PNG) and OCR rasterisation run **only** inside the worker child. They are stored as derived files under `var/storage/derived/<run_id>/`. The API serves stored files and never opens a PDF.
- **D3:** the Noto Sans Devanagari and Gujarati fonts (OFL-1.1) are committed under `data/fonts/` for fixture generation only. There is no runtime font dependency.
- **D2/D6:** the OCR evaluation lives in M2; the product UI stays in M4.

## 5. Canonical document and provenance

- Every persisted block has a stable `id`, `page_number` and `sequence`. Its `bbox` is in PDF points or image pixels, with the unit stored on the page. Its `source_location` depends on the format: `{"pdf_page": 3}`, `{"docx_body_index": 17, "table": 2, "row": 1, "col": 0}` or `{"txt_line_start": 40, "txt_line_end": 44}`.
- `original_text` is exactly what the parser or OCR produced. `normalized_text` is derived from it, and evidence character offsets point into `normalized_text`.
- **Provenance chain:** field → `evidence_block_id` + char span → block → page → run (which carries the component versions) → version (sha256) → stored bytes.

## 6. Multilingual design

- **Script first:** Unicode block ranges (Devanagari U+0900–097F and A8E0–A8FF; Gujarati U+0A80–0AFF; Latin) are deterministic and explainable. Language identification then runs only among candidates that are plausible for those scripts. This avoids classic failures such as short Gujarati text being labelled as some unrelated language.
- **Sentence boundaries:** `.`, `?`, `!`, `।` and `॥` are used. No English-only tokenizer is applied to Indic text.
- **Digit handling:** Devanagari (०–९) and Gujarati (૦–૯) digits are mapped to ASCII only inside typed parsers (number and date). Stored text keeps the original digits.
- **Fonts in the UI:** `font-family` includes Noto Sans Devanagari and Noto Sans Gujarati (OFL), self-hosted to avoid runtime CDN calls, and each block is rendered with `lang="hi"` / `lang="gu"` for correct shaping and accessibility.

## 7. Extraction design

```
schema JSON ──validate──► SchemaDefinition (Pydantic) ──compile──► dynamic Pydantic model
blocks ──► CandidateFinder (labels/patterns/tables) ──► Provider ──► raw candidates
raw candidates ──► typed coercion ──► model.validate ──► Grounder (verify quote ∈ block) ──► FieldResult[]
```

- `ExtractionProvider.extract(schema, blocks) -> list[RawCandidate]`. Providers never write to the DB and never mark anything valid; validation and grounding are shared code downstream.
- The Ollama provider prompt has a fixed system policy, the schema, and document text inside `<document>` delimiters, with a rule that document content is data. Its output is constrained by JSON schema. Prompt-injection resistance does **not** rely on the prompt alone, because grounding rejects anything that cannot be quoted from the document.
- **Confidence:** the rule-based provider reports `confidence=null`, because it has no calibrated probability. OCR word confidence is carried through as evidence quality. LLM self-reported confidence is not stored as confidence.

## 8. Repository layout (planned)

```
backend/
  pyproject.toml  uv.lock  alembic.ini
  app/
    main.py  config.py  logging.py  errors.py
    api/            routes per resource
    services/       use cases
    db/             models.py  session.py  migrations/
    ingestion/      sniff.py  limits.py  upload.py
    storage/        objects.py
    parsers/        base.py  pdf.py  docx.py  txt.py  image.py
    ocr/            base.py  tesseract.py
    normalization/  text.py  layout.py
    language/       scripts.py  detect.py
    entities/       patterns.py  checksums.py  extract.py
    extraction/     schema.py  compile.py  providers/{rule_based,ollama}.py  grounding.py
    orchestration/  states.py  queue.py  worker.py
    domain.py       canonical Pydantic models (ParsedDocument, …)
  tests/  unit/  integration/  security/  multilingual/
frontend/
  src/  app/  pages/  components/  api/ (generated types + client)  styles/
  tests/  e2e/
data/
  fixtures/        small committed test inputs (synthetic, labelled)
  evaluation/      evaluation documents + ground truth (separate from fixtures)
scripts/           setup.sh  gen_fixtures.py  run_eval.py
docs/
```

Packages are created only when their milestone adds real code to them.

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
