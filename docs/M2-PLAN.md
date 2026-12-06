# Milestone 2 Plan: Document Ingestion and Parsing

Status: **APPROVED 2026-12-06** (D1–D6 approved, with the clarifications in §1a). This plan refines IMPLEMENTATION-PLAN §M2. PRs are implemented one at a time, and each waits for review before the next begins.

Scope: upload, validation, storage, versioning, the job runner, PDF/DOCX/TXT/PNG/JPEG parsing, Tesseract OCR, page-level provenance, and the OCR evaluation the M2 approval asked for. Normalisation, language detection and entities stay in M3; extraction and the full UI stay in M4. Nothing from the second half is in scope.

---

## 1. Decisions needing approval

| # | Proposal | Approved plan said | Why |
|---|---|---|---|
| D1 | **Call the `tesseract` CLI directly** (image on stdin, TSV on stdout) instead of using `pytesseract` | pytesseract | pytesseract writes temp files in the system temp dir and wraps the same CLI. Calling it directly needs **no temp files** (the approval asks for verified temp cleanup), gives a hard per-page timeout, lets us set `OMP_THREAD_LIMIT` for each process, and removes a dependency |
| D2 | **Move the OCR evaluation dataset and generator into M2** (previously PR 3.3/4.7). M4 keeps the extraction and entity evaluation | M3/M4 | Requested in the M2 approval |
| D3 | **Commit Noto Sans Devanagari and Noto Sans Gujarati font files** (OFL-1.1, about 0.5 MB in total) under `data/fonts/`, with their licence files | not covered | Lets fixtures be regenerated reproducibly on any OS (CI has no Indic fonts). The same files will be self-hosted by the UI in M3/M4 |
| D4 | In M2, `normalized_text = original_text`, recorded as `components.normalizer = "identity@m2"` | normaliser in M3 | The column is NOT NULL, and real normalisation is M3 scope. Recording it explicitly avoids implying normalisation happened |
| D5 | **Page preview PNGs are rendered inside the worker child** during processing and stored as derived files (`var/storage/derived/<run>/<page>.png`, 100 DPI). The API serves stored files and never parses documents | not specified | Rendering on request inside the API process would expose it to hostile PDFs (T6) |
| D6 | **UI timing (your choice):** (a) keep the plan: M2 is inspected through the API and Swagger, and the upload, library and detail UI arrives in M4 (PR 4.5); or (b) bring a *minimal* upload and document-detail page into M2 | (a) | I recommend **(a)**. M2's exit criterion is met through the API and API-level e2e tests, and the UI is built once on stable APIs |

### 1a. Approval clarifications (binding)
- **D1:** never invoke Tesseract through a shell. Enforce hard timeouts, terminate the process on any failure, bound stdin size and stdout bytes, and clean up on every failure path.
- **D2:** about 80 reproducible synthetic page samples with independent ground truth. Report CER and WER separately by language and image-quality level. Keep native PDF extraction clearly separate from OCR.
- **D3:** fonts are test and document-generation assets only, committed with the OFL-1.1 licence and copyright notices. The application must have no runtime font dependency.
- **D4:** original text is stored unchanged. The run records `components.normalizer = "identity@m2"` and `normalization_applied: false`. Nothing may imply that Unicode or multilingual normalisation already exists.
- **D5:** previews are rendered only in isolated worker children, under timeout, resource limits and cleanup.
- **D6:** the product UI stays in M4. M2 provides the APIs, API-level tests, and `docs/API-USAGE.md`, which shows with examples how to inspect documents, jobs and parse results.

---

## 2. Task breakdown

Every PR runs the full local checks before opening, needs green CI on all jobs before merging, and gets a review-log comment.

### PR 2.1: Ingestion and storage
**Changes:**
- New: `app/ingestion/{sniff,limits,upload}.py`, `app/storage/objects.py`, `app/services/documents.py`, `app/api/documents.py`.
- Updated: `app/main.py`, `app/config.py`.
- Possibly a migration adding an index for list filters.

