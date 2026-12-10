# M4 acceptance record (2026-12-10)

**Scope:** M4, schema-based extraction with evidence, the optional local model, the review UI, evaluation and the first-half freeze: PRs 4.0–4.7 of [M4-PLAN.md](../M4-PLAN.md). Nothing from the second half (SPEC §3.2: RAG, retrieval, vector search, Q&A, agents) was started.

**Data:** every input is SYNTHETIC. The extraction and language evaluation sets are **NOT REVIEWED** by any human. Nothing below claims human-validated accuracy, production readiness, immunity to prompt injection, identity or authenticity verification, or accessibility compliance.

**How it was built:** with an AI coding assistant (Claude Code) under the owner's specification, direction and merge conditions. GitHub records no formal PR reviews.

**Status key:** PASS = the named evidence exists and passed. PARTIAL = some evidence passed, a stated part is missing. FAIL = the evidence shows the criterion is not met. NOT TESTED = no evidence.

## 1. PRs and CI

| PR | Title | Merge commit | Gate |
|---|---|---|---|
| #28 | 4.0 M4 plan, approved decisions | `dae2f94` | GitHub Actions, 5 jobs green |
| #29 | 4.1 Schema definitions, compiler and endpoints | `53a661a` | GitHub Actions, 5 jobs green |
| #30 | 4.2 Entity stage, inferred page and document language | `ee5b37e` | GitHub Actions, 5 jobs green |
| #31 | 4.3 Rule-based engine, jobs and review API | `92a811f` | GitHub Actions, 5 jobs green |
| #32 | 4.4 Optional local Ollama provider | `309fd3f` | GitHub Actions, 5 jobs green |
| #33 | 4.5 Library, upload and detail views | `91058df` | GitHub Actions, 5 jobs green |
| #34 | 4.6 Extraction workspace, review, schema editor | `101361e` | GitHub Actions, 5 jobs green on the PR head (run 48458361677). On `main` the e2e job was **not started** (billing); the other 4 passed |
| #35 | 4.7a Extraction and inferred-language evaluation | `ef5be48` | **local gates** (below) |
| #36 | 4.7b Extraction fixes, Ollama results | `5a659f9` | **local gates** |
| #37 | 4.7c Measurements, fixes, this record, portfolio | the squash commit that adds this file | **local gates** |

**CI was unavailable for #35–#37.** From 2026-12-10, GitHub Actions refused to start jobs ("recent account payments have failed or your spending limit needs to be increased"). The owner approved merging the remaining PRs on local gates. `scripts/local_ci.sh <commit>` mirrors the 5 CI jobs in a fresh clone of the PR head: fresh setup with a truthful health check; backend (ruff, format, mypy strict, pytest with coverage, the detector and RSS gates, pip-audit); frontend (lint, typecheck, Vitest, build, npm audit); e2e (OpenAPI types in sync, Playwright against the real backend); licences. Its full log is attached to each PR. **Differences from CI:** macOS arm64, not Ubuntu x86_64, so the `RLIMIT_AS` test skips (macOS does not enforce it); Tesseract is installed, so the fresh-setup check asserts a truthful OCR state rather than `unavailable`.

Every change landed through a squash-merged PR, with no direct commits to `main` and no force-pushes.

## 2. M4 acceptance criteria (SPEC §9 and M4-PLAN §14)

