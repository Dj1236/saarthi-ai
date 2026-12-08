# Milestone 3 Plan: Multilingual Document Understanding

Status: **PROPOSED, awaiting approval.** Nothing in this plan is implemented. No dependency has been installed and no model has been downloaded for M3. This plan refines [IMPLEMENTATION-PLAN.md](IMPLEMENTATION-PLAN.md) §M3 against the code on `main` at the end of M2.

Scope: Unicode normalisation (FR-NORM-1 to FR-NORM-5), script and language detection (FR-LANG-1 to FR-LANG-6), their persistence and API exposure, and an M3 evaluation. Acceptance is AC-3.1 to AC-3.4 in [SPEC.md](SPEC.md) §9. Entities, extraction and the product UI stay in M4. Nothing from the second half is in scope.

---

## 1. Starting point (verified on `main`)

| Area | Already present | Gap for M3 |
|---|---|---|
| Schema | `blocks.script`, `language`, `language_confidence` (CHECK 0–1), `is_mixed`; `pages.primary_language`, `languages`; `processing_runs.primary_language`, `languages`, `content_hash`; `BlockType.HEADER` / `FOOTER` | No per-block language shares (FR-LANG-4); no stored `uncertain` flag (FR-LANG-3); `content_hash` is never written |
| Normalisation | `normalized_text = original_text`; `components.normalizer = "identity@m2"`, `normalization_applied: false` (D4) | All of FR-NORM-1 to FR-NORM-5 |
| Language | Columns exist and are always `null` | All of FR-LANG-1 to FR-LANG-6 |
| Run states | `normalizing`, `detecting_language` exist in `states.py`; `normalizing` is passed through only while persisting; `detecting_language` is never entered | Enter both stages for real |
| AC-3.3 (broken Indic ToUnicode) | Implemented in M2: any control character routes a page to OCR; Chromium-made HI/GU PDFs are committed fixtures and are routed (`docs/evaluation/README.md`) | Only a cross-reference and a regression test that the M3 stages leave routing unchanged |
| AC-3.4 (reprocess) | `POST /versions/{vid}/runs`; `test_reprocess_creates_new_run_and_keeps_old` | Assert that run #1's blocks keep their M2 values after run #2 uses the M3 normaliser |
| Garbled native blocks | Stored next to OCR blocks on routed pages; choosing between them is marked as M3 work in ARCHITECTURE §4b | Language detection must not count garbled native text (decision E5) |
| API | `language`, `script` and `normalized_text` already serialised for blocks | Page and run language distributions; `language` filter on `GET /documents` (SPEC §6) |
| Dependencies | None for M3 | lingua (E1); Hypothesis for tests (E3) |

---

## 2. Decisions needing approval

| # | Proposal | Why |
|---|---|---|
| E1 | **Add `lingua-language-detector`** (Apache-2.0; ARCHITECTURE §3 already names it). Build the detector from a fixed candidate set: `en`, `hi`, `gu`, `mr`, `ne` (FR-LANG-6). Measure the wheel size and the per-child load time and RSS *before* merging; stop and report if the wheel is over 150 MB or the child peak rises by more than 300 MiB | It is the approved detector; restricting languages bounds memory and keeps results explainable |
| E2 | **Run normalisation and detection inside the job child**, after parsing and OCR. The child returns enriched blocks; the parent re-validates them (as for parse results) and persists in the same single transaction | Text is untrusted, so it stays in the isolated, killable process under the same timeout and memory limits. The parent never loads lingua |
| E3 | **Add Hypothesis as a dev-only dependency** (MPL-2.0, which `scripts/licenses.py` does not forbid) for normalisation property tests | ARCHITECTURE §3 lists it; property tests are the right tool for "never removes ZWJ/ZWNJ" invariants |
| E4 | **One migration:** add `blocks.languages` (JSON, nullable: `[{code, share}]`) and `blocks.language_uncertain` (bool, default false). Keep `content_hash` as the SHA-256 of the run's normalised text, written in M3 | FR-LANG-4 needs per-block shares; FR-LANG-3 needs an explicit flag, so "uncertain" is never inferred from `und` alone |
| E5 | **Garbled native text is excluded from language statistics.** On a page routed because of control characters, native blocks keep `language = null` and `script` from the profiler, with a warning; OCR blocks carry the page's language. No automatic native-vs-OCR *replacement* in M3 | Otherwise U+0000-garbled text would skew page and document language. Picking one source per page changes the data contract and is better decided with the M4 UI |
| E6 | **Normaliser and detector versions are recorded per run** (`components.normalizer = "saarthi-norm@m3.1"`, `components.language_detector = "lingua@<version>+script-profile@m3.1"`, `normalization_applied: true`). Existing runs keep `identity@m2`; users reprocess to upgrade | FR-VER-3; old runs are immutable (FR-VER-2) |
| E7 | **M3 evaluation is synthetic and authored in the repo:** language-ID and normalisation fixtures written for this project (no downloaded corpora). Results labelled preliminary | ₹0, no licence risk; same reporting rules as the OCR evaluation |