**Behaviour:**
- **Streaming upload:** chunks are written to `var/tmp/<uuid>.part` (the same filesystem as storage), and the size cap is checked as each chunk arrives. The file is hashed while streaming, re-read for sniffing, then moved atomically to `var/storage/objects/ab/<sha256>`.
- **Sniffing:**
  - PDF, PNG and JPEG by magic bytes.
  - DOCX: a ZIP whose `[Content_Types].xml` declares the WordprocessingML main part, rejecting the macro-enabled type and `vbaProject.bin`. Archive limits (entry count, total uncompressed size, compression ratio, no nested archives) are checked **before** any XML is parsed.
  - TXT: strict UTF-8, or UTF-16 with a BOM, and no NUL bytes.
  - The extension must match the sniffed type.
- **Image header check without decoding pixels:** Pillow `Image.open` reads only the header; it is used to check pixels and side length.
- **Duplicate:** returns 200 `duplicate: true` and does not queue a new run. `POST /documents/{id}/versions` returns 409 when the bytes are identical.
- **Upload response:** 201 with the document, its version, and the queued run. The run is **queued only**; the worker arrives in PR 2.2. When the queue is full: 503 `queue_full`.
- **Endpoints:** `POST/GET /documents`, `GET /documents/{id}`, `POST /documents/{id}/versions`, `GET /documents/{id}/file` (`attachment`, `nosniff`).
- **Startup:** stale `*.part` files in `var/tmp` are swept.

**Acceptance:**
- **AC-2.1.1** Every format is accepted with the correct detected MIME type.
- **AC-2.1.2** Rejections use the right code and leave **no object stored and no temp file**:
  - PDF renamed `.png` → `extension_mismatch`.
  - HTML renamed `.pdf` → `unsupported_file_type`.
  - EXE renamed `.txt` → `unsupported_file_type`.
  - `.docm` renamed `.docx` → `macro_enabled_document`.
  - Polyglot PDF/ZIP → `unsupported_file_type`.
  - Latin-1 TXT → `invalid_encoding`.
  - Empty file → `empty_file`.
  - 25 MiB + 1 byte → `file_too_large`.
  - Zip bomb → `archive_limits_exceeded`.
  - 50 MP PNG header → `image_too_large`.
- **AC-2.1.3** The same bytes uploaded twice give one object, one document and one run (200 `duplicate: true`).
- **AC-2.1.4** Path traversal is blocked: `../../x.pdf`, a NUL byte or a backslash in the filename stores under the sha256 only, and the display name is sanitised.
- **AC-2.1.5** The temp dir is empty after a successful, rejected or aborted upload.

**Tests:** unit tests for sniffing, limits and filename sanitising; API integration tests for every rejection; a hypothesis-free table-driven security test file.

### PR 2.2: Orchestration
**Changes:** new `app/orchestration/{states,queue,worker,runner}.py`, `app/api/runs.py`, and the `main.py` lifespan (starts and stops the worker).

**Behaviour:**
- **State machine:** a transition table using `RunStatus`; an illegal transition raises an error.
- **Claim:** a single atomic `UPDATE … WHERE status='queued'`, run by worker threads (`worker_concurrency`).
- **Each job** runs in a `multiprocessing` **spawn** child, with a wall-clock timeout from `Limits.job_timeout_seconds`. On Linux the child sets `RLIMIT_AS`; macOS does not enforce it, which is documented. Results come back through a pipe.
- **Retries:** transient errors (timeout, crash) retry until `job_max_attempts`; deterministic error codes are final.
- **Cancel:** checked between stages; it kills a running child.
- **Restart recovery:** non-terminal runs are requeued, or failed once their attempts are used up.
- **Per-job scratch dir** `var/tmp/job-<run>`, owned by the parent and removed in `finally`, including after a timeout or a killed child.
- **Endpoints:** `GET /runs/{id}`, `POST /runs/{id}/cancel`, `POST /versions/{id}/runs` (reprocess creates a new run), `GET /documents/{id}/runs`.

