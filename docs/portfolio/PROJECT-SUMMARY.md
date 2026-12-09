# Saarthi AI: project summary

**Status (2026-12-08):**
- **M1 (engineering foundation): complete.** The project owner accepted it at its milestone handover, before M2 started. The repository has no separate committed M1 approval record.
- **M2 (ingestion and parsing): complete.** It passed the M2 acceptance gate recorded in [docs/acceptance/M2-ACCEPTANCE.md](../acceptance/M2-ACCEPTANCE.md). That gate covers M2 only.
- **M3 (multilingual normalisation and language detection): complete**, PRs #19 and #22–#27. The evidence is in [M3-ACCEPTANCE.md](../acceptance/M3-ACCEPTANCE.md). Language results are from a SYNTHETIC set that has not been reviewed, and `language_confidence` is an uncalibrated detector score.
- **M4: not started.** M4 is structured extraction, entities and the product UI.
- **The RAG / Q&A half: not started.**

**How it was built:** with AI coding assistance (Claude Code), under the author's specification, direction and review. The author defined the requirements and specification and set the constraints (₹0 budget, local only, no AGPL). The AI assistant proposed the M2 plan and its architecture decisions (D1–D6); the author approved them. The author then authorised the assistant to merge M2 PRs on its own, under explicit conditions: all CI checks green, M2 scope only, no direct commits to `main`. GitHub records no formal PR reviews. PRs #7–#13 carry "Review log" comments posted under the author's GitHub account; the AI assistant wrote and posted them as part of its merge workflow. They are ordinary comments, not GitHub reviews, and do not record a human code review. The author reviewed the acceptance evidence and the outcomes. The AI assistant wrote most of the code, tests and documents. Every number in these portfolio documents comes from a committed file or a CI run named next to it.

## Problem

Indian organisations handle documents that mix English, Hindi and Gujarati. They arrive as native PDFs, scans, Word files and phone photos. Generic "chat with your PDF" tools have three problems:
- they lose track of which page a piece of text came from
- they quietly corrupt Indic text through broken PDF font mappings
- they present guesses as facts

## Purpose and target use

Saarthi AI is a **local-first, ₹0** document-ingestion foundation for a single operator on a laptop. It:
- turns PDF, DOCX, TXT, PNG and JPEG into pages and text blocks
- records where each block came from
- records how the text was obtained: native PDF text, DOCX XML, plain text or Tesseract OCR

Everything runs offline on CPU. No document leaves the machine.

## What is implemented (M1 + M2)

**Upload:**
- Streams the file with a size cap.
- Detects the file type from its content, not its name. Rejects spoofed extensions, macro-enabled Office files, ZIP bombs and image bombs.
- Removes duplicates by SHA-256. Supports versions.
- Caps the number of simultaneous uploads, and caps the queue.

**Jobs:**
- A durable job queue in SQLite.
- Every document is parsed in an isolated child process, which has:
  - a timeout, and one retry for transient failures
  - cancellation
  - process-group kill, so a Tesseract subprocess never outlives its job
  - recovery after a crash
  - self-exit if the API process dies

**Parsers:**
- TXT: encoding-checked.
- DOCX: XXE-safe, keeps body order and tables.
- PDF: pdfplumber and pypdfium2, page by page, with a native-text quality check.
- PNG and JPEG: EXIF orientation applied, pixel limits enforced.

**OCR:**
- Tesseract 5 CLI, called directly with a fixed argv and no shell. Image on stdin, TSV on stdout, so no temp files.
- Per-page timeout, capped output, an OCR page budget, and `eng+hin+guj` by default.
- Word boxes and Tesseract's own confidences are kept. When Tesseract reports none, confidence is `null`.

**Results:**
- Each block stores `original_text`, `extraction_method`, `bbox`, `confidence` and `source_location`.
- Each run stores its parser versions, warnings and timings.
- Runs end `completed`, `partially_completed` (for example, OCR unavailable but native text kept) or `failed` with a stable error code.
- Reprocessing never overwrites an earlier run.

**Housekeeping:**
- One database transaction per run.
- Orphaned stored files are reconciled at startup with a grace period, safely while uploads are in flight.
- Temp files are swept at startup.

**API:** a REST API documented in [docs/API-USAGE.md](../API-USAGE.md). A test runs every one of its 20 curl examples.

**Evaluation:** a reproducible, SYNTHETIC OCR evaluation. It has 16 documents, 80 inputs and 144 measured samples, with CER and WER by language, input type and OCR language set.