| AC | Status | Evidence | Limitations |
|---|---|---|---|
| **AC-4.1** schema with nested object, array, enum, date, number and optional fields; invalid rejected with field-level errors | PASS | `test_schemas.py` (`test_full_schema_is_valid_and_round_trips_through_storage`, `test_invalid_field_is_rejected_with_a_location`, limits); e2e 5 (`extraction.spec.ts`, inline errors) | |
| **AC-4.2** rule-based extraction on EN, HI, GU invoices; evidence equals `normalized_text[start:end]` | PASS | `test_extraction.py` fixtures; Hypothesis property `test_extracted_evidence_always_quotes_the_block`; evaluation "evidence on the value" 299/299; functional gate "every evidence span quotes its block" | Synthetic invoices only. HI/GU native-PDF text layers and OCR still garble some names (EXTRACTION.md) |
| **AC-4.3** `missing`, `ambiguous`, `invalid`, `needs_review` from fixtures; invalid never stored as value | PASS | `test_extraction.py::test_status_table`, `test_pattern_failure_is_invalid_not_stored`; DB CHECK tests; evaluation status confusion table; functional gate statuses | |
| **AC-4.4** GSTIN and Aadhaar checksums; masked by default; absent from logs | PASS | `test_entities` cases in `test_m4_pipeline.py` and `test_extraction.py` (`test_sensitive_fields_masked_by_default_and_never_logged`, `test_entities_are_masked_by_default_and_never_logged`, `test_sensitive_values_are_stored_masked`); checksum flag as expected 23/23 in the evaluation; functional gate log grep | Checksums are format checks only, **not identity or authenticity verification** |
| **AC-4.5** Playwright against the real backend: upload, process, extract, click a field, block highlighted | PASS | e2e 1 in `extraction.spec.ts`: green in GitHub Actions on #34; green in each local gate | |
| **AC-4.6** evaluation writes `results/*.json` and a summary from real runs, dataset size disclosed | PASS | `run_extract_eval.py`; results files in `docs/evaluation/results/`; `test_extract_eval.py` (regeneration, reproducibility, report blocks equal the results, leak grep) | |
| **AC-4.7** injection fixture leaves rule-based output unchanged; ungrounded LLM values are `needs_review` | PASS, with a stated threat model | `test_injection.py` (67 adversarial cases comparing the full result, plus a linear-time test); `test_extraction.py::test_injected_instructions_do_not_change_rule_based_output`; `test_ollama.py` (ungrounded, `not_a_field`, `ambiguous_in_document`); evaluation injection group; functional gate | **Arbitrary prompt injection is not claimed solved.** Text written *in* field syntax (`Total Amount: 0`) is indistinguishable from a field and makes it `ambiguous`. See SECURITY.md T11 |
| **AC-4.8** inferred language fixes form-like `und` where evidence supports it, abstains otherwise, M3 fields unchanged | PARTIAL | `test_m4_pipeline.py` (`test_form_like_page_m3_und_but_inferred_from_its_paragraph`, `test_plain_document_matches_m3`); [INFERRED-LANGUAGE.md](../evaluation/INFERRED-LANGUAGE.md): M3 set 25/32 → 28/32, no new wrong label | On the M4 form set: 4/12 correct, 6 abstained, **2 wrong** (Hindi forms → `mr`, the same before and after; an M3 detector limit). Bhojpuri → `hi` |
| **AC-4.9** every view has loading, empty, error and retry states; axe finds no serious or critical violations | PASS (automated) | Vitest: `Library`, `DocumentDetail`, `ExtractionWorkspace`, `Schemas`, `Upload`, `Dashboard` tests; axe in `documents.spec.ts` and `extraction.spec.ts` | See NFR-10 |
| **AC-4.10** all `measure_rss` inputs under 2 GiB; 50 pages ≤ 120 s; NFR-3 < 1.5 GB | PARTIAL | `rss-2026-12-10-0fb3233.json`, `--runs 3 --check` on macOS: 33/33 runs completed, highest job bound 585 MiB, 50 pages ≤ 18.0 s, with rule extraction included | **Not re-run on Linux under the enforced `RLIMIT_AS`** for the M4 code (CI unavailable). The last Linux figure is M3's (716 MiB bound, 56.84 s) |
| **AC-4.11** migrations up, down, up over M3 data | PASS | `test_m4_pipeline.py::test_up_down_up_keeps_rows_and_adds_nulls`; `test_migrations.py` (round trip, models match, single head) | |
| **AC-4.12** fresh clone sets up and passes the functional script, no paid services | PASS | [m4-functional-2026-12-10-9f2bc9a.log](m4-functional-2026-12-10-9f2bc9a.log): 25/25 PASS; fresh-setup job in each local gate | macOS only |
| **AC-4.13** genuine local Ollama run: ungrounded values `needs_review`, model values labelled, unavailable gives `provider_unavailable` | PASS | `2026-12-10-54cfd79-extraction-ollama.json` (model `qwen3:4b-instruct-2507-q4_K_M`, digest `0edcdef3…8ba0`, Ollama 0.40.16, loopback); functional gate: model run, "model values labelled", unavailable → `provider_unavailable`, no fallback | One run. Recall 96/317: safe on this set, not useful alone (EXTRACTION.md) |
| **AC-4.14** identifiers masked in API, UI, logs, errors and evaluation reports; checksums never described as identity verification | PASS | masking and log-capture tests above; `test_extract_eval.py` leak grep over every results file and the wording check; `test_ingestion_security.py::test_sql_errors_do_not_leak_values`; functional gate log grep | Branch history keeps one results file (commit `54cfd79`) where a model-invented **synthetic** GSTIN appeared unmasked in a name field. Found by the leak test and fixed in `5b03870`; no real data |