**Acceptance:**
- **AC-2.2.1** A hanging fake parser is killed at the timeout, retried once, then fails with `processing_timeout`.
- **AC-2.2.2** A crashing child (`os._exit`) → `worker_crashed`, and the API stays healthy.
- **AC-2.2.3** N runs queued with concurrency 2: never more than 2 children at once (measured), and all runs finish.
- **AC-2.2.4** Cancelling a running job gives `cancelled` and the child is dead.
- **AC-2.2.5** A run left `parsing` before a restart is requeued; one at `attempts == max` is failed.
- **AC-2.2.6** The scratch dir is gone after success, failure, timeout and cancel.
- **AC-2.2.7** Reprocessing creates run #2 and leaves run #1 untouched.

**Tests:** state-machine unit tests; worker integration tests with injectable fake parsers; a Linux-only `RLIMIT_AS` test that skips on darwin with an explicit reason.

### PR 2.3: Canonical model, persistence, TXT and DOCX parsers
**Changes:** new `app/domain.py` (`ParsedDocument`, `ParsedPage`, `ParsedBlock`), `app/parsers/{base,registry,txt,docx}.py`, `app/services/runs.py` (persists one run in a single transaction) and `app/api/pages.py`. Dependency: **python-docx** (MIT; lxml BSD-3).

**Behaviour:**
- **TXT:** splits paragraphs on blank lines and records `source_location` as a line range. The BOM is stripped and newlines normalised in `original_text`; this is recorded as a parser rule.
- **DOCX:** paragraphs, headings (from the style name) and tables, in body order. `source_location` is `{body_index, table, row, col}`. The whole document is one logical page, with a page warning `docx_no_page_model`.
- **Persistence:** pages and blocks; `normalized_text` follows D4; `components` records parser name and version.
- **Endpoints:** `GET /runs/{id}/pages`, `GET /runs/{id}/pages/{n}`.

**Acceptance:**
- **AC-2.3.1** Hindi, Gujarati and mixed TXT/DOCX round-trip: `original_text` equals the source code points exactly, including ZWJ/ZWNJ.
- **AC-2.3.2** DOCX order is preserved: heading, paragraph, table, paragraph.
- **AC-2.3.3** A malformed DOCX (truncated ZIP, broken XML) gives `malformed_docx`, with the run failed and the document record kept.
- **AC-2.3.4** A run is persisted atomically: an injected failure part-way leaves zero pages.

### PR 2.4: PDF parser
**Changes:** new `app/parsers/pdf.py` and `app/parsers/quality.py`. Dependencies: **pdfplumber** (MIT), which pins pdfminer.six (MIT) and pulls in charset-normalizer (MIT) and cryptography (Apache-2.0 OR BSD-3-Clause); **pypdfium2** (Apache-2.0 OR BSD-3-Clause; bundles PDFium, BSD-3-Clause plus third-party notices).

**Behaviour:**
- **Text:** words are grouped into lines, then blocks, with bounding boxes in PDF points.
- **Tables:** `find_tables()` produces `table` blocks with `table_data`.
- **Metadata:** title, author and producer are stored on the run as warnings or metadata only; nothing is executed.
- **Page by page:** each page is processed and then closed (`page.close()`) to bound memory.
- **Rejections:** encrypted → `encrypted_pdf`; more pages than the limit → `too_many_pages`, checked before any parsing; malformed → `malformed_pdf`.
- **OCR routing:** a page is marked `needs_ocr` when it has fewer than 20 native characters and contains an image, or when its native text quality falls below a threshold (the share of `(cid:N)`, private-use-area characters and U+FFFD).
- **Native text is never discarded,** even when the page goes to OCR.
- **Previews:** page PNGs are rendered at 100 DPI in the child (D5). Endpoint: `GET /runs/{id}/pages/{n}/image`.