---

## 3. In scope and out of scope

**In scope:**
- FR-NORM-1 to FR-NORM-5, including header/footer tagging for PDFs with 3 or more pages (tagged, never deleted).
- FR-LANG-1 to FR-LANG-6: script profile, restricted lingua detection, `und` / uncertain rules, mixed-text shares, page and document distributions.
- Persisting the above; exposing it on existing endpoints; the `language` filter on `GET /documents`.
- Real `normalizing` and `detecting_language` stages, with timings and cancellation between stages.
- M3 evaluation (normalisation invariants, script and language accuracy, abstention rate).
- Docs: ARCHITECTURE §6 as built, LIMITS (memory and time with lingua), SECURITY (new threats), API-USAGE, DEPENDENCIES, M3 acceptance record.

**Out of scope:**
- Entities, schema-driven extraction, the Ollama provider, the product UI (M4).
- Automatic replacement of native text by OCR text (E5).
- Transliteration, translation, spelling correction, Indic digit conversion in stored text.
- Languages beyond the candidate set; handwriting.
- RAG, embeddings, search, Q&A (second half).
- Frontend changes: none in M3. `lang` attributes and fonts arrive with the M4 UI.

---

## 4. Data flow after M3

```
child: parse → (OCR) → normalise blocks → script profile → lingua (restricted) → page/doc distribution
        └─ returns ParsedDocument + NormalisedBlock[] (original_text unchanged)
parent: re-validate → persist pages, blocks, distributions, content_hash → final status (one transaction)
```

- `original_text` is never modified. `normalized_text` is derived from it.
- Header/footer tagging needs all pages, so it runs in the child after the last page.
- The worker moves the run through `normalizing` and `detecting_language` from child progress messages, as it already does for `ocr_processing`.
- A failure inside normalisation or detection is a deterministic error with new codes (proposed: `normalization_failed`, `language_detection_failed`), not retried. Detection that cannot decide is *not* a failure: it gives `und`.

---

## 5. Task breakdown (sequential PRs)

Every PR runs the full local checks, needs all five CI jobs green, and stays inside its listed scope.

### PR 3.1: Normaliser (pure functions, no pipeline wiring)
- `app/normalization/text.py`: FR-NORM-1/2/3 for one block; FR-NORM-5 `compare_form()` (query-time only, never stored).
- `app/normalization/layout.py`: FR-NORM-4 header/footer detection on a list of pages.
- Hypothesis dev dependency (E3) with licence and audit checks.
- **Acceptance:**
  - Property tests: ZWJ, ZWNJ, nukta, virama, matras, danda, double danda and Indic digits survive for any input (code-point assertions); output is NFC; idempotent (`n(n(x)) == n(x)`).
  - De-hyphenation and reflow touch only Latin-script runs (tests with Hindi and Gujarati lines ending in `-`).
  - C0/C1 controls removed except `\n` and `\t`; soft hyphens and BOMs removed.
  - Header/footer: tagged on ≥ 60% of pages at the same position for PDFs with ≥ 3 pages; never on 1–2 page documents; no block deleted.
  - `compare_form()` is NFKC + casefold + whitespace fold and is not used by any persistence code (test).

### PR 3.2: Script profiler and language detector (pure functions)
- `app/language/script.py`: character shares for Latin, Devanagari (U+0900–097F, A8E0–A8FF), Gujarati (U+0A80–0AFF), other.
- `app/language/detect.py`: lingua restricted to the candidates plausible for the scripts present; FR-LANG-3 thresholds; FR-LANG-4 shares; FR-LANG-5 distributions.
- lingua dependency (E1), with the size, load-time and RSS measurement recorded in the PR before merge.
- **Acceptance:**
  - Script profile is deterministic and exact on fixed strings.
  - `< 20` letters or top confidence `< 0.5` gives `und` and `uncertain = true`.
  - Devanagari text reports a confidence and can return `mr` or `ne`; it is never hard-coded to `hi`.
  - Gujarati-script text never yields a Latin-only language.
  - Same input gives the same output across runs (determinism test).
  - No network access at import or detection time (test with sockets blocked).

