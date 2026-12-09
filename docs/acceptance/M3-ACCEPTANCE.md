# M3 acceptance record (2026-12-09)

**Scope:** M3, multilingual document understanding: PRs 3.1–3.6 of [M3-PLAN.md](../M3-PLAN.md). M4 (extraction) is not started.

**Data:** every input is SYNTHETIC. The language evaluation set is **NOT REVIEWED** by any native or competent speaker (P-7). Nothing below claims native-speaker validation, production accuracy or calibrated confidence.

## 1. PRs

| PR | Title | Merge commit | CI (5 jobs) |
|---|---|---|---|
| #19 | M3 plan rev 3, detector benchmark | `61e681b` | green |
| #22 | 3.1 Normaliser, compare form, header/footer tagging | `cd227cb` | green |
| #23 | 3.2 Script profiler, py3langid detector, Linux x86_64 resource gate | `7c72508` | green; gate passed |
| #24 | 3.3 Pipeline wiring, migration and persistence | `fa126ed` | green |
| #25 | 3.4 API language fields, language filter, versioning | `2e52c36` | green |
| #26 | 3.5 Language evaluation | `ae5e931` | green |
| #27 | 3.6 Hardening, measurements, this record | see the PR | green (run 48329049120) |

Every change landed through a squash-merged PR, with no direct commits to `main` and no force-pushes.

## 2. Acceptance criteria → evidence