**Acceptance:**
- **AC-2.4.1** A 3-page native PDF gives 3 pages, blocks with page numbers and bounding boxes, `text_source=native`, and `ocr_status=not_needed`.
- **AC-2.4.2** A scanned PDF page has `needs_ocr`. An empty extraction is **not** treated as an empty page.
- **AC-2.4.3** Encrypted, truncated, and 301-page PDFs each give the correct error code, with no crash.
- **AC-2.4.4** The quality heuristic flags synthetic `(cid:…)` and PUA text.

### PR 2.5: OCR adapter and image parser
**Changes:** new `app/ocr/{base,tesseract}.py` (adds an engine next to the existing probe) and `app/parsers/image.py`; orchestration routing.

**Behaviour:**
- **Invocation:** `tesseract stdin stdout -l <langs> --psm 3 tsv`, with the image sent as PNG bytes on stdin (D1). It runs with a per-page timeout and `OMP_THREAD_LIMIT`.
- **Output:** the TSV is parsed into word and line blocks. Confidence is divided by 100, and Tesseract's −1 becomes `null`.
- **Language set:** `ocr_languages` (default `eng+hin+guj`).
- **Images:** EXIF orientation is applied, then pixel limits are checked.
- **Scanned PDF pages:** rasterised at `ocr_render_dpi`, in the child process.
- **OCR budget:** the `max_ocr_pages_per_document` cap; pages beyond it get `ocr_status=skipped_limit`.
- **Text source:** a page with both native and OCR text gets `text_source=mixed`, and both sets of blocks are kept, distinguished by `extraction_method`.
- **Failure handling:** Tesseract unavailable means `ocr_status=unavailable` and the run is `partially_completed`, or `failed` if no text was produced. A per-page OCR failure never discards other pages.

**Acceptance:**
- **AC-2.5.1** PNG and JPEG in EN, HI and GU produce OCR blocks with bounding boxes and real confidences.
- **AC-2.5.2** A PDF with 2 native pages and 1 scanned page gives runs whose pages say `native`, `native` and `ocr`.
- **AC-2.5.3** With the OCR engine forced unavailable, the run is `partially_completed`, the native pages are intact, and the scanned page is `unavailable`.
- **AC-2.5.4** A page that exceeds the OCR timeout gets `ocr_status=failed` while the rest of the run continues.
- **AC-2.5.5** No temp files are left (the stdin/stdout design is asserted by a scratch-dir check).

### PR 2.6: OCR evaluation dataset and report
**Changes:**
- New: `scripts/eval/gen_pdfs.mjs` (Playwright Chromium renders HTML to PDF with the committed Noto fonts, D3) and `scripts/eval/gen_dataset.py` (rasterises scans with seeded degradation: 300 DPI clean; 150 DPI with ±1.5° rotation, blur and noise; JPEG q=70).
- New: `scripts/eval/run_ocr_eval.py`, `data/evaluation/ocr/` (inputs and `*.truth.json`), `docs/evaluation/{README,DATASET,METRICS}.md` and `docs/evaluation/results/<date>-<sha>.json`.

**Dataset:** synthetic and labelled `SYNTHETIC`.
- Per language (EN, HI, GU): 4 single-column documents (invoice, letter, form, report paragraph) × {native PDF, clean scan, degraded scan, PNG, JPEG}.
- Plus 2 documents each of mixed EN+HI and EN+GU.
- About 80 page samples. The ground truth is the exact text inserted into the HTML.

**Metrics:**
- CER = Levenshtein(characters) / reference length.
- WER = Levenshtein(whitespace tokens) / reference tokens.
- Both computed on NFC with whitespace folded. The edit distance is our own small implementation, unit-tested; no dependency.
- Reported per language × source (native PDF extraction vs. OCR) × degradation level.
- Also reported: OCR combined `eng+hin+guj` vs. the single correct language (an oracle) to quantify the multi-language cost; per-page latency; and failures.

