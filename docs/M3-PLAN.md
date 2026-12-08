# Milestone 3 Plan: Multilingual Document Understanding

Status: **PROPOSED (revision 2, 2026-12-08), awaiting approval.** Nothing in this plan is implemented. No project dependency has been added and no model has been downloaded. The detector choice comes from the measured benchmark in [evaluation/m3-detector-benchmark/README.md](evaluation/m3-detector-benchmark/README.md).

**Scope:**
- Unicode normalisation (FR-NORM-1 to FR-NORM-5).
- Script and language detection (FR-LANG-1 to FR-LANG-6) for `en`, `hi`, `gu`, `mr` and `ne`.
- Storing and exposing the results, plus an M3 evaluation.
- Acceptance: AC-3.1 to AC-3.4 in [SPEC.md](SPEC.md) §9, plus the criteria below.

Entities, extraction and the product UI stay in M4. Nothing from the second half is in scope.

**Fixed constraints from the owner:**
- ₹0 cost; local only.
- Nepali stays a required language.
- Any dependency wheel or package is at most 150 MB.
- Added memory is at most 300 MiB.
- No model downloads.
- No existing security, timeout or resource limit is weakened.

---

## 1. Starting point (verified on `main` at `6477a4c`)

| Area | Present | Gap for M3 |
|---|---|---|
| Schema | Blocks: `script`, `language`, `language_confidence` (CHECK 0–1), `is_mixed` (NOT NULL, default false). Pages and runs: `primary_language`, `languages`. Runs: `content_hash`. Block types `header` and `footer` exist | Per-block language shares; a nullable uncertainty flag; `content_hash` is never written |
| Normalisation | `normalized_text = original_text`; `normalizer = "identity@m2"`; `normalization_applied: false` (D4) | All of FR-NORM |
| Language | Columns exist and are always `null` | All of FR-LANG |
| Run states | `normalizing` and `detecting_language` exist in `states.py`. From `queued`, only `validating` and `cancelled` are allowed (PR #21) | Enter both stages for real |
| AC-3.3 | Delivered in M2: any control character routes a page to OCR, and the Chromium-made Hindi and Gujarati PDFs are routed | A regression test that M3 leaves this unchanged |
| AC-3.4 | `test_reprocess_creates_new_run_and_keeps_old` | Run #1 keeps its M2 values once run #2 uses M3 |
| API | Blocks already return `language`, `script` and `normalized_text` | Language distributions; a `language` filter on `GET /documents` (SPEC §6) |

---

## 2. Decisions E1–E7 (revised from measured evidence)

| # | Decision | Evidence and reason |
|---|---|---|
| **E1** | **Detector: py3langid 0.4.0** (BSD-3-Clause) with **numpy 2.5.5** (BSD-3-Clause), pinned. Lingua is **rejected**. Fallback if the Linux re-measurement fails: pycld2 0.42 (Apache-2.0), with `language_confidence = null`. | Benchmark §2–3: wheel 4.39 MiB plus numpy 5.26 MiB (macOS) or 14.99 MiB (Linux); installed 28.4 MiB; **+134.3 MiB** RSS; 0.235 s to load; all five languages, Nepali included; native candidate restriction; deterministic. Lingua has no `ne`, and its wheel is 162–165 MiB. **Condition:** PR 3.2 re-measures on Linux CI and stops if a value exceeds 150 MB or +300 MiB. |
| **E2** | Normalisation and detection run **inside the job child**. The parent re-validates their output and persists it in the existing single transaction. | Text is untrusted, so it stays inside the killable child with its timeout and memory limits. The parent never imports py3langid or numpy. Cost: about 0.24 s and about 134 MiB per child (≤ 2 children). |
| **E3** | **Hypothesis** as a dev and test dependency only (MPL-2.0, not on the licence policy's forbidden list). | Property tests for the Indic-preservation and idempotence invariants. |
| **E4** | One migration: `blocks.languages` (JSON, nullable) and `blocks.language_uncertain` (BOOLEAN, **nullable**), with CHECK constraints; `content_hash` written for M3 runs. `is_mixed` is **derived** (§5.3). | Semantics in §5. Existing rows are not backfilled. |
| **E5** | Blocks are **excluded from detection** when their `original_text` contains a C0 control other than `\t`, `\n` or `\r`. Their result is `language = 'und'`, `language_uncertain = true`, and the run gets warning `language_skipped_control_chars` (a count only). The same applies to native blocks on pages that M2 routed to OCR because of control characters. Excluded blocks do not count towards page or document distributions. There is no automatic replacement of native text by OCR text. | Benchmark §5.3: U+0000-interleaved Hindi and Gujarati were still labelled `hi` and `gu`. The control-character signal is the one M2 already uses. |
| **E6** | Provenance is recorded per run in `components` (§5.5), including the Unicode data version and the detector configuration. M2 runs keep `identity@m2`; users reprocess to upgrade. | FR-VER-3, plus the reproducibility requirement. |
| **E7** | The evaluation is SYNTHETIC and written in the repo, with an independent spot-check of the ground truth (§7). No downloaded corpora. | ₹0, no licence risk; the benchmark set showed that clean long sentences do not tell detectors apart. |

---

## 3. In scope and out of scope

**In scope:**
- FR-NORM-1 to FR-NORM-5, including `compare_form()`. FR-NORM-5 requires it, even though M4 will be its first user.
- FR-NORM-4 header/footer tagging: blocks are tagged, never deleted.
- FR-LANG-1 to FR-LANG-6 for en, hi, gu, mr and ne.
- Real `normalizing` and `detecting_language` stages.
- Storage, API exposure, and the `language` filter on `GET /documents`.
- The M3 evaluation.
- Documentation: ARCHITECTURE §6 as built, LIMITS, SECURITY, API-USAGE, DEPENDENCIES, and the M3 acceptance record.

**Out of scope:**
- Entities, extraction, the Ollama provider and the product UI (M4).
- Automatic native-vs-OCR replacement.
- Transliteration, translation and spelling correction.
- Converting Indic digits in stored text.
- Romanised Hindi or Gujarati: Latin-script letters are treated as English (§5.2).
- Languages beyond the five; handwriting.
- RAG, embeddings, search and Q&A.
- Frontend changes.

---

## 4. Normalisation semantics (deterministic)

`normalized_text = N(original_text)`. `original_text` is never modified. N applies these steps in order:

1. **Line endings:** `\r\n` and lone `\r` become `\n`.
2. **NFC**, using Python's `unicodedata` at the Unicode version recorded on the run.
   - NFC is canonical-equivalence normalisation. It **may change code points**:
     - U+0958–U+095F (क़ ख़ ग़ ज़ ड़ ढ़ फ़ य़) are composition exclusions, so NFC turns each one into its base letter followed by nukta U+093C.
     - Runs of combining marks are put into canonical order.
   - The text stays canonically equivalent to the original. Tests check `NFC(normalized) == NFC(original modulo the rules below)` and canonical equivalence; they do **not** check identical code points for these characters. The original code points remain in `original_text`.
3. **Remove** these characters; each class removed gets a count-only run warning:
   - C0 controls except `\t` and `\n`; DEL U+007F; C1 U+0080–U+009F
   - U+00AD (soft hyphen)
   - U+FEFF (BOM, anywhere)
   - bidi controls U+200E, U+200F, U+202A–U+202E, U+2066–U+2069, U+061C
4. **Keep unchanged:**
   - ZWJ U+200D, ZWNJ U+200C and ZWSP U+200B
   - all combining marks (nukta, virama, matras, anusvara, visarga, candrabindu)
   - danda U+0964 and double danda U+0965
   - all punctuation
   - all digits (ASCII, Devanagari, Gujarati)
   - letters of every script, including unsupported ones
5. **Horizontal whitespace** means `\t`, U+0020, U+00A0, U+202F, U+2000–U+200A, U+205F and U+3000.
   - A run that contains `\t` becomes a single `\t` (tabs can separate columns).
   - A run of exactly one character is kept as that character, so a single NBSP or NNBSP survives.
   - Any other run becomes a single U+0020.
6. **Trim** horizontal whitespace at the start and end of each line. Blank lines are kept.
7. **Latin only** (FR-NORM-3):
   - `-\n` between two Latin letters is joined (de-hyphenation).
   - A single `\n` between two Latin letters or Latin punctuation becomes a space (reflow).
   - Nothing changes when either side is in a non-Latin script.

**Properties under test:**
- N is idempotent: `N(N(x)) == N(x)`.
- The output is NFC.
- `original_text` is never changed.
- No letter, digit, mark or punctuation character is removed.

`compare_form(s) = whitespace-fold(casefold(NFKC(N(s))))`, with ZWSP removed. It is only ever computed at query time and is never stored (a test checks that no persistence code calls it).

---

## 5. Language semantics and storage

### 5.1 Definitions
- **Letters:** characters of Unicode general category L\* or M\*.
- **Script of a letter:**
  - Devanagari: U+0900–U+097F, U+A8E0–U+A8FF
  - Gujarati: U+0A80–U+0AFF
  - Latin: category L below U+0250
  - everything else is "other"
- **Script runs:** maximal sequences of letters in one script. Spaces, digits and punctuation join the current run.
- **Constants** (recorded in `components`): `MIN_LETTERS = 20` (FR-LANG-3), `MIN_CONFIDENCE = 0.5`, `MIXED_MIN_SHARE = 0.20`.

### 5.2 Per-block algorithm
1. Skip the block as in E5 if its `original_text` contains a C0 control.
2. If the block has fewer than `MIN_LETTERS` letters, the result is `und`, `languages = []`, `language_uncertain = true`.
3. Assign letters to languages:
   - **Gujarati** letters go to `gu`; it is the only candidate for the script. Confidence: `null`, because no model decided.
   - **Latin** letters go to `en`. A Latin run of `MIN_LETTERS` letters or more must also get top label `en` from the unrestricted py3langid model; otherwise its letters stay unassigned (out-of-set Latin). Confidence for `en` is that run's posterior when the model was used, otherwise `null`.
   - **Devanagari:** all Devanagari letters of the block are classified together by py3langid restricted to `{hi, mr, ne}`, but only if there are at least `MIN_LETTERS` of them. If the posterior is at least `MIN_CONFIDENCE`, the letters go to that language and the posterior is its confidence. Otherwise they stay unassigned.
   - **Other** scripts (Bengali, Tamil and so on) stay unassigned.
4. **`blocks.languages`:** `[{code, share}]`. `share` is the language's assigned letters divided by all assigned letters.
   - It is rounded to 4 decimal places with round-half-even, and the largest share absorbs the rounding difference, so the sum is exactly 1.0000.
   - Entries are sorted by share descending, then by code.
   - A single language gives `[{code, 1.0}]`. `[]` means no supported language was assigned.
5. **`blocks.language`:** the first entry's code, or `und` when `languages` is `[]`.
6. **`blocks.language_confidence`:** the confidence of the first entry's language, or `null`. It is never invented.
7. **`blocks.language_uncertain`:**
   - `NULL`: not evaluated (every M2 row).
   - `false`: `language` is a supported code.
   - `true`: `language = 'und'` for an evaluated block (too short, low confidence, unsupported script, digits or symbols only, or skipped under E5).
   - Enforced by CHECK: `language_uncertain IS NULL OR language_uncertain = (language = 'und')`.
8. **`blocks.script`:** the script with the most letters (ties broken in the order devanagari, gujarati, latin, other), or `none` when there are no letters.

### 5.3 `is_mixed` (derived)
- `is_mixed` is true when at least two entries in `languages` have `share ≥ MIXED_MIN_SHARE`. A share of exactly 0.20 counts.
- The API computes it from `languages` and returns `null` when `languages` is `null`.
- The stored `is_mixed` column stays, for schema compatibility. It is written from the same function for M3 runs, and a test asserts they agree for every persisted block. M2 rows keep `false` in the column, but the API reports `null` for them.

### 5.4 Page and document distributions (FR-LANG-5)
- For each language, sum `share × assigned letters` over the page's (or the run's) blocks that were evaluated and not skipped, then divide by the total assigned letters.
- The result uses the same rounding and ordering as §5.2. `primary_language` is the first entry, or `und` if the list is empty.
- Header and footer blocks are included.
- Tests check exact values on fixed fixtures.

### 5.5 Provenance (`processing_runs.components`)
- `normalizer`: `"saarthi-norm/1"`; `normalization_applied: true`
- `unicode_version`: `unicodedata.unidata_version`, which is 15.0.0 on Python 3.12
- `language_detector`:
  ```
  {"name": "py3langid", "version": "0.4.0", "numpy": "2.5.5",
   "candidates": ["en", "hi", "gu", "mr", "ne"], "devanagari_candidates": ["hi", "mr", "ne"],
   "norm_probs": true, "min_letters": 20, "min_confidence": 0.5, "mixed_min_share": 0.2}
  ```
- `script_profiler`: `"saarthi-script/1"`
- The existing parser and OCR components are unchanged.

`content_hash` is the SHA-256 of the UTF-8 encoding of, for each page and then each block in order, `f"{page_number}\x1f{sequence}\x1f{normalized_text}\x1e"`. Same input and same components must give the same hash (tested).

### 5.6 Migration
- Add `blocks.languages` (JSON NULL) and `blocks.language_uncertain` (BOOLEAN NULL), with these CHECKs:
  - `language_uncertain` agrees with `language` (§5.2)
  - `json_valid(languages)` when `languages` is not null
- Shares in the range 0–1 that sum to 1 are validated in the persistence layer and by a DB-level test, because SQLite CHECK constraints cannot iterate JSON.
- Existing rows: both new columns stay `NULL`, with no backfill.
- `downgrade` drops both columns. An up/down/up test runs on a database holding M2 rows, and `test_models_match_migrations` stays green.

---

## 6. Task breakdown (six PRs)

PR 3.1 and PR 3.2 can be **developed** independently. Both change `pyproject.toml`, `uv.lock` and `DEPENDENCIES.md`, so they **merge one after the other** (3.1 first; 3.2 rebased onto it). PR 3.3 depends on both. PRs 3.3 → 3.4 → 3.5 → 3.6 are strictly sequential. Every PR needs all five CI jobs green.

### PR 3.1: Normaliser (pure functions)
- Adds `app/normalization/text.py` (§4) and `app/normalization/layout.py` (FR-NORM-4). Adds Hypothesis (E3).
- **Acceptance:**
  - **Property tests:** idempotent; NFC output; ZWJ, ZWNJ, ZWSP, nukta, virama, matras, danda, double danda, Indic digits and punctuation never removed (asserted by code point, except for NFC canonical changes).
  - **Nukta:** U+0958–U+095F come out as their canonical decomposition, and the output is canonically equivalent to the input.
  - **Character table:** one test per row of §4 steps 3–5, covering tab, multiple spaces, U+00A0, U+202F, U+200B, bidi controls, combining marks, punctuation, digits, and Bengali and Tamil text (unchanged apart from NFC).
  - **Latin only:** de-hyphenation and reflow leave Hindi and Gujarati lines ending in `-` untouched.
  - **Headers and footers:** tagged at ≥ 60% of pages, same position, ≥ 3 pages; never tagged on 1–2-page documents; no block deleted.
  - `compare_form()` behaves as specified and is not reachable from persistence code.
  - **Licences:** licence and audit jobs green.

### PR 3.2: Script profiler and detector (pure functions)
- Adds `app/language/script.py` and `app/language/detect.py` implementing §5.1–5.4. Pins py3langid 0.4.0 and numpy 2.5.5.
- **Acceptance:**
  - **Resource gate**, recorded in the PR and in LIMITS.md:
    - wheel and installed sizes on macOS and Linux
    - RSS added by loading in a fresh process, on macOS and in Linux CI
    - load time
  - The PR does not merge if a wheel exceeds 150 MB or added RSS exceeds 300 MiB.
  - **Thresholds:** fewer than 20 letters gives `und` and uncertain. A Devanagari posterior below 0.5 gives unassigned. Test cases sit at exactly 19/20 letters, 0.5 confidence and 0.20 share.
  - **Nepali:** detected on Nepali fixtures; Hindi, Marathi and Nepali confusions are reported, never hidden.
  - **Abstention:**
    - Bengali, Tamil, digits-only, symbols-only and out-of-set Latin give `und` and uncertain.
    - The ambiguous Devanagari words from the benchmark give `und`.
  - **Mixed:** en+hi, en+gu, en+mr and en+ne fixtures with at least 20 letters per language give both languages and `is_mixed`.
  - **Arithmetic:** exact shares and distributions on fixtures; shares sum to 1.0000.
  - **Determinism:** the same input gives the same output in 3 fresh processes.
  - **Offline:** no network at import or detection (sockets blocked).

### PR 3.3: Pipeline wiring, migration and persistence
- Adds the migration (§5.6).
- The child runs normalisation, then detection, after parsing and OCR. Progress messages move the run `parsing`/`ocr_processing` → `normalizing` → `detecting_language`. Cancellation is checked between the stages. Persistence of all §5 fields and `content_hash` happens in one transaction.
- Implements E5.
- **Acceptance:**
  - **State transitions:** tests assert the run passes through `normalizing` and then `detecting_language` (both are already allowed by `states.py`).
  - **Cancellation:** a cancel between stages ends the run `cancelled`, with no pages stored.
  - **AC-3.1:** Hindi and Gujarati TXT and DOCX `original_text` is byte-equal to the source; `normalized_text = N(source)`; ZWJ and ZWNJ asserted by code point.
  - **Failure:** an exception in normalisation or detection fails the run with a deterministic code (proposed: `normalization_failed`, `language_detection_failed`), stores no pages, and is not retried.
  - **E5:** blocks with control characters, and native blocks on routed pages, are `und`/uncertain and excluded from distributions. The M2 U+0000 routing tests still pass (AC-3.3).
  - **Timeout:** a 50-page synthetic scanned PDF completes within the unchanged 120 s base timeout (plus the existing per-OCR-page extension) on macOS and in Linux CI. The model load and the stage durations are recorded in `stage_timings_ms`.
  - **Reproducibility:** processing the same file twice gives identical `normalized_text`, languages and `content_hash`.
  - **Redaction:** the existing log-redaction test also covers the new warnings and codes (counts only, never text).
  - **Migration:** up/down/up runs on a database with M2 rows; M2 rows keep `NULL`s.
  - **API-USAGE.md:** updated in this PR, because `normalized_text` changes here. The doc test that runs its examples stays green.
  - **Existing tests:** an M2 test is changed only where M3 legitimately changes behaviour (for example, `normalized_text == original_text`), and each change is listed in the PR.

### PR 3.4: API and versioning
- Page and run `primary_language` and `languages`; block `languages`, `language_uncertain` and derived `is_mixed`. A `language` filter on `GET /documents`, using the latest run's primary language.
- **Acceptance:**
  - **AC-3.2** at API level on en, hi, gu, mr, ne, en+hi and en+gu fixtures, including `und` with uncertain for text under 20 letters.
  - **AC-3.4:** reprocessing an M2 run creates run #2 with the M3 components. Run #1 still returns `identity@m2`, `language = null`, `language_uncertain = null` and `is_mixed = null`. "Latest" resolves to run #2.
  - The OpenAPI schema and the generated frontend types build.

### PR 3.5: M3 evaluation
- Fixtures and ground truth as in §7. `scripts/eval/run_lang_eval.py` writes `docs/evaluation/results/<date>-<sha>-language.json`; the README table is checked by a test against the JSON.
- **Acceptance:** every metric in §7 is reported per language and per category, never as a single aggregate. Results are labelled SYNTHETIC and preliminary, with counts. The spot-check record is complete.

### PR 3.6: Hardening, measurements and acceptance record
- `scripts/measure_rss.py` with the M3 stages, on macOS and Linux CI.
- SECURITY: pathological Unicode (long combining sequences, bidi floods, a 1 MiB single-line block) stays within the existing limits and timeouts.
- Fresh-clone functional gate; `docs/acceptance/M3-ACCEPTANCE.md`; portfolio docs updated with evidence only.
- **Acceptance:**
  - **Memory:** job child plus Tesseract stays within the 2 GiB `RLIMIT_AS`. The M3 addition is reported against the 300 MiB threshold.
  - **NFR-3:** a 50-page PDF still peaks below 1.5 GB.
  - **Gate:** AC-3.1 to AC-3.4 and every criterion above map to passing tests or CI runs.

---

## 7. Evaluation plan (PR 3.5)

**Dataset:** SYNTHETIC, written in the repo, seeded and reproducible, under `data/evaluation/language/`. Minimum counts:

| Category | Minimum |
|---|---|
| Long blocks (≥ 50 letters) | 30 per language × 5 = 150 |
| Medium (20–49 letters) | 20 per language = 100 |
| Short (< 20 letters) | 10 per language = 50 |
| Mixed (en+hi, en+gu, en+mr, en+ne, hi+gu), each language ≥ 20 letters; plus short code-mixed fragments | 10 per pair = 50, plus 20 |
| Ambiguous Devanagari (words shared by hi, mr and ne) | 20 |
| Digits only, dates and amounts in three digit systems | 15 |
| Unsupported scripts: Bengali, Tamil, Punjabi (Gurmukhi), Urdu; out-of-set Latin (French, Spanish) | 30 |
| Corrupted: U+0000-interleaved, mojibake, symbol noise | 20 |
| U+0000 routing: the existing Chromium-made hi/gu PDFs, end to end | 12 pages |
| The existing OCR dataset, end to end (page language from its truth text) | 16 documents |

The topics differ from the benchmark set. Benchmark §5.1 showed that clean, topic-matched sentences do not tell detectors apart, so the set includes register variation: forms, letters, notices and lists.

**Ground truth:**
- Labels are known by construction.
- The **owner, or a speaker the owner nominates,** spot-checks at least 20% of each language's items and every Nepali and Marathi item.
- Who checked what, and any corrections, are recorded in `data/evaluation/language/SPOTCHECK.md`.
- Items that fail the check are fixed or removed before results are reported.

**Metrics** (per language, per category and per length bucket: < 20, 20–49, 50–199, ≥ 200 letters):
- Precision and recall per language.
- A confusion matrix covering en, hi, gu, mr, ne, other and `und`.
- Accuracy among non-abstained blocks.
- Detection coverage.
- Abstention (uncertain) rate.
- Mixed detection: both languages found, `is_mixed` correct, and share error.
- `und` correctness on the unsupported, digits and corrupted categories.
- Normalisation invariant violations, which must be 0.

**Reporting:** no aggregate-only accuracy, and the count is shown next to every number. Results are labelled preliminary below 100 items per group. They are synthetic and say nothing about real documents.

---

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Linux RSS or wheel size differs from macOS | Resource gate in PR 3.2; fallback pycld2 (+6 MiB, but confidence `null`) |
| Short Devanagari fragments in code-mixed text stay unassigned (benchmark: 3 of 8 mixed failures) | Documented limitation; owner decision D-4 |
| Hindi, Marathi and Nepali confusion | Restricted 3-way model, 0.5 threshold, ≥ 20 letters, confusion matrix reported |
| Romanised Indic labelled `en` | Out of scope; disclosed |
| Garbled native text | E5 skip |
| NFC changes nukta code points | Canonical-equivalence semantics; the original is kept |
| Unicode version changes the output | `unicode_version` recorded; normaliser version includes it; CI and dev both use Python 3.12 |
| 0.24 s and 134 MiB per job child | Measured; within the thresholds and the timeout; reported in LIMITS |
| Synthetic set too easy, or authored by the same agent as the code | Register variation; owner spot-check; reported as preliminary |
| Scope creep into M4 | Out-of-scope list; any change needs approval |

---

## 9. Resource estimates

| Item | Value | Source |
|---|---|---|
| New runtime packages | py3langid 4.39 MiB wheel; numpy 5.26 MiB (macOS arm64) or 14.99 MiB (Linux) wheel | PyPI, measured 2026-12-08 |
| Installed | about 28.4 MiB; Hypothesis (dev only) not yet measured | Benchmark §2 |
| Child RSS added | +134.3 MiB (macOS); Linux to be measured in PR 3.2 | Benchmark §3 |
| Child peak estimate | M2 peak of at most 442 MiB + 134 MiB ≈ 576 MiB, below the 2 GiB `RLIMIT_AS` | LIMITS.md + benchmark |
| Load time | 0.235 s per job child (macOS M5) | Benchmark §3 |
| Detection latency | about 0.05 ms per classify call; normalisation still to be measured | Benchmark §3 |
| Disk in the repo | fixtures under 1 MB | Estimate |
| Cost | ₹0; no model download beyond the packages' bundled data | — |

---

## 10. Dependency and licence review

| Package | Licence | Use | Status |
|---|---|---|---|
| py3langid 0.4.0 | BSD-3-Clause | Runtime, job child only | Proposed (E1) |
| numpy 2.5.5 | BSD-3-Clause (bundled libraries checked by the licence job) | py3langid dependency | Proposed (E1) |
| hypothesis | MPL-2.0 | Dev only | Proposed (E3) |
| pycld2 0.42 | Apache-2.0 | Fallback only | Not added unless E1's gate fails |

---

## 11. Owner decisions required

- **D-1:** approve E1 to E7 as written.
- **D-2:** approve the constants `MIN_LETTERS = 20` (from SPEC), `MIN_CONFIDENCE = 0.5` (from SPEC) and `MIXED_MIN_SHARE = 0.20` (new).
- **D-3:** approve the canonical-equivalence wording for FR-NORM-2 (nukta) and amend the SPEC text in PR 3.1.
- **D-4:** for short Devanagari fragments in mixed text, choose one:
  - (a) leave them unassigned (recommended; honest; mixed recall is lower), or
  - (b) store a script-level entry `und-Deva` in `languages`.

  Option (b) changes the §5.2 definition of "supported language".
- **D-5:** approve keeping the stored `is_mixed` column, written consistently, with the API deriving it. The alternative is a migration making it nullable.
- **D-6:** name who will spot-check the Hindi, Marathi, Nepali and Gujarati ground truth.
- **D-7:** amend ARCHITECTURE §3, which names lingua and claims it supports `ne`, to py3langid in PR 3.2.

## 12. Effort estimate

Six PRs. M2 took 12 PRs (#5–#16), merged between 2026-12-06 and 2026-12-08. M3 is estimated at **2–3 days of directed AI-assisted sessions**, plus the owner's time for D-1 to D-7 and the ground-truth spot-check. The largest uncertainties are PR 3.2 (the Linux resource gate) and PR 3.5 (dataset quality and spot-checking).

## 13. After M3: M4 outline (not started)

M4 depends on M3's `normalized_text` (evidence offsets point into it) and on the language fields. It covers:
- Schema definition and validation.
- Rule-based extraction with grounding, statuses and review.
- Deterministic entities with checksums and masking.
- An optional Ollama provider, off by default, using no new model download.
- The upload, library and detail UI with `lang` attributes and self-hosted Noto fonts.
- Field and entity evaluation, and the M4 acceptance gate (AC-4.1 to AC-4.7).

The second half (RAG, hybrid retrieval, grounded Q&A, citation verification, advanced evaluation, release) needs its own approved scope and plan.
