# Saarthi AI: architecture (as built at the end of M4, the first-half freeze)

This is the interview-level walkthrough. The maintained reference is [docs/ARCHITECTURE.md](../ARCHITECTURE.md); limits and measurements are in [docs/LIMITS.md](../LIMITS.md). Module paths are relative to `backend/app/`. The code was written with AI coding assistance under the author's specification and direction; the author reviewed the acceptance evidence (see PROJECT-SUMMARY).

## 1. Shape: a modular monolith

```mermaid
flowchart LR
    UI["React UI: library, detail,<br/>extraction review, schemas"] -->|"/api"| MW
    CLI["curl / Swagger"] -->|"/api"| MW
    subgraph API["API process (uvicorn + FastAPI)"]
        MW["middleware.py<br/>request ID, Origin check,<br/>body cap, upload cap"] --> R["api/ routes (thin)"]
        R --> S["services/<br/>documents, runs, maintenance, stats"]
        S --> ING["ingestion/<br/>stream, sha256, sniff"]
        S --> SCH["extraction/schema.py<br/>schema compiler"]
        S --> DB[("SQLite, WAL<br/>SQLAlchemy + Alembic")]
        S --> ST[["storage/objects.py<br/>var/storage/objects, derived"]]
        W["orchestration/worker.py<br/>worker threads"] --> DB
        W --> RUN["runner.py<br/>spawn, deadline, kill group"]
    end
    RUN -->|"JobSpec"| CH
    subgraph CHILD["Child process (own process group, one per run)"]
        CH["child.py → pipeline.process"] --> P["parsers/<br/>txt, docx, pdf, image"]
        P --> O["parsers/ocr.py → ocr/tesseract.py"]
        CH --> N["normalization/, language/ (M3)<br/>entities/ (M4)"]
        CH --> X["extraction/run.py (M4 job)<br/>engine.py rules + ground.py"]
    end
    X -.->|"optional, loopback only"| OL["Ollama<br/>qwen3:4b-instruct"]
    O -->|"PNG on stdin, TSV on stdout"| T["tesseract CLI"]
    CH -->|"ParsedDocument JSON over a pipe"| RUN
```

**Why a monolith:**
- There is one local operator and the budget is ₹0. Redis, Celery, Kafka or Postgres would each add a server to run without solving a real problem here.
- Every boundary is a Python module interface: services, the parser protocol, the `OcrEngine` protocol and the queue. Any of them can be split out later.

**Why SQLite:**
- Zero operations, transactional, a single file.
- WAL mode with `busy_timeout` 5000 ms suits one writer at a time.
- The design leans on its single write lock deliberately (§6).

## 2. Request and job lifecycle

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API (services)
    participant D as SQLite
    participant W as Worker thread
    participant K as Child process
    participant T as tesseract
    C->>A: POST /api/documents (multipart)
    A->>A: stream to var/tmp/<hex>.part, size cap, sha256, sniff type
    A->>D: INSERT document/version/run (takes the write lock)
    A->>D: check queue capacity (still under the lock)
    A->>A: move object into objects/<ab>/<sha256>
    A->>D: COMMIT
    A-->>C: 201 {document, version, run: queued}
    W->>D: claim: UPDATE ... SET status='validating' WHERE status='queued'
    W->>D: status = parsing (committed at once)
    W->>K: spawn with JobSpec (file path, limits, OCR settings, scratch dir)
    K->>T: per page needing OCR: PNG on stdin
    T-->>K: TSV on stdout
    K-->>W: progress (ocr_pages extends the deadline)
    K-->>W: result: ParsedDocument as JSON
    W->>W: adopt page-<n>.png previews, delete scratch dir
    W->>D: re-validate, then insert pages + blocks + final status in ONE transaction
    C->>A: GET /api/runs/{id}, /pages, /pages/{n}, /pages/{n}/image