**Acceptance:**
- **AC-2.6.1** The dataset is regenerated byte-identically from the seed, or the differences are documented (PDF timestamps are stripped).
- **AC-2.6.2** Results come from a real run and are committed as JSON. Every number in the docs traces back to that JSON.
- **AC-2.6.3** Limitations are written up: synthetic clean layouts, one font per script, simulated degradation, small n means preliminary results.
- **AC-2.6.4** Native-PDF extraction quality for Hindi and Gujarati is **measured, not assumed**. Chromium's Indic ToUnicode mapping may garble matra order, and if it does, that is reported as a finding.

### PR 2.7: Hardening, documentation and handover
- Consolidated security suite: SECURITY T1–T8 and T16, each with a test.
- A concurrency soak: 20 mixed uploads with the queue cap enforced.
- A temp-cleanup assertion across the whole suite (a fixture asserts `var/tmp` is empty after each integration test).
- Docs updated: SPEC (any drift), ARCHITECTURE (D1–D5), SECURITY, LIMITS (measured RSS and timings), THIRD-PARTY-ASSETS (fonts), and the regenerated DEPENDENCIES.
- `docs/API-USAGE.md` (D6): curl examples for upload, duplicate, new version, list, run status, cancel, reprocess, pages and blocks, page image, and error responses. **AC-2.7.1:** every example in it is exercised by an API test.
- **Exit:** AC-2.1 to AC-2.6 from SPEC, plus all of the AC-2.x.y above, each with test or CI evidence in the handover.

---

## 3. Dependencies and licences (all re-verified at install; `licenses.py --check` enforces the policy)

| Package | Version | Licence | Purpose |
|---|---|---|---|
| python-docx | 1.2.0 | MIT | DOCX |
| lxml | 6.2.x | BSD-3-Clause | python-docx XML |
| pdfplumber | 0.11.11 | MIT | PDF text, words and tables |
| pdfminer.six | 20260107 | MIT | used by pdfplumber |
| pypdfium2 | 5.15.2 | Apache-2.0 OR BSD-3-Clause (PDFium BSD-3 + notices) | render and rasterise |
| Pillow | 13.0.0 | MIT-CMU | image checks and preprocessing |
| cryptography | 51.x | Apache-2.0 OR BSD-3-Clause | pdfminer (detecting encrypted PDFs) |
| charset-normalizer | 3.5.x | MIT | used by pdfminer |
| Noto Sans Devanagari, Noto Sans Gujarati | latest release | OFL-1.1 | fixtures (D3) |

Not added: pytesseract (D1), python-magic, jiwer and rapidfuzz.

## 4. Resource and security risks

| Risk | Mitigation |
|---|---|
| Hostile PDF hangs or crashes a native library | Spawn-child isolation, timeout, Linux `RLIMIT_AS`, page limit checked before parsing |
| **macOS has no memory cap** | Documented. Backstops: timeout, page and pixel limits, page-by-page processing; peak RSS measured and reported |
| Zip and image bombs | Checks on the archive directory and the image header before any decompression |
| OCR CPU starvation | 2 workers × 2 OMP threads; OCR page cap |
| SQLite write contention between workers | WAL + `busy_timeout`; the parent persists results in one short transaction per run |
| Temp-file leaks | Uploads write to `var/tmp` and are swept at startup; job scratch dirs are removed by the parent in `finally`; OCR uses stdin/stdout |
| Extracted text in logs | Only IDs, codes and timings are logged (existing redaction test extended to the parse path) |

## 5. M2 completion criteria
1. PRs 2.1–2.7 merged with green CI (all 5 jobs) and review logs.
2. Every AC above has test or CI evidence. Any unmet AC is reported as incomplete, never ticked.
3. The OCR evaluation is committed, with per-language CER and WER for native vs. OCR, limitations and failures.
4. Fresh clone → `setup.sh` → upload each format through the API → inspect pages and blocks: verified.
5. The licence inventory is regenerated and the policy passes.
6. The M2 handover is delivered. M3 does not start without approval.