| Criterion | Evidence |
|---|---|
| **AC-3.1** round-trip, NFC, ZWJ/ZWNJ, nukta | `test_parsers_txt_docx.py::test_end_to_end_round_trip_and_provenance` (hi TXT, gu DOCX, U+095B + soft hyphen); `test_normalization.py` (properties, character table); functional gate checks 7–9 |
| **AC-3.2** languages, abstention, mixed | `test_m3_api.py::test_block_page_and_run_languages`; `test_language.py` (66 tests: boundaries 19/20 letters, 0.4999/0.5, shares, mixed 0.1999/0.2, coverage, unsupported scripts and languages); functional gate check 5 |
| **AC-3.3** U+0000 / broken ToUnicode → OCR | the existing M2 routing tests still pass; E5 tests in `test_m3_pipeline.py`; functional gate checks 10–11 (`hi-letter.native.pdf` routed to OCR, page `hi`) |
| **AC-3.4** reprocess creates run #2; run #1 unchanged | `test_m3_api.py::test_m2_run_stays_m2_and_reprocess_creates_an_m3_run`; functional gate checks 12–14 |
| Stage transitions, cancel between stages, failure codes | `test_worker.py` (`test_m3_stages_move_forward`, `test_cancel_during_m3_stage`, `test_m3_stage_failure_is_final_and_never_leaks_text`, `test_unanalysed_result_is_refused`) |
| DB CHECKs 1–7; migration up/down/up over M2 rows | `test_m3_pipeline.py` (one rejected row per CHECK, matched by constraint name; boundary rows accepted; `test_up_down_up_keeps_m2_rows`); `test_models_match_migrations` |
| Determinism, offline, provenance | `test_language.py` (3 processes, socket blocked); `test_processing_twice_is_reproducible`; functional gate check 13 (same `content_hash` on reprocess) |
| Pathological Unicode | `test_pathological_unicode_stays_fast_and_bounded`; SECURITY T22; functional gate check 16 |
| P-8 Linux x86_64 detector resources | CI step `measure_detector.py --check` (PR #23): wheels 4.60 + 15.72 MB; added peak RSS 115.8 MiB (limit 300); two workers 189.4 MiB PSS |
| 2 GiB job limit; 120 s for 50 pages; NFR-3 | CI step `measure_rss.py --runs 1 --check` on Linux x86_64 under `RLIMIT_AS` 2 GiB: all 10 inputs completed; 50-page scan 56.84 s; highest job bound 716 MiB; 50-page bound 656 MiB < 1.5 GB. Also `test_fifty_page_scan_completes_within_base_timeout` in CI |
| Fresh-clone functional gate | [m3-functional-2026-12-09-cd83f7f.log](m3-functional-2026-12-09-cd83f7f.log): 16/16 PASS |
| Evaluation | [LANGUAGE.md](../evaluation/LANGUAGE.md): dataset SHA-256 `ec216bee…13cc`, 485 rows, 0 reviewed; results `2026-12-09-168e9aa-language.json` |

## 3. Measurements (details in [LIMITS.md](../LIMITS.md))

| | Linux x86_64 (CI) | Linux arm64 (colima) | macOS arm64 (M5) |
|---|---|---|---|
| Detector added peak RSS | 115.8 MiB | 116.2 MiB | 130.7 MiB |
| Detector, two workers (PSS) | 189.4 MiB | 190.7 MiB | — |
| Installed size (py3langid + numpy) | 54.6 MiB | 68.6 MiB | 24.1 MiB |
| Highest whole-job bound | ≤ 716 MiB (see note) | — | 564 MiB |
| 50-page scan, whole pipeline | 56.84 s | — | 23.8 s |

**Note on the Linux whole-job figures:** Linux keeps `ru_maxrss` across `exec`, so the spawned job child's counter starts at the measuring parent's 524 MiB. The job-child figures on Linux are therefore upper bounds, not peaks. That every run completed under the enforced 2 GiB `RLIMIT_AS` is the direct evidence.

## 4. Migration and rollback

Migration `1affbef3300b` adds `blocks.languages`, `blocks.language_uncertain` and CHECKs `ck_blocks_lang_*`. Tested:
- upgrade to head
- a row stored, then downgrade to the M2 revision: the row is kept and the columns dropped
- upgrade again over that M2 data: the new columns are `NULL`, with no backfill
- downgrade and upgrade once more, with the text identical throughout

A run from before M3 keeps `identity@m2`, and the API reports its language fields as `null`.

## 5. Evaluation (SYNTHETIC, NOT REVIEWED, PRELIMINARY)

| Measure | Result |
|---|---|
| Long rows correct | 150/150 |
| Medium rows correct | 94/100; the other 6 abstained, none were wrong |
| Rows under 20 letters | all `und`, by design |
| Mixed rows: both languages found | 50/50 |
| Unsupported / corrupted / no-language rows that are `und` | 102/106; the 4 misses are Bhojpuri → hi and Maithili → ne, the disclosed known limit |
| hi/mr/ne rows with a score ≥ 0.5 that were correct | 145/145 |
| Normalisation invariant violations | 0 |
| End to end, native hi/gu PDF pages | 6/8 |
| End to end, OCR scans | 12/16 |

The four end-to-end misses are all `und`, not wrong labels (defect 1).

## 6. Known defects and limitations

1. **Page and document `und` on form-like documents.**
   - Lines under 20 letters count toward the coverage denominator but are never assigned, so coverage falls below `MIN_COVERAGE`.
   - This affects 2 native Hindi pages and 4 OCR scans. The block labels are correct, but the `language=` filter misses these documents.
   - The rule is as approved (§5.4). Changing it, for example by excluding unassigned short blocks from the denominator, needs an owner decision.
2. **Bhojpuri and Maithili** are labelled `hi` and `ne`. Unsupported-language recognition is not solved (P-6).
3. **`language_confidence`** is an uncalibrated detector score, not a probability (P-3).
4. **The evaluation** is synthetic and AI-written, and has not been reviewed. `REVIEW.md` lists 194 rows awaiting a reviewer.
5. **The Linux whole-job RSS method** gives upper bounds only (§3 note).
6. **The plan expected 12 native hi/gu PDF pages for the U+0000 end-to-end check**; the committed set has 8.
7. **On macOS, the M2 functional gate's `RLIMIT_AS` check** is still covered only by Linux CI.
