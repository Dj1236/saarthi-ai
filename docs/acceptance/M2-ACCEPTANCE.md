# M2 final acceptance gate (2026-12-08)

**Gate target:** `main` at `1c5e1ecac51f98193fda5d547cbafd6ce2335975` (after PR #15). Every result below is from a run on that commit, except where a line says otherwise.

**Machine:** Apple M5, 10 cores, 16 GB RAM, macOS 27.2.1, Python 3.12.14, Node 26.5.0, Tesseract 5.5.5.

**Data:** all inputs are SYNTHETIC.

## 1. Git and PRs

- **State:** local `main` equals `origin/main`, the working tree was clean, and no PRs were open.
- **History:** every change landed through a squash-merged PR. There were no direct commits to `main` and no force-pushes.
- **M2 PRs:**

| PR | Scope | Merge commit |
|---|---|---|
| #5 | M2 plan approved (D1–D6) | `0840cb1` |
| #6 | 2.1 Ingestion and storage | `1948dbd` |
| #7 | 2.2 Job runner and process isolation | `94fae0c` |
| #8 | 2.3 Canonical model, persistence, TXT and DOCX | `2b4e5b7` |
| #9 | 2.4 PDF parser, OCR routing, previews | `061d6b4` |
| #10 | 2.5 Tesseract OCR adapter and image parser | `17d712d` |
| #11 | 2.6 OCR evaluation (SYNTHETIC) | `ddaca4b` |
| #12 | 2.7a Orphan reconciliation, upload cap, Indic OCR routing | `14c34d1` |
| #13 | 2.7b Security suite, soak, temp-cleanup fixture, API-USAGE | `4cd8ea3` |
| #14 | 2.7c ARCHITECTURE D1–D5, measured RSS, SPEC drift | `c8105be` |
| #15 | 2.7d Retry scratch-dir race (found by this gate) | `1c5e1ec` |

## 2. Fresh clone and setup

1. **Clone:** cloned with `gh repo clone` into a new temp directory, with an empty uv cache and an empty npm cache. The working repository and its caches were not used.
2. **Setup:** `scripts/setup.sh --with-browsers` exited 0.
   - Locked installs.
   - `alembic upgrade head` reached `ecff915bbd8b (head)`.
   - npm reported 0 vulnerabilities.
3. **Start:** `scripts/dev.sh` came up.
   - `GET /api/health` → 200, `status: ok`, the database at head, OCR `available` with `eng`, `hin` and `guj`.
   - `GET /api/stats` → 200.
   - The UI on port 5173 → 200, including `/api/health` through its proxy.
4. **Shutdown:** Ctrl-C (SIGINT) to `dev.sh` stopped both servers. Uvicorn logged `Application shutdown complete`, and no listener or process was left.

## 3. Functional API journey

`scripts/acceptance/m2_functional.py` ran against the fresh clone. It used the `dev.sh` server with default settings, plus five more instances, each with its own data dir:
- a short timeout
- a queue cap with the worker off
- Tesseract missing
- an OCR page cap of 2
- a hard kill followed by a restart

**Result: 178 / 178 checks passed.** Full output: [`m2-functional-2026-12-08-1c5e1ec.log`](m2-functional-2026-12-08-1c5e1ec.log). The script was reformatted for lint after the run; its logic is unchanged.

**What the checks cover:**
- **Formats:** TXT (EN+HI+GU), DOCX (EN+HI+GU, with a table), native PDF (EN), native PDFs in HI and GU whose text layer is garbled (routed to OCR), scanned PDFs (EN clean, HI degraded, GU clean), PNG (HI, GU) and JPEG (EN+GU, EN+HI).
- **Checked for each format:**
  - the 201 response and the queued run
  - the final status
  - parser name and version
  - `normalizer = identity@m2`
  - the page's `text_source` and `ocr_status`
  - blocks with `source_location`, bbox (PDF/image), `extraction_method` and confidence in [0, 1] or `null`
  - `original_text == normalized_text`
  - `language` is `null` (M3)
  - the page image (PNG for PDF and images, 404 for TXT and DOCX)
- **Lifecycle:** duplicate → 200; new version → 201; identical version → 409; reprocess → 202 with the old run unchanged; runs listed; search; download as an attachment with `nosniff`; cancelling a finished run → 409.
- **Safe failures:**
  - **Rejected at upload, nothing stored:** EXE → 415, file over 25 MiB → 413, PDF named `.png` → 415, zip bomb → 422, 50k × 50k PNG header → 422, macro DOCX → 415, empty file → 422, corrupted DOCX → 415.
  - **Run fails, API stays healthy:** truncated or garbage PDF → `malformed_pdf`; encrypted PDF → `encrypted_pdf`.
- **Upload cap:** with 4 uploads held open mid-body, a 5th got `429 too_many_uploads`. After those clients disconnected, the next upload got 201.
- **Queue cap:** with the worker off and `max_queued_jobs` 3, uploads got 201 ×3, then `503 queue_full`, and reprocess also got 503.
- **Cancel:** a 50-page scan was cancelled during OCR. The run became `cancelled`, and its job child and Tesseract process were gone.
- **Timeout:** with a 3 s cap, the run was killed, retried once, then failed with `processing_timeout`, `attempts=2`. No child or Tesseract process was left.
- **Missing Tesseract:**
  - Health was `degraded`.
  - A PDF with native text was `partially_completed`, its page was `unavailable`, and the text was kept.
  - A pure scan failed with `ocr_unavailable`.
- **OCR page cap 2:** a 5-page scan was `partially_completed`. Pages were `done, done, skipped_limit ×3`.
- **Hard kill:** the API was killed with SIGKILL during OCR.
  - The orphaned job child exited by itself, and no Tesseract process was left.
  - On restart, the stale `.part` file and `job-*` scratch dir were removed, an orphan object 2 hours old was removed, and a recent one was kept (grace period).
  - The interrupted run was requeued and completed on attempt 2 (50 pages).
- **Database, per instance:**
  - `integrity_check` ok; `foreign_key_check` empty; no run left active.
  - Each block belongs to its page's run, and every version's object exists.
  - No unreferenced objects; `var/tmp` empty.
  - Runs that failed with an error have no pages. Runs that failed with `ocr_unavailable` or `ocr_failed` keep their pages by design, so those pages can show their per-page status.

**Defect found and fixed:**
- The first gate run, on `c8105be`, failed the timeout case: the run ended `internal_error` when it should have failed `processing_timeout`.
- **Cause:** with 2 workers, a retry was claimed before the first worker had removed the job's scratch dir.
- PR #15 fixes it, and its regression test fails without the fix.
- The re-run above, on a new fresh clone of `1c5e1ec`, passed every check.

## 4. OCR evaluation reproduction (in the fresh clone)

- **Dataset regeneration:**
  - `node scripts/eval/gen_pdfs.mjs` and `scripts/eval/gen_dataset.py` were re-run.
  - `git status` was clean afterwards: all 16 native PDFs and 96 generated files are **byte-identical** to the committed files (AC-2.6.1).
- **Evaluation:** `run_ocr_eval.py` wrote [`results/2026-12-08-1c5e1ec.json`](../evaluation/results/2026-12-08-1c5e1ec.json).
  - Against the committed `2026-12-07-2ef22a1.json`, all 144 samples have identical predicted text, edit counts, CER, WER, routing and errors.
  - The 45 aggregate rows are equal once timing fields are ignored. Only timings, date and SHA differ.
- **Independent arithmetic check:** a separate full-matrix Levenshtein on NFC, whitespace-folded text reproduced every sample's character and word edit counts (144 / 144). The micro-averaged aggregates follow from the samples (45 / 45).
- **Failures:** 0 failures and 0 unmeasurable samples. The highest OCR CER is 7.4% on a single sample.

## 5. Engineering checks

| Check | Result |
|---|---|
| Backend: `ruff check`, `ruff format --check`, `mypy` (strict, 51 files) | clean (fresh clone) |
| Backend: `pytest --cov`, macOS | 327 passed, 1 skipped (`RLIMIT_AS` is Linux-only), coverage 95.94% |
| Backend: `pytest --cov`, Linux CI on `1c5e1ec` | **328 passed, 0 skipped**, coverage 95.94% (run 47957043219) |
| Migrations: `alembic check`; `test_models_match_migrations` | no drift |
| `pip-audit` | no known vulnerabilities |
| Frontend: `lint`, `typecheck`, `build` | clean |
| Frontend: Vitest | 10 passed (2 files) |
| Frontend: Playwright e2e | 2 passed |
| `npm audit` | 0 vulnerabilities |
| Licence policy `scripts/licenses.py --check` | exit 0 |
| Secret scan `gitleaks git` (full history, 16 commits) | no leaks found |
| CI on `main` `1c5e1ec` (run 47957043219) | backend, frontend, e2e, licences and fresh-setup all succeeded |

## 6. Acceptance criteria

**SPEC §9, M2:**
- **AC-2.1** Every format processes and exposes pages and blocks. Evidence: §3, plus `test_parsers_txt_docx.py::test_end_to_end_round_trip_and_provenance` and `test_ocr.py::test_end_to_end_scanned_pdf_and_image`.
- **AC-2.2** Spoofed files are rejected and nothing is stored. Evidence: `test_security_suite.py::test_t2_*`, `test_ingestion.py::test_rejections_store_nothing`, §3.
- **AC-2.3** Duplicate handling. Evidence: `test_ingestion.py::test_duplicate_upload_returns_existing`, §3.
- **AC-2.4** OCR unavailable → `partially_completed`. Evidence: `test_parser_pdf.py::test_mixed_pdf_end_to_end_with_previews`, §3.
- **AC-2.5** Hostile files fail with structured errors. Evidence: `test_security_suite.py::test_t4/t5/t6`, `test_parser_pdf.py::test_rejected_pdfs`, §3.
- **AC-2.6** Timeout → one retry → `processing_timeout`. Evidence: `test_worker.py::test_hanging_parser_times_out_retries_once_then_fails`, `test_retry_claimed_by_another_worker_gets_a_clean_scratch_dir`, §3.

**M2-PLAN, per PR:**
- **AC-2.1.1–2.1.5:** `test_ingestion.py` (formats, rejections, duplicates, traversal, temp sweep) and `test_ingestion_security.py` (disconnect, failure after store, concurrent uploads).
- **AC-2.2.1–2.2.7:** `test_worker.py`, by the names in the docstrings: timeout, crash, concurrency ≤ 2 measured, cancel, restart recovery, scratch removal, reprocess.
- **AC-2.3.1–2.3.4:** `test_parsers_txt_docx.py` (Indic code points including ZWJ/ZWNJ, DOCX order, malformed DOCX, atomic persistence).
- **AC-2.4.1–2.4.4:** `test_parser_pdf.py`.
- **AC-2.5.1–2.5.5:** `test_ocr.py` and `test_parser_pdf.py`; real Tesseract in CI (`SAARTHI_REQUIRE_TESSERACT=1`).
- **AC-2.6.1:** §4 (byte-identical). **AC-2.6.2:** committed results JSON and `test_eval_metrics.py`. **AC-2.6.3:** `docs/evaluation/README.md`. **AC-2.6.4:** finding 1 in that README.
- **AC-2.7.1:** `test_api_usage_doc.py` runs all 20 curl examples in `docs/API-USAGE.md`.

**M2-PLAN §5 completion criteria:**
1. PRs 2.1–2.7 merged with all 5 CI jobs green.
2. Every AC above has evidence.
3. The OCR evaluation is committed.
4. Fresh clone → setup → each format through the API: verified in §2–§3.
5. Licence policy passes.
6. Handover: this file and `docs/portfolio/`.

## 7. Known limitations (carried forward, not fixed in M2)

- **Garbled native text is kept:** when garbled native PDF text routes a page to OCR, the garbled native blocks are stored next to the OCR blocks. Consumers must choose by `extraction_method` and `native_text_quality`.
- **Lines get split:** in native PDF text, lines that mix Indic script with Latin digits come back as two lines, because the glyphs sit at different heights (evaluation finding 1, root cause 2).
- **OCR numbers are synthetic and preliminary:** one font per script, clean layouts, simulated degradation and small n. Nothing here measures real-world documents.
- **No language or script detection:** block `language` and `script` stay `null` until M3.
- **No normalisation:** `normalized_text = original_text` until M3 (D4).
- **No memory cap on macOS:** `RLIMIT_AS` is enforced only on Linux. On macOS, timeouts and page and pixel limits are the backstops.
- **Peak RSS is from one machine:** see LIMITS. The API parent's memory was not measured.
- **Product UI:** only the M1 dashboard exists. Upload and inspection are through the API; the product UI is M4.
- **One instance per data dir:** startup sweeps assume they own `var/`.