### PR 3.3: Pipeline wiring, migration and persistence
- Migration for E4 (up and down tested; `test_models_match_migrations` green).
- Child runs PR 3.1 and 3.2 after parsing; progress messages drive `normalizing` and `detecting_language`; cancellation is checked between stages.
- Parent re-validates and persists `normalized_text`, block language fields, page and run distributions, `content_hash`; `components` per E6.
- E5 handling for routed pages.
- **Acceptance:**
  - AC-3.1: Hindi and Gujarati TXT and DOCX fixtures: `original_text` byte-equal to source; `normalized_text` equals NFC(source) apart from the whitespace rules; ZWJ/ZWNJ asserted by code point.
  - A normalisation or detection exception fails the run with its code and stores no pages (one transaction).
  - Garbled native blocks on routed pages do not contribute to page or run language.
  - Timeout, cancel and restart recovery still pass their existing tests.
  - Existing M2 tests that asserted `normalized_text == original_text` are updated only where M3 behaviour legitimately changes them, each change explained in the PR.

### PR 3.4: API exposure and versioning
- Page and run language distributions in `/runs/{rid}`, `/runs/{rid}/pages`; block `languages`, `language_uncertain`.
- `language` filter on `GET /documents` (primary language of the latest run).
- `docs/API-USAGE.md` updated; its examples stay executed by the doc test.
- **Acceptance:**
  - AC-3.2 at API level on EN, HI, GU, EN+HI, EN+GU fixtures.
  - AC-3.4: reprocessing an M2 run creates run #2 with the M3 components; run #1's blocks still have `identity@m2` values and `language = null`; "latest" resolves to run #2.
  - OpenAPI schema and frontend generated types still build.

### PR 3.5: M3 evaluation
- Authored fixtures (E7) under `data/evaluation/language/`: short and long blocks, mixed EN+HI and EN+GU, Marathi and Nepali confusion probes, numerals-only and under-20-letter blocks; plus the existing OCR dataset run end to end.
- `scripts/eval/run_lang_eval.py` → `docs/evaluation/results/<date>-<sha>-language.json`.
- **Metrics:** block and document primary-language accuracy per language and source (native, OCR); abstention (`und`) rate reported separately; mixed-share error; script-profile accuracy; normalisation invariant violations (must be 0).
- **Acceptance:** results committed with dataset size next to every number; labelled preliminary and synthetic; the README table is checked by a test against the JSON (as for OCR).

### PR 3.6: Hardening, measurements and acceptance record
- Re-run `scripts/measure_rss.py` with M3 stages; update LIMITS.md (child peak, lingua load time, per-page cost).
- SECURITY.md: pathological Unicode (very long combining sequences, bidi controls, huge single-line blocks) bounded by existing block and page limits; add tests.
- Fresh-clone functional gate (as in M2), `docs/acceptance/M3-ACCEPTANCE.md`, portfolio docs updated with evidence only.
- **Acceptance:** AC-3.1 to AC-3.4 each mapped to a passing test; all five CI jobs green on `main`; no metric without a committed source.

**Dependencies:** 3.1 and 3.2 are independent of each other; 3.3 needs both; 3.4 needs 3.3; 3.5 needs 3.4; 3.6 is last.

---

## 6. Test strategy

| Layer | What |
|---|---|
| Unit | Normaliser rules, script profiler, thresholds, distributions, header/footer detection |
| Property (Hypothesis) | Preservation of Indic marks, NFC output, idempotence, `original_text` never changed |
| Integration | Full pipeline on TXT, DOCX, native PDF, scanned PDF, PNG and JPEG in HI, GU, EN and mixed |
| Regression | All 328 existing tests; U+0000 routing unchanged; reprocess immutability; timeout, cancel and recovery |
| Security | No network at detection time; pathological Unicode within limits; no document text in logs (existing redaction test extended to language warnings) |
| Evaluation | PR 3.5, reproducible from committed fixtures and scripts |

No test is skipped, xfailed or loosened to make CI green.

---

## 7. Evaluation dataset and ground truth