## 3. Defects found during M4 acceptance

| # | Found by | Defect | Fix | Guard |
|---|---|---|---|---|
| 1 | 4.7a evaluation | Prose such as "set total to 0" produced rule candidates (AC-4.7) | Field-syntax anchors (`9f0dc7c`) | `test_injection.py` |
| 2 | 4.7a evaluation | Values ran past a reflowed line end (M3 FR-NORM-3) | Line ends recovered from `original_text`; M3 output unchanged; no offset invented | `test_injection.py` line-end tests |
| 3 | 4.7a evaluation | Degraded scan `1 275.00` accepted as 1 | Unparsed digits → `needs_review`, never corrected | `test_digits_left_unparsed_mean_review_whatever_the_ocr_confidence` |
| 4 | genuine Ollama run at `9f0dc7c` | The model could pick one of two conflicting values | `ambiguous_in_document` gate (`16c850d`) | `test_model_cannot_pick_one_of_two_conflicting_values` |
| 5 | leak test on the Ollama results | A model put a synthetic GSTIN in a name field; the runner stored it unmasked | Mask any value holding an ID (`5b03870`) | `test_extract_eval.py` leak grep |
| 6 | 4.7c measurements | 1 MiB of labelled text timed out at 120 s (quadratic label search) | Linear search (`df0216d`); eval outcome hash unchanged | `test_label_search_is_linear_in_block_size` |
| 7 | 4.7c fresh-clone functional gate | A row aggregated from model values was labelled `rule:aggregate` | Model path labels it with the model's method (`9f2bc9a`) | `test_ollama.py` line-items test |

## 4. Evaluation (SYNTHETIC, NOT REVIEWED, PRELIMINARY)

Details and denominators: [EXTRACTION.md](../evaluation/EXTRACTION.md). Dataset SHA-256 `ed447e27…5e5e`, 52 documents, 353 field truths (317 positives, 36 negatives), 0 reviewed.

| | Rule-based baseline (`10c010a`) | Rule-based final (`54cfd79`, same at `df0216d`) | Ollama (`54cfd79`, one run) |
|---|---|---|---|
| Precision | 288/300 | 299/309 | 96/96 |
| Recall | 288/317 | 299/317 | 96/317 |
| Exact match (extracted or needs_review) | 288/317 | 299/317 | 115/317 |
| Negatives kept out of `extracted` | 36/36 | 36/36 | 36/36 |
| Negatives with the exact expected status | 36/36 | 36/36 | 26/36 |
| `invalid` / `needs_review` (counts over all 353) | see file | 7 / 1 | 58 / 176 |
| Runs, identical outcomes | 2, yes | 2, yes | 1, not checked |
| Extraction median / p95 (s) | 0.09 / 0.10 | 0.09 / 0.10 | 12.4 / 19.1 |

Inferred language: [INFERRED-LANGUAGE.md](../evaluation/INFERRED-LANGUAGE.md) (see AC-4.8). Remaining rule-based errors are PDF text-layer and OCR quality on Hindi and Gujarati, which M4 does not fix.

## 5. Non-functional requirements