```

## 3. Run states

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> validating: claimed
    queued --> cancelled: cancel before start
    validating --> parsing
    parsing --> ocr_processing: child reports OCR
    parsing --> normalizing: result received
    ocr_processing --> normalizing: result received
    normalizing --> completed
    normalizing --> partially_completed: OCR problem, some text kept
    normalizing --> failed: OCR problem, no text
    parsing --> failed: error code, internal error, or timeout/crash with no attempts left
    ocr_processing --> failed: error code, internal error, or timeout/crash with no attempts left
    parsing --> queued: timeout/crash with attempts left, shutdown without a cancel request, or restart recovery
    ocr_processing --> queued: timeout/crash with attempts left, shutdown without a cancel request, or restart recovery
    parsing --> cancelled
    ocr_processing --> cancelled
```

- **Permitted transitions:** the table in `orchestration/states.py`. From an active stage it allows moving forward, ending in any terminal state, or going back to `queued` for a retry. From `queued` it allows only `validating` and `cancelled`.
- **Checked transitions:** every move the worker makes goes through `check_transition`. Claiming (`queue.claim`), cancelling a queued run (`queue.request_cancel`) and restart recovery (`queue.recover`) write the status directly in SQL, guarded by `WHERE` clauses, so the table does not check them.
- **Exercised transitions:** the diagram shows only moves the code makes. A queued run is only claimed or cancelled; restart recovery and the worker's internal-error handler act only on in-progress runs. The table used to permit `queued → failed`, which nothing used; it was removed and a test now rejects it.
- `validating` is committed when a run is claimed. Restart recovery and the internal-error handler can therefore also end a `validating` run: requeued, `failed` (`worker_crashed` or `internal_error`) or `cancelled`. Those three edges are left out of the diagram for readability.
- After parsing, the child reports `normalizing` and `detecting_language` (M3), then `extracting_entities` (M4); the worker records each stage with its duration.
- **Extraction runs** are separate jobs with their own table: `queued → extracting → validating_output → completed | failed`, with retry back to `queued` (`orchestration/states.py`). They run in the same spawned, time-limited child.

## 4. Process isolation, timeouts and cancellation

- **Spawn child:** a fresh interpreter for every run (`runner.py`). It inherits no database handles or threads, never opens the database, and reports only through a one-way pipe.
- **Process group:** the child calls `setpgid(0, 0)`. The parent always signals the whole group (`killpg`): SIGTERM, then SIGKILL after 2 s, then it reaps the child. So a Tesseract subprocess dies with its job.
- **Deadline:** `job_timeout_base_seconds` (120), plus 15 s for each OCR page the child reports, capped at 1 800 s. When it expires: outcome `timeout` → requeued while `attempts < max_attempts` (2) → then `failed / processing_timeout`. A crash becomes `worker_crashed` and follows the same retry rule. Deterministic error codes are never retried.
- **Cancellation:** `POST /runs/{id}/cancel` sets `cancel_requested`. A queued run is cancelled at once. For a running job, the worker polls every 0.5 s and kills the group.
- **Parent death:** a thread in the child checks its parent PID every second. If the API process was killed, the child kills its own group. Verified in the gate with SIGKILL to the API during OCR.
- **Memory:** `RLIMIT_AS` = 2 GiB on Linux. macOS does not enforce it, so the timeout and the page and pixel limits are the backstop there.
  - Measured job bound (child + Tesseract) on macOS: up to 442 MiB in M2, 585 MiB with the M3 and M4 stages and rule extraction (LIMITS.md).