- **Source:** sentences written for this project in English, Hindi and Gujarati, plus Marathi and Nepali probes, committed with a `SYNTHETIC` marker. No downloaded corpus.
- **Ground truth:** the language of each authored segment is known by construction and stored in `*.truth.json`; mixed blocks record the character share of each segment.
- **OCR path:** the existing 16-document OCR dataset is reused; its truth text gives the expected language per page.
- **Size target:** about 150–250 blocks across languages; with fewer than 100 items per group, results are labelled preliminary.
- **Known bias:** authored text is cleaner and less varied than real documents; Marathi and Nepali probes are few. Stated in the results summary.

---

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| lingua wheel or memory larger than expected | Measure in PR 3.2 before merge; stop and report against the E1 thresholds |
| Hindi vs Marathi confusion on short Devanagari text | FR-LANG-3 abstention; probes in the evaluation; report confusion, never hide it |
| Garbled native text skews language | E5 exclusion |
| Normaliser silently alters Indic text | Property tests with code-point assertions; `original_text` never touched |
| Per-run lingua load time in every spawn child | Measured in PR 3.2; if material, load only the languages for the scripts present |
| M2 tests depend on `normalized_text == original_text` | Updated only where behaviour legitimately changes, each listed in the PR |
| Determinism across platforms (macOS vs Linux CI) | Determinism test runs in CI; versions pinned in the lockfile |
| Scope creep into M4 (entities, UI, native-vs-OCR choice) | Out-of-scope list; any change needs approval |

---

## 9. Resource and disk estimates (to be measured, not assumed)

- **Disk:** lingua wheel size unknown until measured (the library bundles language models; recorded in PR 3.2 before merge). Hypothesis is small. Evaluation fixtures under 1 MB. Free disk at planning time: about 218 GiB.
- **Memory:** M2 child peak is at most 442 MiB (LIMITS.md). Target after M3: still below the 2 GiB per-child `RLIMIT_AS` and NFR-3's 1.5 GB for a 50-page PDF; measured in PR 3.6.
- **Time:** measured per page for normalisation and detection; NFR-4 budgets are unchanged.
- **Cost:** ₹0. No hosted service, no paid API, no model download beyond the lingua package itself.

---

## 10. Dependency and licence review

| Package | Licence | Use | Status |
|---|---|---|---|
| lingua-language-detector | Apache-2.0 | Runtime, child only | Needs approval (E1); size and RSS measured first |
| hypothesis | MPL-2.0 | Dev and test only | Needs approval (E3); MPL-2.0 is not on the forbidden list |

Both are checked by `pip-audit` and the licence policy job in CI. No AGPL. No GPL at runtime.

---

## 11. Expected portfolio evidence

- `docs/acceptance/M3-ACCEPTANCE.md` with AC-3.1 to AC-3.4 mapped to tests and CI runs.
- Language evaluation JSON and README table (synthetic, preliminary).
- Updated LIMITS.md measurements with M3 stages.
- Portfolio docs updated only with claims backed by those files.

---

## 12. Effort estimate

Six PRs. M2 took 12 PRs (#5–#16, including the acceptance record), merged between 2026-12-06 and 2026-12-08. On that basis M3 is about **2–3 days of directed AI-assisted sessions**, plus the owner's time to approve E1–E7 and review the acceptance evidence. The largest uncertainty is PR 3.2 (lingua size and memory) and PR 3.5 (authoring a credible evaluation set).

---

## 13. After M3: M4 outline (not planned in detail, not started)

M4 depends on M3's normalised text (evidence offsets point into `normalized_text`) and language fields.

- **Schemas:** definition model, validation with field-level errors, compiler, endpoints, seeded invoice, letter and form schemas (AC-4.1).
- **Extraction:** rule-based provider, typed coercion, grounding (evidence must be an exact substring of `normalized_text`), statuses `missing` / `ambiguous` / `invalid` / `needs_review`, extraction runs and review PATCH (AC-4.2, AC-4.3, AC-4.7).
- **Entities:** deterministic extractors with GSTIN and Aadhaar-like checksums, masking by default, log redaction (AC-4.4).
- **Optional local LLM:** Ollama provider, off by default, grounded or `needs_review`; uses a model already on the machine (no download).
- **UI:** upload, library, document detail with page image and block overlay, original vs normalised text, history, extraction workspace, schema editor, `lang` attributes and self-hosted Noto fonts, axe checks (AC-4.5, NFR-10).
- **Evaluation and gate:** field and entity P/R/F1 per language and format, NFR-3 measurement, M4 acceptance record and the first-half Definition of Done.

The second half (RAG, hybrid retrieval, grounded Q&A, citation verification, advanced evaluation, release) needs its own approved scope and plan.