## Architecture in one paragraph

Saarthi AI is a modular monolith.
- One FastAPI process with a worker thread.
- One SQLite database (WAL), changed only through Alembic migrations.
- A content-addressed file store on the local disk.
- Short-lived spawn child processes that do all parsing, rendering and OCR.

The child never touches the database. The parent re-validates the child's output and persists it in one transaction. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Technology

| Area | Choice |
|---|---|
| Backend | Python 3.12, FastAPI 0.165, Pydantic 2.14, SQLAlchemy 2.1, Alembic 1.20, SQLite (WAL), uv |
| Parsing | pdfplumber 0.11.11, pypdfium2 5.15.2, python-docx 1.2.0, Pillow 13.0.0 |
| OCR | Tesseract 5.5.5 CLI with `eng`, `hin` and `guj` (pytesseract deliberately not used) |
| Frontend (M1 dashboard) | React 19.3, TypeScript 5.9, Vite 8.4, TanStack Query 5, React Router 8 |
| Quality | pytest + coverage (≥ 85% enforced), mypy strict, ruff, Vitest, Playwright, pip-audit, npm audit, licence policy script, gitleaks |
| CI | GitHub Actions: backend, frontend, e2e, licences and fresh-setup jobs |

## Test and gate results (commit `1c5e1ec`)

| Evidence | Result | Source |
|---|---|---|
| Backend tests, Linux CI | 328 passed, 0 skipped, coverage 95.94% | CI run 47957043219 |
| Backend tests, macOS | 327 passed, 1 skipped (Linux-only memory-limit test) | M2-ACCEPTANCE §5 |
| Frontend | 10 Vitest tests, 2 Playwright e2e tests, all passing | M2-ACCEPTANCE §5 |
| Functional API gate on a fresh clone | 178 / 178 checks | `docs/acceptance/m2-functional-2026-12-08-1c5e1ec.log` |
| Security | pip-audit and npm audit: 0 known vulnerabilities; gitleaks: no leaks; licence policy passes | M2-ACCEPTANCE §5 |
| Peak memory, job child + Tesseract | ≤ 442 MiB over 10 synthetic inputs × 5 runs; 239 MiB for a 50-page 300 DPI scan | `docs/measurements/rss-2026-12-07-3cbae9b.json`, LIMITS.md |

## OCR evaluation findings (SYNTHETIC, preliminary)

Source: `docs/evaluation/results/2026-12-07-2ef22a1.json`, reproduced exactly in `2026-12-08-1c5e1ec.json`.

1. **Chromium-made Hindi and Gujarati PDFs have a badly garbled text layer.** Some glyphs map to U+0000. The quality check originally missed this; it was fixed in M2 by routing such pages to OCR. On those pages, the text from each source compares as follows:

   | Language | PDF text layer CER | OCR CER |
   |---|---|---|
   | Hindi | 29.7% | 1.1% |
   | Gujarati | 29.6% | 3.0% |
   | English + Hindi | 45.1% | 1.5% |
   | English + Gujarati | 35.4% | 0.3% |

2. **OCR on these clean synthetic inputs:** CER is at most 7.4% across all 128 OCR samples, with 0 failures.

These are single-font, clean, synthetic documents with simulated degradation, and n is 2–4 per cell. They do **not** measure accuracy on real documents.

## Known limitations

- When native PDF text is garbled, it is stored next to the OCR text. Choosing between them automatically is not implemented.
- In native PDF text, lines that mix Indic script with Latin digits come back as two lines.
- Language detection covers en, hi, gu, mr and ne only. Other languages are `und`, but Bhojpuri and Maithili are labelled `hi` and `ne`. Blocks under 20 letters are `und`, so form-like pages can have an `und` page language (M3-ACCEPTANCE §6).
- The child memory cap (`RLIMIT_AS`) is enforced on Linux only.
- Memory and OCR figures come from one Apple M5 machine and synthetic inputs. Only the job child and Tesseract were measured; the API process's memory was not.
- No product UI for upload or inspection yet (M4). M2 is used through the REST API.
- Single local user, no authentication, localhost only, one instance per data directory.

## Deliberately not implemented

- **M4:** entities, schema-driven extraction, the optional local LLM (Ollama, off by default), the inspection UI.
- **Second half:** RAG, embeddings or vector databases, semantic or hybrid search, Q&A, citation verification, agents.
- **Hosting and accounts:** cloud deployment, public hosting, authentication, multi-tenant use.
- **Paid services:** no paid service is used, and no document is ever sent to an external API.
