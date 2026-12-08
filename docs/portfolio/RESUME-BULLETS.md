# Saarthi AI: résumé bullets

**Rules for using these:**
- Every number below comes from a committed file or a CI run, listed under "Evidence" at the end.
- Claim only what is listed here. The project is **not deployed**, has **no users or customers**, and its OCR figures come from **synthetic** documents.
- It was built with **AI coding assistance (Claude Code) under my specification, direction and review**. Say so if asked, and do not describe it as hand-written line by line. GitHub records no formal PR reviews, so do not claim any. A suitable phrasing for a résumé or cover letter:
  > Defined the specification for a local-first multilingual document-ingestion platform, approved its architecture and implementation plan, directed AI-assisted development (Claude Code), and reviewed the acceptance evidence.

**Positioning.** Present Saarthi AI M1/M2 as a **document-AI ingestion and evaluation foundation**: ingestion, parsing, OCR, provenance, isolated processing and a measured OCR evaluation.
- The AI work is the multilingual OCR evaluation and the evidence-driven routing it led to. Lead with that.
- It is **not** an LLM application. It has no LLM-based document understanding, no trained model, no RAG and no grounded Q&A.
- M3 (normalisation, language detection) and M4 (structured extraction, entities, document UI) are not started.

## Version 1: concise (recommended)

- Built a reproducible multilingual OCR evaluation (CER/WER, 144 synthetic samples) for English, Hindi and Gujarati. It found garbled Hindi and Gujarati PDF text layers (glyphs mapped to U+0000; 29.6–45.1% CER) and drove a routing fix; OCR on those pages scored 0.3–3.0% CER.
- Directed the AI-assisted build of a local-first, ₹0 document-ingestion platform for PDFs, scans, Word files and images (FastAPI, SQLite/Alembic, Tesseract OCR), recording page-level provenance for every text block.
- Isolated all parsing and OCR in killable child processes, with timeouts, retries, cancellation and crash recovery. Verified end to end on a fresh clone with 178 / 178 functional API checks.
- Kept quality high: 328 backend tests at 95.94% coverage, strict mypy, and 5 CI jobs including a fresh-setup job, a licence-policy check and Playwright end-to-end tests.

## Version 2: detailed technical

- **OCR evaluation:** directed a synthetic, seed-reproducible CER/WER benchmark (144 samples, NFC, micro-averaged) that exposed garbled Indic PDF text layers missed by the quality check; routed those pages to OCR (29.6–45.1% → 0.3–3.0% CER).
- **Secure ingestion:** directed the implementation of streaming uploads with content-based type detection, ZIP- and image-bomb checks, macro rejection and hash-addressed storage, feeding TXT, DOCX, PDF and image parsers into one page/block model with per-block provenance.
- **Process isolation:** ran all parsing and Tesseract OCR in spawn children with process-group kill, timeouts, cancellation and crash recovery; results are re-validated and saved in one SQLite transaction.
- **Verification:** soak and acceptance testing caught two concurrency races (queue cap, retry scratch directory), each fixed with a regression test; 328 tests at 95.94% coverage, and peak memory of at most 442 MiB, measured on synthetic inputs on one Apple M5.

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
| 328 backend tests passed, 0 skipped; coverage 95.94%; 5 CI jobs green | GitHub Actions run 47957043219 on `main` `1c5e1ec`; `docs/acceptance/M2-ACCEPTANCE.md` §5 is the durable record, as Actions logs expire |
| 178 / 178 functional checks on a fresh clone | `docs/acceptance/m2-functional-2026-12-08-1c5e1ec.log`, `docs/acceptance/M2-ACCEPTANCE.md` |
| 144 samples, 0 failures; native 29.6–45.1% vs OCR 0.3–3.0% CER; 0 of 16 routed before the fix | `docs/evaluation/results/2026-12-07-5439fc9.json`, `2026-12-07-2ef22a1.json`, `2026-12-08-1c5e1ec.json`; `docs/evaluation/README.md` |
| Byte-identical dataset regeneration | `docs/acceptance/M2-ACCEPTANCE.md` §4 |
| 442 MiB / 239 MiB peak RSS | `docs/measurements/rss-2026-12-07-3cbae9b.json`, `docs/LIMITS.md` |
| Queue-cap race (12 vs 10) | PR #13 description; `tests/test_soak.py`, `tests/test_hardening.py::test_queue_cap_holds_under_concurrent_reprocess` |
| Retry scratch-dir race | PR #15; `tests/test_worker.py::test_retry_claimed_by_another_worker_gets_a_clean_scratch_dir` |
| 0 known vulnerabilities; no leaked secrets; licence policy passes | `docs/acceptance/M2-ACCEPTANCE.md` §5 |