- **Gate finding (PR #15):**
  - With 2 workers, a requeued retry could be claimed before the first worker had deleted `var/tmp/job-<run id>`.
  - The scratch dir is now deleted before the requeue is committed.

## 5. Parsers, native text and OCR

**Common contract:**
- Each parser implements `DocumentParser.supports(spec)` and `parse(spec, report)`, and returns a format-independent `ParsedDocument` (`domain.py`).
- `parsers/registry.py` picks the parser from the type detected at upload.

| Format | Parser | Blocks | `source_location` |
|---|---|---|---|
| TXT | `txt.py` (UTF-8 or a UTF-16 BOM, strict; otherwise `invalid_encoding`) | paragraphs split at blank lines, `plain_text` | `line_start`, `line_end` |
| DOCX | `docx.py` (python-docx; lxml does not resolve entities) | headings, paragraphs and tables in body order, `docx_xml` | `body_index`, `style`; tables `table`, `rows`, `cols` |
| PDF | `pdf.py` (pdfplumber for words and tables, pypdfium2 for rendering) | paragraphs grouped from text lines, and tables; `native_pdf`; bbox in points | `page`, `line_count`; tables `page`, `table`, `rows` |
| PNG/JPEG | `image.py` (Pillow; pixel limits re-checked, decompression-bomb warnings treated as errors, EXIF transpose) | OCR lines | see OCR |
| OCR (PDF and image) | `ocr.py` + `ocr/tesseract.py` | lines, `ocr_tesseract`, confidence 0–1 or `null` | `page`, `ocr_line`, `words[{bbox, confidence}]` |

**PDF routing (`parsers/quality.py`):**
- A page goes to OCR if it has fewer than 20 native characters and contains an image, or if its native-text quality is below 0.8.
- **Quality:** the share of characters that are not `(cid:N)`, private-use, U+FFFD or control characters.
- **Any control character routes the page on its own.** This rule came from the evaluation: Chromium-made Hindi and Gujarati PDFs contain U+0000 that the original check ignored.

**Both sources kept:**
- Native blocks are always kept, and OCR blocks are added after them.
- The page records `text_source`: `native`, `ocr`, `mixed` or `none`.
- Every block records its own `extraction_method`, so native and OCR text are never confused.

**Tesseract (decision D1, instead of pytesseract):**
- **Command:** `tesseract stdin stdout -l <langs> --psm 3 [--dpi N] tsv`, as a fixed argv with no shell.
- **Inputs are validated:** language names must match `[A-Za-z0-9_]{1,32}`.
- **Limits:** a per-page timer kills the process after 60 s, stdout is capped at 16 MiB, stderr is discarded, and `OMP_THREAD_LIMIT` is set per process.
- **Why not pytesseract:** it writes temp files and wraps the same CLI. The direct approach needs no temp files, gives a hard timeout per page and has one dependency fewer.

**Page OCR status and run status:**
- Each page gets `not_needed`, `done`, `unavailable`, `failed` or `skipped_limit` (over `max_ocr_pages_per_document`, 100).
- OCR problems with some text anywhere → `partially_completed`, text kept.
- OCR problems with no text at all → `failed`, with `ocr_unavailable` or `ocr_failed`.

**Previews (D5):**
- PDF page previews (100 DPI), image previews (≤ 2000 px) and OCR rasters are produced only inside the child.
- The parent adopts only regular files named `page-<n>.png`.
- The API serves stored files and never opens a document.

## 6. Storage, transactions and concurrency

- **Objects** are content-addressed: `var/storage/objects/<2 hex>/<sha256>`. Staging files are `var/tmp/<32 hex>.part`, mode 0600, created with `O_EXCL | O_NOFOLLOW`.
- **Uploads under one write lock:** the version INSERT takes SQLite's write lock and holds it until commit. Inside that window: queue-capacity check → object move → commit. On failure, an object this request created is deleted while the lock is still held.
- **Reprocess:** `services/runs.py::reprocess` flushes its new run before checking capacity, under the same lock. A soak test found 12 runs accepted against a cap of 10 before this fix (PR #13).
- **Upload cap:** `middleware.py` counts in-flight uploads under a thread lock and answers `429 too_many_uploads` **before reading the body**. A `finally` releases the slot on every path, including client disconnects.
- **Results:** pages, blocks and the final status are written in one transaction in the parent, after the child's JSON has been re-validated with Pydantic. A run never has partial rows (AC-2.3.4).
- **Provenance chain:** block → page → run (parser name and versions, `normalizer=identity@m2`, warnings, timings, attempts) → version (sha256) → stored bytes. Reprocessing makes a new run and leaves old runs unchanged.

## 7. Startup recovery and orphan cleanup

```mermaid
flowchart TD
    A[lifespan start] --> B["sweep var/tmp: only ^[0-9a-f]{32}.part, no recursion"]
    B --> C["reconcile orphans under the SQLite write lock"]
    C --> D{"worker enabled?"}
    D -->|yes| E["remove stale job-&lt;uuid&gt; scratch dirs"]
    E --> F["recover runs: requeue / fail when attempts used / cancel if requested"]
    F --> G[start worker threads]
    D -->|no| H[serve API only]
```

**Orphan reconciliation (`services/maintenance.py`):**
- **Candidates:** objects that no `document_versions.storage_key` references **and** whose mtime is older than `orphan_grace_seconds` (default 1 h).
- **Locking:** it first takes the write lock with a no-op `UPDATE`. An upload holds that lock from its INSERT to its commit, so an object it is moving into place is never treated as an orphan.
- **What it never touches:** symlinks, other names, directories and anything outside `objects/` are skipped. Failures are logged and never block startup.

## 8. Error handling and security

- **One error envelope:** `{"error": {"code", "message", "details", "request_id"}}` with stable codes (SPEC §7). Messages never contain paths, stack traces or document text. Logs carry IDs, codes and timings only.
- **Origin check:** cross-origin writes get `403 forbidden_origin` before the body is read.
- **Threat model:** SECURITY.md threats T1–T8 and T16 each have an end-to-end test (`tests/test_security_suite.py`):
  - path traversal
  - MIME and extension spoofing
  - oversized files
  - ZIP and image bombs
  - hostile PDFs
  - macro files
  - XXE
  - queue flooding

## 9. Multilingual layer (M3) and inferred language (M4)

- `normalization/text.py`: NFC, removal of a fixed set of invisible characters, Latin-only line reflow. **`original_text` is always kept**; ZWJ, ZWNJ and Indic combining marks are never stripped. A compare form (NFKC, casefold, folded whitespace) is used only for matching.
- `language/`: a script profiler plus the py3langid detector, with explicit abstention (`und`) for short text, unsupported languages, low scores and low coverage. The score is an uncalibrated detector score, never a probability.
- M4 adds an *inferred* page and document language that uses neighbouring evidence for form-like pages. It leaves the M3 fields unchanged and abstains when evidence is thin.

## 10. Extraction with evidence (M4)

```mermaid
flowchart LR
    S["schema (JSON definition)<br/>compiled to a pydantic model"] --> E
    B["blocks: normalized_text,<br/>original_text, tables"] --> E["engine.py<br/>label and table candidates"]
    E --> D["decide(): coerce, validate,<br/>ambiguity, unparsed digits"]
    LLM["Ollama suggestion<br/>(value + quote)"] -.-> G["ground.py locate(quote)<br/>+ field-position and<br/>ambiguity gates"]
    G --> D
    D --> F["field results:<br/>extracted | needs_review | missing<br/>| ambiguous | invalid | partially_extracted"]
    F --> P["parent re-checks every evidence<br/>span against the DB, then stores"]
```

- **Schemas:** user-defined JSON definitions (object, array, enum, date, number, pattern) compiled into a pydantic model. Patterns run in pydantic-core's Rust engine, which does not backtrack (T12).
- **Rule-based provider (default):** a label starts a value only in *field syntax*: at a line or tab-segment start, followed by an explicit delimiter. The value ends at the original line end, which is recovered from `original_text` when M3 reflowed it. Tables come from parsed cells. Conflicting candidates give `ambiguous`; digits that would be dropped give `needs_review`. Nothing is ever corrected.
- **Evidence:** every `extracted` value carries a block ID and offsets with `evidence_text == normalized_text[start:end]`. The parent re-checks this against the database before storing. A field without evidence cannot be accepted.
- **Optional local model:** off by default, loopback only, approved model only, no tools, no external fallback. The model only suggests a value and a quote. A value is accepted only if the quote is found in the document, sits at a field position (or a table cell), and the rules do not find the field ambiguous. Otherwise it is `needs_review`. Model values are labelled as suggestions in the UI.
- **Entities:** GSTIN, PAN, phone, email and Aadhaar-like numbers, with GSTIN mod-36 and Verhoeff checksums as *format* checks only. Sensitive values are stored and returned masked by default; `reveal=true` re-derives them from the block span.
- **Threat model (T11):** prose that mentions a label yields no candidate. Text written in field syntax can only make a field `ambiguous`. Arbitrary prompt injection is not claimed solved.
- **Review:** fields are accepted or rejected, never edited. Reprocessing and re-extraction add runs and keep history.

## 11. What is deliberately absent

- No RAG, vector store, search or Q&A (second half).
- No authentication: the server binds to localhost.
- No identity or authenticity verification of any identifier.
- No cloud, no paid APIs, and documents never leave the machine.