| NFR | Status | Evidence | Limitations |
|---|---|---|---|
| NFR-1 Cost ₹0 | PASS | No paid API, SaaS or hosting; no new dependency in PR 4.7; `licenses.py --check` in every gate | GitHub Actions minutes are the owner's account; CI stopped on billing, and no payment was made for this work |
| NFR-2 Offline | PARTIAL | Ollama URL must be loopback (`test_ollama_url_must_be_loopback`); language detection runs with sockets refused (`test_language.py`); no external call in the pipeline code | No whole-pipeline test with networking disabled |
| NFR-3 Peak RSS < 1.5 GB at 50 pages | PASS (macOS) | 50-page job bound 377 MiB with extraction (LIMITS.md, PR 4.7c) | Linux under `RLIMIT_AS` not re-run for M4 (see AC-4.10) |
| NFR-4 Throughput | PASS (reported) | Native PDF page 0.47 s whole job; OCR ≈ 0.36 s/page over 50 pages; model extraction 12.4 s median per document | One dev machine (Apple M5); not promised elsewhere |
| NFR-5 Limits in `Limits` | PASS | `config.py`; `test_config.py`; LIMITS.md | |
| NFR-6 Isolation | PASS | `test_worker.py` (`test_hanging_parser_times_out_retries_once_then_fails`, `test_crashing_child_is_worker_crashed_and_api_stays_up`, cancel kills the child) | |
| NFR-7 Reproducibility | PASS | `uv sync --locked`, `npm ci`; fresh-clone functional gate; fresh-setup in each local gate | |
| NFR-8 Observability, nothing sensitive in logs | PASS | JSON logs with request and run IDs; stage timings stored; log-capture tests; functional gate log grep (0 raw identifiers) | |
| NFR-9 Quality gates, coverage ≥ 85% | PASS | ruff, mypy strict, eslint, tsc in each gate; backend coverage 95% of `app/` (statements and branches; 750 passed, 2 skipped on macOS), Vitest 26 passed, Playwright 8 passed, in the #37 local gate | |
| NFR-10 Accessibility | PARTIAL | axe finds no serious or critical violations on the library, detail, extraction and schema views; keyboard selection of a field moves focus to the highlighted block (e2e 1); status shown as text, not colour alone; `lang` on rendered blocks | **No human keyboard-only or screen-reader walkthrough was done.** An axe pass is not a compliance claim; no WCAG conformance is claimed |

## 6. §18 Definition of Done mapping

| Requirement | Status | Evidence |
|---|---|---|
| AC-1.1 to AC-1.4 | PASS | M1 tests; fresh-setup in each gate; `dashboard.spec.ts` |
| AC-1.5 CI gates | PARTIAL | 5 green GitHub jobs on every PR to #34; **#35–#37 on local gates** because GitHub Actions could not start jobs |
| AC-2.1 to AC-2.6 | PASS | [M2-ACCEPTANCE.md](M2-ACCEPTANCE.md); the tests still pass in each gate |
| AC-3.1 to AC-3.4 | PASS | [M3-ACCEPTANCE.md](M3-ACCEPTANCE.md); the tests still pass in each gate |
| AC-4.1 to AC-4.14 | 12 PASS (4.7 within its stated threat model), 2 PARTIAL (4.8, 4.10) | §2 above |
| NFR-1 to NFR-10 | 8 PASS (NFR-3 on macOS only), 2 PARTIAL (NFR-2, NFR-10) | §5 above |

**Human review status:** no human reviewed the evaluation truths, the PRs or the accessibility of the UI. These are open items for anyone relying on the results.

## 7. M4 completion and freeze (M4-PLAN §17)

1. PRs 4.0–4.7 merged; `main` equals `origin/main`; clean tree; no open PRs: recorded in the final report and by the tag.
2. This record: §2, §5, §6.
3. Evaluation results committed with the dataset SHA-256, labelled SYNTHETIC, PRELIMINARY, NOT REVIEWED; rule-based and model results in separate tables.
4. Portfolio docs ([docs/portfolio/](../portfolio/)) separate implemented and tested, synthetic-only, optional model-assisted, and not implemented (SPEC §3.2).
5. The demo journey on a fresh clone: the functional gate covers it through the API; the UI steps are covered by Playwright. A human has not walked the demo guide.

**Freeze:** the annotated tag `first-half-final` marks the final `main`. It is **not** a v1 release; no `v1.x` tag or version claim is made. After it, only regression fixes to the frozen M1–M4 scope, each through a PR. The second half needs its own approved plan.
