# Saarthi AI: résumé bullets

**Rules for using these:**
- Every number below comes from a committed file or a CI run, listed under "Evidence" at the end.
- Claim only what is listed here. The project is **not deployed**, has **no users or customers**, and its OCR figures come from **synthetic** documents.
- It was built with **AI coding assistance (Claude Code) under my specification, direction and review**. Say so if asked, and do not describe it as hand-written line by line. A suitable phrasing for a résumé or cover letter:
  > Designed and directed the build of Saarthi AI with an AI coding assistant: I wrote the specification and constraints, made and recorded the architecture decisions, reviewed every PR, and required test and CI evidence for each claim.

## Version 1: concise

- Built a local-first, ₹0 document-ingestion platform for English, Hindi and Gujarati PDFs, scans, Word files and images. It uses FastAPI, SQLite/Alembic and Tesseract OCR, and records page-level provenance for every text block.
- Isolated all parsing and OCR in killable child processes, with timeouts, retries, cancellation and crash recovery. Verified end to end on a fresh clone with 178 / 178 functional API checks.
- Built a reproducible synthetic OCR evaluation (144 samples). It exposed garbled Hindi and Gujarati PDF text layers (29.6–45.1% CER) and drove a routing fix; OCR on those pages scored 0.3–3.0% CER.
- Kept quality high: 328 backend tests at 95.94% coverage, strict mypy, and 5 CI jobs including a fresh-setup job, a licence-policy check and Playwright end-to-end tests.

## Version 2: detailed technical

- **Architecture:** designed a modular monolith: FastAPI + SQLAlchemy 2 on SQLite (WAL), Alembic migrations, a content-addressed file store, and a durable SQLite job queue with an atomic claim. No broker and no paid services.
- **Isolation:** ran parsers in `multiprocessing` spawn children, each in its own process group.
  - The parent kills the whole group on timeout, cancel or shutdown.
  - Children exit by themselves if the API dies.
  - Results cross a pipe as JSON and are re-validated with Pydantic before one atomic database transaction.
- **OCR:** integrated the Tesseract 5 CLI directly instead of pytesseract. Fixed argv with no shell, PNG on stdin and TSV on stdout, so no temp files; per-page kill timer, a 16 MiB output cap and `OMP_THREAD_LIMIT` per process. Kept word boxes and Tesseract's own confidences, with `null` where Tesseract reports none.
- **Parsers:** wrote TXT, DOCX (XXE-safe, body order and tables), PDF (pdfplumber + pypdfium2, page by page, native-text quality scoring) and PNG/JPEG (EXIF orientation, decompression-bomb guards) parsers. All feed one canonical page/block model with format-specific `source_location`.
- **Upload security:** streaming size cap, content-based type detection, ZIP-bomb and image-bomb checks before decompression, macro-file rejection, and storage by hash (no path traversal). A cap on simultaneous uploads answers `429` before reading the body.
- **Concurrency bugs found and fixed:**
  - A soak test caught a queue-cap race: 12 runs accepted against a cap of 10. Moved the check under SQLite's write lock.
  - The acceptance gate caught a retry race on the job scratch directory with 2 workers. Fixed it, with regression tests that fail without each fix.
- **Startup reconciliation:** deletes unreferenced stored files older than a grace period, under the database write lock, so uploads in flight are never touched.
- **Evaluation:** CER and WER with our own Levenshtein implementation, NFC-normalised and micro-averaged. 16 synthetic documents in 5 variants give 144 samples, and the dataset regenerates byte-identically from a seed.
- **Memory:** measured peak RSS with kernel high-water marks inside the real job child. At most 442 MiB over 50 runs on synthetic inputs, and 239 MiB for a 50-page 300 DPI scan. Measured on one Apple M5.

## Version 3: impact-oriented

- **Found a real data-quality problem by measuring it instead of assuming it.**
  - Hindi and Gujarati PDFs produced by Chromium carry text layers with 29.6–45.1% character error. The original quality check rated them perfect and sent 0 of 16 pages to OCR.
  - After a one-rule fix, all 12 affected pages are OCRed, at 0.3–3.0% CER.
  - These are synthetic documents, reported as preliminary.
- **Made failures safe and visible, not silent.**
  - Hostile or broken files end as a stable error code, while the API stays healthy.
  - When OCR is missing, runs are `partially_completed` and the native text is kept.
  - Confidence is never invented.
  - Verified on a fresh clone: cancel, timeout, kill -9 with restart, queue and upload caps, and orphan cleanup.
- **Held a strict ₹0, offline, no-AGPL constraint** without giving up rigour: 5 green CI jobs, 95.94% coverage, a dependency audit with 0 known vulnerabilities, and a clean full-history secret scan.
- **Closed the loop with evidence.**
  - Every metric in the project documents points to a committed results file or a CI run.
  - The acceptance gate itself found and fixed a concurrency bug before sign-off.

## Do not claim

- Production use, deployment, users, customers or business impact.
- OCR accuracy on real-world documents: only synthetic accuracy is measured.
- Throughput, latency or scale beyond the measurements listed below.
- Language detection, normalisation, entity or field extraction, a document UI, RAG, search or Q&A. None of these are built.
- That the code was written without AI assistance.

## Evidence

| Claim | Source |
|---|---|
| 328 backend tests passed, 0 skipped; coverage 95.94%; 5 CI jobs green | GitHub Actions run 47957043219 on `main` `1c5e1ec` |
| 178 / 178 functional checks on a fresh clone | `docs/acceptance/m2-functional-2026-12-08-1c5e1ec.log`, `docs/acceptance/M2-ACCEPTANCE.md` |
| 144 samples, 0 failures; native 29.6–45.1% vs OCR 0.3–3.0% CER; 0 of 16 routed before the fix | `docs/evaluation/results/2026-12-07-5439fc9.json`, `2026-12-07-2ef22a1.json`, `2026-12-08-1c5e1ec.json`; `docs/evaluation/README.md` |
| Byte-identical dataset regeneration | `docs/acceptance/M2-ACCEPTANCE.md` §4 |
| 442 MiB / 239 MiB peak RSS | `docs/measurements/rss-2026-12-07-3cbae9b.json`, `docs/LIMITS.md` |
| Queue-cap race (12 vs 10) | PR #13 description; `tests/test_soak.py`, `tests/test_hardening.py::test_queue_cap_holds_under_concurrent_reprocess` |
| Retry scratch-dir race | PR #15; `tests/test_worker.py::test_retry_claimed_by_another_worker_gets_a_clean_scratch_dir` |
| 0 known vulnerabilities; no leaked secrets; licence policy passes | `docs/acceptance/M2-ACCEPTANCE.md` §5 |
