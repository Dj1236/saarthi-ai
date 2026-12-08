# Milestone 3 Plan: Multilingual Document Understanding

Status: **PROPOSED (revision 3, 2026-12-08), awaiting project-owner approval.**
- Nothing in this plan is implemented. No project dependency has been added and no model has been downloaded.
- Revision 3 records the owner's decisions on E1–E7 and the language semantics (§11.1). It adds:
  - Linux aarch64 resource measurements
  - the detector's confidence semantics
  - explicit handling of unsupported languages and corrupted text
  - a ground-truth review sheet
  - the matching SPEC and ARCHITECTURE corrections
- The items in §11.2 still need approval.
- Evidence: [evaluation/m3-detector-benchmark/README.md](evaluation/m3-detector-benchmark/README.md). That benchmark is a SYNTHETIC candidate-selection experiment of 120 rows written by the AI assistant and not yet independently reviewed. **It is not production validation.**

**Scope:**
- Unicode normalisation (SPEC FR-NORM-1 to FR-NORM-5).
- Script and language detection (FR-LANG-1 to FR-LANG-7) for `en`, `hi`, `gu`, `mr` and `ne`.
- Storing and exposing the results, plus an M3 evaluation.
- Acceptance: AC-3.1 to AC-3.4 in [SPEC.md](SPEC.md) §9, plus the criteria below.

Entities, extraction and the product UI stay in M4. Nothing from the second half (RAG, embeddings, search, Q&A, agents) is in scope.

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
| Schema | Blocks: `script` (String 16), `language`, `language_confidence` (CHECK 0–1), `is_mixed` (NOT NULL, default false). Pages and runs: `primary_language`, `languages`. Runs: `content_hash`. Block types `header` and `footer` exist | Per-block language shares; a nullable uncertainty flag; consistency CHECKs; `content_hash` is never written |
| Normalisation | `normalized_text = original_text`; `normalizer = "identity@m2"`; `normalization_applied: false` (D4) | All of FR-NORM |
| Language | Columns exist and are always `null` | All of FR-LANG |
| Run states | `normalizing` and `detecting_language` exist in `states.py`. From `queued`, only `validating` and `cancelled` are allowed (PR #21) | Enter both stages for real |
| Control characters | `parsers/quality.py::_is_control` (C0 except `\t\n\r`, DEL, C1) routes any page containing one to OCR (AC-3.3, delivered in M2) | Reuse the same definition for the E5 skip; a regression test that M3 leaves routing unchanged |
| AC-3.4 | `test_reprocess_creates_new_run_and_keeps_old` | Run #1 keeps its M2 values once run #2 uses M3 |
| API | Blocks already return `language`, `script` and `normalized_text` | Language distributions; a `language` filter on `GET /documents` (SPEC §6) |
| Child limits | Spawned child, 2 GiB `RLIMIT_AS` on Linux, set before the pipeline imports anything; 120 s base timeout | Detector must import and run under them (measured on Linux aarch64, §9) |

---

## 2. Decisions E1–E7 (approved by the owner, with conditions)

| # | Decision | Conditions and evidence |
|---|---|---|
| **E1** | **Detector: py3langid 0.4.0** (BSD-3-Clause) with **numpy 2.5.5** (BSD-3-Clause), pinned. Lingua is **rejected**: no `ne`, and its wheel is 162–165 MiB. Fallback: pycld2 0.42 (Apache-2.0), with `language_confidence = null`. | **Measured:**<br>• Wheels: 4.39 MiB + numpy 14.58 MiB (Linux aarch64), 14.99 MiB (x86_64) or 5.26 MiB (macOS).<br>• Added peak RSS: +116.2 MiB on Linux aarch64 under the 2 GiB `RLIMIT_AS`; +134.3 MiB on macOS.<br>• Load time: 0.25 s.<br>• All five languages, Nepali included.<br>**Conditions:**<br>• Linux x86_64 must pass before PR 3.2 merges (§9.2). If a limit is exceeded, stop and report; the limits are not changed.<br>• Exact versions, hashes and licences go into DEPENDENCIES.md.<br>• The score is documented as uncalibrated (§5.7). |
| **E2** | Normalisation and detection run **inside the job child**. The parent re-validates their output and persists it in the existing single transaction. | Untrusted text stays inside the killable child with its timeout and memory limit, and the parent never imports py3langid or numpy. **Measured on Linux aarch64:**<br>• load 0.25 s per child<br>• 0.041 ms per block<br>• 2,000 blocks (a 50-page synthetic document) in 0.041 s<br>• two concurrent children: 190.7 MiB PSS in total |
| **E3** | **Hypothesis** as a test-only dependency. | Subject to the normal licence (MPL-2.0 is not forbidden by the policy) and audit checks. Its size is measured in PR 3.1. |
| **E4** | One migration: `blocks.languages` (JSON, nullable) and `blocks.language_uncertain` (BOOLEAN, **nullable**), with CHECK constraints for valid and consistent shares (§5.8). **No backfill** of M2 rows. Migration rollback is tested. `content_hash` is written for M3 runs. | SQLite 3.53.1 (macOS) and 3.46.1 (Linux, Python 3.12) accept `json_extract` in CHECK constraints. A prototype rejected a contradictory `is_mixed`, `language` and NULL pairing, and accepted an M2-style row. |
| **E5** | Language detection is **skipped** for blocks whose `original_text` contains a control character, using M2's `_is_control` definition exactly: C0 except `\t\n\r`, DEL and C1. The result is `und` with `language_uncertain = true`, and the run gets the count-only warning `language_skipped_control_chars`. `original_text`, `normalized_text` and provenance are kept. **M2's U+0000 page routing is unchanged.** Native blocks on pages routed to OCR because of control characters are covered by the same rule, because they contain those characters. | Benchmark §5.3–5.4: U+0000-interleaved Hindi and Gujarati were still labelled `hi` and `gu` without the skip. With it, all 5 corrupted rows and 3 control rows are `und`. |
| **E6** | Provenance is recorded per run in `components` (§5.6):<br>• detector name and version, and numpy version<br>• candidate configuration and detector mode<br>• normaliser version, script-table version and Unicode data version<br>• the four constants<br>M2 runs keep `identity@m2`. | FR-VER-3, plus reproducibility. |
| **E7** | The evaluation is SYNTHETIC, reproducible and written in the repo, with independently checkable ground truth and per-language metrics (§7). There are no downloaded corpora, and no production accuracy is claimed. | ₹0 and no licence risk. Benchmark §5.1 showed that clean long sentences do not tell detectors apart. |

---

## 3. In scope and out of scope

**In scope:**
- FR-NORM-1 to FR-NORM-5, including `compare_form()`. FR-NORM-5 requires it, even though M4 will be its first user.
- FR-NORM-4 header/footer tagging: blocks are tagged, never deleted.
- FR-LANG-1 to FR-LANG-7 for en, hi, gu, mr and ne.
- Real `normalizing` and `detecting_language` stages.
- Storage, API exposure, and the `language` filter on `GET /documents`.
- The M3 evaluation and its ground-truth review.
- Documentation:
  - ARCHITECTURE §6 as built, LIMITS, SECURITY, API-USAGE and DEPENDENCIES
  - the M3 acceptance record

**Out of scope:**
- Entities, extraction, the Ollama provider and the product UI (M4).
- Automatic native-vs-OCR replacement.
- Transliteration, translation and spelling correction.
- Converting Indic digits in stored text.
- Romanised Hindi or Gujarati: Latin-script letters that the model labels `en` are treated as English.
- Languages beyond the five. Devanagari languages the model does not know (Bhojpuri, Maithili) are a disclosed limit (§8).
- Handwriting.
- RAG, embeddings, search and Q&A.
- Frontend changes.

---

## 4. Normalisation semantics (deterministic)

`normalized_text = N(original_text)`. `original_text` is never modified. N applies these steps in order:

*Implementation note (PR 3.1):* the step-3 removals run before step 2 (NFC). Deleting a control character between a base letter and a combining mark can create a newly composable pair, so normalising last is what guarantees NFC output. The result is otherwise identical.

1. **Line endings:** `\r\n` and lone `\r` become `\n`.
2. **NFC**, using Python's `unicodedata` at the Unicode version recorded on the run.
   - NFC is canonical-equivalence normalisation, and it **may change code points**:
     - U+0958–U+095F (क़ ख़ ग़ ज़ ड़ ढ़ फ़ य़) are composition exclusions, so NFC turns each one into its base letter followed by nukta U+093C.
     - Runs of combining marks are put into canonical order.
   - The result stays canonically equivalent to the original, apart from the removals and whitespace rules below (SPEC FR-NORM-2, as amended). Tests check canonical equivalence for these characters, **not** identical code points. The original code points remain in `original_text`.
3. **Remove** these characters. Each class removed gets a count-only run warning.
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
   - U+FFFD and private-use characters. They are left in place, because removing them would hide the corruption.
5. **Horizontal whitespace** means `\t`, U+0020, U+00A0, U+202F, U+2000–U+200A, U+205F and U+3000.
   - A run containing `\t` becomes a single `\t`, because tabs can separate columns.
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

`compare_form(s) = whitespace-fold(casefold(NFKC(N(s))))`, with ZWSP removed. It is only ever computed at query time and is never stored. A test checks that no persistence code calls it.

---

## 5. Language semantics and storage

### 5.1 Definitions
- **Letters:** characters of Unicode general category L\* or M\*. A combining mark in U+0300–U+036F takes the script of the letter before it.
- **Script of a letter**, as an ISO 15924 code (`saarthi-script/1` table):

  | Script | Code | Ranges |
  |---|---|---|
  | Latin | `Latn` | category L below U+0250, and U+1E00–U+1EFF |
  | Devanagari | `Deva` | U+0900–U+097F, U+A8E0–U+A8FF |
  | Gujarati | `Gujr` | U+0A80–U+0AFF |
  | Other Indic | `Beng`, `Guru`, `Orya`, `Taml`, `Telu`, `Knda`, `Mlym` | their Unicode blocks |
  | Other | `Arab`, `Cyrl`, `Grek`, `Hani` | their Unicode blocks |
  | Letters in any other block | `Zzzz` | — |
  | No letters at all | `Zyyy` | — |

- **Script runs:** maximal sequences of letters in one script. Spaces, digits and punctuation join the current run.
- **Constants** (recorded in `components`):
  - `MIN_LETTERS = 20` (FR-LANG-3)
  - `MIN_CONFIDENCE = 0.5` (FR-LANG-3)
  - `MIXED_MIN_SHARE = 0.20` (FR-LANG-4; exactly 0.20 counts)
  - `MIN_COVERAGE = 0.5`: **new in revision 3**, pending approval P-2.

### 5.2 Per-block algorithm (prototyped as rule C, benchmark §5.4)
1. **Skip (E5):** if `original_text` contains a control character (`_is_control`), the result is `und`, `languages = []`, `language_uncertain = true`, `language_confidence = null`. The run counts the block in `language_skipped_control_chars`.
2. **Too short:** count the letters of `normalized_text`. Fewer than `MIN_LETTERS` gives `und`, `languages = []`, uncertain. This includes empty, digit-only and symbol-only blocks.
3. **Assign letters to languages:**
   - **Gujarati** letters go to `gu`; it is the only supported language written in the script. Confidence: `null`, because no model decided.
   - **Latin** runs of fewer than `MIN_LETTERS` letters go to `en`, with confidence `null`. A Latin run of `MIN_LETTERS` or more must get the top label `en` from the unrestricted model, otherwise it stays unassigned (French, Spanish, mojibake and so on). Its confidence is the model's `en` score.
   - **Devanagari:** all Devanagari letters of the block are pooled. If there are at least `MIN_LETTERS`:
     - **Gate:** the unrestricted model's top label must be `hi`, `mr` or `ne`. Otherwise the letters stay unassigned (for example Sanskrit `sa` or Konkani `gom`).
     - **Score:** the scores of `hi`, `mr` and `ne`, renormalised over those three. If the best is at least `MIN_CONFIDENCE`, the letters go to that language and the score is its confidence. Otherwise they stay unassigned.

     With fewer than `MIN_LETTERS`, the letters stay unassigned and are never forced into `hi`, `mr` or `ne` (owner decision). The script is still reported.
   - **All other scripts** stay unassigned (FR-LANG-7).
4. **`blocks.languages`:** `[{code, share}]`, with `share = assigned letters of that language / all letters of the block`.
   - Shares are rounded to 4 decimal places (round-half-even).
   - If the rounded sum exceeds 1, the largest share absorbs the difference. When every letter is assigned, the sum is exactly 1.0000. Otherwise it is below 1, and the remainder is unassigned.
   - Entries are sorted by share descending, then by code. There are at most 5 entries.
   - `[]` means no supported language was assigned.
   - All thresholds below compare the **stored, rounded** shares, so the database can re-check them.
5. **Coverage** is the sum of the stored shares.
   - **`blocks.language`:** the first entry's code when coverage ≥ `MIN_COVERAGE`, otherwise `und`.
   - So a block that is mostly Bengali with a little English is `und`, with `languages = [{en, 0.35}]` kept.
6. **`blocks.language_confidence`:** the confidence of the language in `blocks.language`, or `null`. It is never invented, and never described as a probability (§5.7).
7. **`blocks.language_uncertain`:**
   - `NULL`: not evaluated (every M2 row).
   - `false`: `language` is a supported code.
   - `true`: `language = 'und'` for an evaluated block. The reasons are too short, low score, low coverage, unsupported language or script, or skipped under E5.
8. **`blocks.script`:** the code with the most letters. Ties are broken in the order `Deva`, `Gujr`, `Latn`, then alphabetically. It is `Zyyy` when there are no letters. Unsupported scripts are reported by name, which preserves script information without claiming language support.

**Implementation detail fixed by the benchmark:**
- Use **one** model instance. The 3-way score is computed by renormalising the unrestricted `rank()` output over {hi, mr, ne}.
- This is mathematically the same as `set_languages(["hi", "mr", "ne"])`. On 120 rows it gave identical labels, with a score difference of at most 9.8 × 10⁻⁵ (float32 rounding).
- A second instance would double the memory.
- PR 3.2 fixes the method and tests the 0.5 boundary with it.

### 5.3 `is_mixed` (derived)
- `is_mixed` is true when at least two entries in `languages` have `share ≥ MIXED_MIN_SHARE`. Because the entries are sorted, that is the same as the second entry's share being ≥ 0.20.
- The API computes `is_mixed` from `languages`, and returns `null` when `languages` is `null` (M2 rows).
- The stored column stays, for compatibility. For M3 rows it is written by the same function, and a CHECK constraint (§5.8) makes a contradicting value impossible to store. M2 rows keep `false` in the column, but the API reports `null` for them.

### 5.4 Page and document distributions (FR-LANG-5)
- For each language, sum the assigned letters over the page's (or the run's) evaluated, non-skipped blocks. Divide by the total letters of those blocks.
- Apply the §5.2 rounding, ordering, coverage and `primary_language` rules.
- Header and footer blocks are included.
- Tests check exact values on fixed fixtures.

### 5.5 Unsupported, corrupted and empty input (summary)

| Input | Result | Evidence (benchmark §5.4) |
|---|---|---|
| Bengali, Tamil, Punjabi, Urdu, Telugu, Russian, Chinese | `und`; `script` is `Beng`, `Taml`, `Guru` and so on | 13 / 13 |
| French, Spanish, German | `und` (Latin gate) | 3 / 3 |
| Sanskrit, Konkani | `und` (Devanagari gate). Without the gate they would be labelled `ne` 0.73 and `mr` 0.84, both above 0.5 | 2 / 2 |
| Bhojpuri (no model label) | **`hi`**: a known limit, disclosed | 0 / 1 |
| English-majority + Bengali | `en`, share 0.77, remainder unassigned | 1 / 1 |
| Tamil-majority + English | `und`, coverage 0.35 | 1 / 1 |
| Digits, symbols, dates, amounts | `und` (no letters) | 9 / 9 |
| Empty, whitespace, NBSP + ZWSP | `und`, `Zyyy` | 4 / 4 |
| Corrupted and control rows: U+0000-interleaved, NUL runs, C1, DEL, form feed, Latin-1 mojibake, UTF-16 read as Latin-1, symbol noise | `und`; skipped (E5) whenever a control character is present | 9 / 9 |
| UTF-8 read as cp1252 (mojibake, no control characters) | `und` (Latin gate: model labels `yo` 0.28 and `gcf` 0.25) | 2 / 2 |
| One U+FFFD in otherwise valid Hindi | `hi` | 1 / 1 |

### 5.6 Provenance (`processing_runs.components`)
- `normalizer`: `"saarthi-norm/1"`; `normalization_applied: true`
- `unicode_version`: `unicodedata.unidata_version` (15.0.0 on Python 3.12)
- `script_profiler`: `"saarthi-script/1"`
- `language_detector`:
  ```
  {"name": "py3langid", "version": "0.4.0", "numpy": "2.5.5", "mode": "norm_probs",
   "supported": ["en", "hi", "gu", "mr", "ne"],
   "latin_gate": "en", "devanagari_gate": ["hi", "mr", "ne"], "devanagari_score": "renormalised over gate",
   "gujarati": "by_script", "min_letters": 20, "min_confidence": 0.5,
   "mixed_min_share": 0.2, "min_coverage": 0.5}
  ```
- The existing parser and OCR components are unchanged.

`content_hash` is the SHA-256 of the UTF-8 encoding of the following, for each page and then each block in order: `f"{page_number}\x1f{sequence}\x1f{normalized_text}\x1e"`. Same input and same components must give the same hash (tested).

### 5.7 Confidence semantics (benchmark §6)
- **What py3langid's number is:** with `norm_probs=True`, a naive-Bayes log score divided by √(input bytes), then a softmax over the active candidates.
- **It is not calibrated:** the package ships no calibration data, and none was measured. It is stored as "detector score among the recorded candidate set, uncalibrated". Documentation must not call it a probability or an accuracy.
- **No-feature input** scores uniformly: 1/3 among {hi, mr, ne}. That is below 0.5, so it is `und`.
- **Restricting the candidates inflates the score.** One Marathi sentence scores 0.49 unrestricted and 0.81 among three. The 0.5 threshold is therefore defined only together with the {hi, mr, ne} set, which is recorded in provenance.
- **Thresholds:** at ≥ 20 letters, on 120 non-independent prefixes, 0.5 kept 112 correct and 1 wrong, and rejected 7, of which 2 were wrong. The evidence for the threshold is thin. PR 3.5 re-measures it on the M3 evaluation set.
- **Alternative (P-3):** if the owner does not accept an uncalibrated score in `language_confidence`, store `null` there and use the score only internally for the 0.5 rule. Detection behaviour is unchanged either way.

### 5.8 Migration and database checks
- Add `blocks.languages` (JSON NULL) and `blocks.language_uncertain` (BOOLEAN NULL). The table is rebuilt in Alembic batch mode, because SQLite cannot add CHECKs in place.
- CHECK constraints (the exact expressions are written and reviewed in PR 3.3):
  1. `(languages IS NULL) = (language_uncertain IS NULL)`: both are set for M3 rows and both are NULL for M2 rows.
  2. `language_uncertain IS NULL OR language_uncertain = (language = 'und')`.
  3. `languages` is NULL, or valid JSON: an array of at most 5 entries.
  4. `is_mixed` equals `json_extract(languages, '$[1].share') >= 0.2` (with a missing entry counting as 0) whenever `languages` is not NULL.
  5. Each share `$[0]`…`$[4]` is in [0, 1], and the entries are in descending share order.
  6. The sum of the shares is ≤ 1.
  7. `language` equals `$[0].code` when the sum is ≥ 0.5, otherwise `'und'`.
- The persistence layer also validates the codes, ordering and rounding before writing. A DB-level test inserts one contradicting row per CHECK and expects each to be rejected.
- **Existing rows:** both new columns stay `NULL`, with no backfill.
- **Rollback:** `downgrade` drops both columns and the CHECKs. An up/down/up test runs on a database holding M2 rows. `test_models_match_migrations` stays green.

---

## 6. Task breakdown (six PRs)

**Order:**
- PR 3.1 and PR 3.2 may be **developed** in parallel. Both change `pyproject.toml`, `uv.lock` and `DEPENDENCIES.md`, so their **dependency and lock-file changes merge one after the other**: 3.1 first, then 3.2 rebased onto it.
- PR 3.3 depends on both.
- PRs 3.3 → 3.4 → 3.5 → 3.6 merge strictly in sequence.

**Every PR:**
- **Required CI:** all five jobs green, namely `backend` (ruff, format, mypy strict, pytest with ≥ 85% coverage, pip-audit), `frontend`, `e2e`, `licences` and `fresh-setup`.
- **No test is skipped, xfailed or loosened.**
- **Description:** Purpose, Scope, Summary, Tests run, Risks and Acceptance criteria, citing FR, NFR and AC IDs.
- **No M4 code.**

### PR 3.1: Normaliser (pure functions)
- **Scope:**
  - `app/normalization/text.py` (§4) and `app/normalization/layout.py` (FR-NORM-4); `compare_form()`.
  - Adds Hypothesis as a test-only dependency (E3).
  - No pipeline wiring.
- **Tests and acceptance:**
  - **Property tests:**
    - idempotent; output is NFC
    - ZWJ, ZWNJ, ZWSP, nukta, virama, matras, danda, double danda, Indic digits and punctuation are never removed, asserted by code point except where NFC changes them canonically
    - `original_text` is unchanged
  - **Nukta:** each of U+0958–U+095F comes out as its canonical decomposition, and the output is canonically equivalent to the input (FR-NORM-2 as amended).
  - **Character table:** one test per row of §4 steps 3–5, covering:
    - tab, multiple spaces, U+00A0, U+202F, U+200B
    - bidi controls, combining marks, punctuation, digits
    - U+FFFD and private-use characters (kept)
    - Bengali and Tamil text (unchanged apart from NFC)
  - **Latin only:** de-hyphenation and reflow leave Hindi and Gujarati lines ending in `-` untouched.
  - **Headers and footers:** tagged at ≥ 60% of pages, same position, ≥ 3 pages; never tagged on 1–2-page documents; no block deleted.
  - `compare_form()` behaves as specified and is not reachable from persistence code.
  - **Pathological input:** a 1 MiB single-line block and a 10,000-mark combining sequence are normalised within 1 s each.
- **Resource checks:** Hypothesis installed size recorded. It is test-only and absent from the runtime image.
- **Documentation:** DEPENDENCIES.md (Hypothesis version, licence and hash).

### PR 3.2: Script profiler and detector (pure functions)
- **Scope:**
  - `app/language/script.py` (§5.1) and `app/language/detect.py` (§5.2–5.5, 5.7).
  - Pins py3langid 0.4.0 and numpy 2.5.5 with hashes.
  - No pipeline wiring.
- **Resource gate (blocking):**
  - Run `docs/evaluation/m3-detector-benchmark/linux_bench.sh` on Linux x86_64. Then repeat the measurement inside the project's locked environment, through the real `app.language` import path.
  - Record in the PR and in LIMITS.md:
    - wheel and installed sizes
    - baseline, loaded and peak RSS
    - `VmPeak` under the 2 GiB `RLIMIT_AS`
    - load time and detection latency
    - two concurrent children
    - 50-page detection time
    - CPU and thread count
  - The same figures on macOS.
  - **Do not merge** if a wheel exceeds 150 MB, if added peak RSS exceeds 300 MiB, or if the import fails under `RLIMIT_AS`. Stop and report instead. The limits are not changed.
  - Measure the effect of `OPENBLAS_NUM_THREADS=1` in the child. Adopt it only if it does not slow detection.
- **Tests and acceptance:**
  - **Thresholds:** exactly 19 and 20 letters; a score just below, at and above 0.5; shares of exactly 0.20 (mixed) and 0.1999; coverage exactly 0.5.
  - **Confidence semantics** (§5.7):
    - no-feature input gives 1/3 and abstains
    - the scores over the candidate set sum to 1
    - the stored confidence equals the detector's score, or `null` when no model decided
    - the candidate set appears in provenance
  - **Nepali:** detected on Nepali fixtures. Hindi, Marathi and Nepali confusions are reported, never hidden.
  - **Unsupported (FR-LANG-7):**
    - every row of the §5.5 table, including Bengali, Tamil, Gurmukhi, Urdu, Cyrillic, Han, out-of-set Latin, Sanskrit and Konkani, gives `und`, with the right `script`
    - Bhojpuri → `hi` is asserted as the documented known limit, so that a change in that behaviour is noticed
  - **Empty, digits, symbols and short input:** `und`, uncertain.
  - **Corrupted:** U+0000, C1, DEL and form feed are skipped; mojibake is `und`; one U+FFFD keeps the language.
  - **Mixed:** en+hi, en+gu, en+mr and en+ne fixtures with at least 20 letters per language give both languages and `is_mixed`. Short Devanagari fragments stay unassigned.
  - **Arithmetic:** exact shares, coverage and distributions on fixtures; the sum is ≤ 1, and exactly 1 when every letter is assigned.
  - **Determinism:** the same input gives the same output in 3 fresh processes.
  - **Offline:** no network at import or detection (sockets blocked in the test).
  - **Licences:** the licence and audit jobs pass with numpy in the lockfile.
- **Documentation:**
  - DEPENDENCIES.md: versions, licences and hashes.
  - LIMITS.md: resource figures, and the Bhojpuri/Maithili limit.

### PR 3.3: Pipeline wiring, migration and persistence
- **Scope:**
  - The migration and CHECKs (§5.8).
  - In the child: normalise, then detect, after parsing and OCR. Progress messages move the run `parsing`/`ocr_processing` → `normalizing` → `detecting_language`. Cancellation is checked between the stages.
  - Persistence of all §5 fields and `content_hash` in one transaction.
  - E5.
  - API-USAGE.md.
- **Tests and acceptance:**
  - **State transitions:** the run passes through `normalizing` and then `detecting_language` (both are already allowed by `states.py`).
  - **Cancellation:** a cancel between the stages ends the run `cancelled`, with no pages stored.
  - **AC-3.1:**
    - Hindi and Gujarati TXT and DOCX `original_text` is byte-equal to the source
    - `normalized_text = N(source)`
    - ZWJ and ZWNJ asserted by code point; U+0958–U+095F by canonical equivalence
  - **Failure:** an exception in normalisation or detection fails the run with a deterministic code (proposed: `normalization_failed`, `language_detection_failed`). No pages are stored and the run is not retried.
  - **E5:**
    - blocks with control characters, including native blocks on routed pages, are `und` and uncertain, and are excluded from distributions
    - the warning carries a count only
    - the M2 U+0000 routing tests still pass (AC-3.3)
  - **Database checks:** one rejected insert per CHECK; M2-style rows are accepted.
  - **Migration:** up/down/up runs on a database with M2 rows. M2 rows keep `NULL`s. `test_models_match_migrations` stays green.
  - **Timeout:** a 50-page synthetic scanned PDF completes within the unchanged 120 s base timeout (plus the existing per-OCR-page extension) on macOS and in Linux CI. Model load and stage durations are recorded in `stage_timings_ms`.
  - **Reproducibility:** processing the same file twice gives identical `normalized_text`, languages and `content_hash`.
  - **Redaction:** the existing log-redaction test also covers the new warnings and error codes (counts only, never text).
  - **Existing tests:** an M2 test is changed only where M3 legitimately changes behaviour (for example, `normalized_text == original_text`). Each change is listed in the PR.
- **Resource checks:** child peak RSS on the existing RSS fixtures, on macOS and Linux CI, compared with the M2 figure of 442 MiB.
- **Documentation:** API-USAGE.md (the doc test that runs its examples stays green); ARCHITECTURE §6 as built.

### PR 3.4: API and versioning
- **Scope:**
  - Page and run `primary_language` and `languages`.
  - Block `languages`, `language_uncertain`, derived `is_mixed`, and `script`.
  - A `language` filter on `GET /documents`, using the latest run's primary language.
  - OpenAPI descriptions state that `language_confidence` is uncalibrated.
- **Tests and acceptance:**
  - **AC-3.2 at API level**, on en, hi, gu, mr, ne, en+hi and en+gu fixtures:
    - `und` and uncertain for text under 20 letters
    - Bengali and Tamil are `und`
    - `language_confidence` is `null` for Gujarati assigned by script
  - **AC-3.4:**
    - reprocessing an M2 run creates run #2 with the M3 components
    - run #1 still returns `identity@m2`, `language = null`, `language_uncertain = null` and `is_mixed = null`
    - "latest" resolves to run #2
  - The OpenAPI schema and the generated frontend types build, and the `e2e` job passes.
- **Documentation:** API-USAGE.md examples for the new fields and the filter.

### PR 3.5: M3 evaluation
- **Scope:**
  - The dataset generator, ground truth and review sheet (§7).
  - `scripts/eval/run_lang_eval.py`, which writes `docs/evaluation/results/<date>-<sha>-language.json`.
  - A README table, checked by a test against the JSON.
- **Tests and acceptance:**
  - Every metric in §7 is reported per language and per category, never only as an aggregate.
  - Results are labelled SYNTHETIC and preliminary, with counts.
  - The dataset version and SHA-256 are recorded, and regeneration is byte-identical.
  - The review status of each row is shown. Results from unreviewed rows are reported separately from reviewed ones.
- **Documentation:** dataset generation, ground-truth source, review status, reproduction command and limitations.

### PR 3.6: Hardening, measurements and acceptance record
- **Scope:**
  - `scripts/measure_rss.py` with the M3 stages, on macOS and Linux CI.
  - SECURITY: pathological Unicode (long combining sequences, bidi floods, a 1 MiB single-line block) stays within the existing limits and timeouts.
  - The fresh-clone functional gate.
  - `docs/acceptance/M3-ACCEPTANCE.md`.
  - Portfolio docs updated with evidence only.
- **Tests and acceptance:**
  - **Memory:** job child plus Tesseract stays within the 2 GiB `RLIMIT_AS`. The M3 addition is reported against the 300 MiB threshold, for one and for two concurrent workers.
  - **NFR-3:** a 50-page PDF still peaks below 1.5 GB.
  - **Gate:** AC-3.1 to AC-3.4 and every criterion above map to passing tests or CI runs.
- **Documentation:** LIMITS, SECURITY, the acceptance record and the portfolio, with no claim beyond the evidence.

---

## 7. Evaluation plan (PR 3.5)

**Dataset generation:**
- SYNTHETIC, written in the repo by a seeded generator under `data/evaluation/language/`.
- The topics and registers differ from the benchmark set: forms, letters, notices, lists and tables.
- Its version and SHA-256 are recorded with every result.
- The 120-row detector benchmark is **not** reused as the evaluation set.

| Category | Minimum |
|---|---|
| Long blocks (≥ 50 letters) | 30 per language × 5 = 150 |
| Medium (20–49 letters) | 20 per language = 100 |
| Short (< 20 letters) | 10 per language = 50 |
| Mixed (en+hi, en+gu, en+mr, en+ne, hi+gu), each language ≥ 20 letters; plus short code-mixed fragments | 10 per pair = 50, plus 20 |
| Ambiguous Devanagari (words shared by hi, mr and ne) | 20 |
| Digits only, dates and amounts in three digit systems; symbols | 15 |
| Empty and whitespace-only | 5 |
| Unsupported scripts: Bengali, Tamil, Punjabi (Gurmukhi), Urdu, Telugu; out-of-set Latin (French, Spanish) | 30 |
| Unsupported Devanagari (Sanskrit, Konkani; Bhojpuri and Maithili as known-limit rows) | 10 |
| Mixed supported + unsupported (majority each way) | 10 |
| Corrupted: U+0000-interleaved, C1, DEL, mojibake, U+FFFD, symbol noise | 25 |
| U+0000 routing: the existing Chromium-made hi/gu PDFs, end to end | 12 pages |
| The existing OCR dataset, end to end (page language from its truth text) | 16 documents |

**Ground truth:**
- **Source:** labels are known by construction.
- **Manual review:**
  - The owner, or a competent speaker the owner nominates, reviews every Marathi, Nepali, ambiguous and unsupported-Devanagari item, and at least 20% of the Hindi and Gujarati items.
  - The review uses a sheet in the format of `docs/evaluation/m3-detector-benchmark/GROUND-TRUTH-REVIEW.md`.
  - Who checked what, their stated competence, and any corrections are recorded.
  - Items that fail the review are fixed or removed in the generator, and the set is regenerated.
- **Until that review is done,** the set and its results are labelled "unreviewed", and no item is described as independently validated.

**Metrics** (per language, per category, per length bucket of < 20, 20–49, 50–199 and ≥ 200 letters, and per mixed pair):
- Precision and recall per language.
- A confusion matrix: truth en, hi, gu, mr, ne and `und`, against prediction en, hi, gu, mr, ne and `und`.
- Accuracy among non-abstained blocks.
- **Coverage:** the share of supported-language blocks that receive a label.
- **Abstention rate:** the share that are `und`.
- **Unsupported-language handling:** the share of unsupported and corrupted rows that are `und`, with every wrong supported label listed.
- **Mixed detection:** both languages found, `is_mixed` correct, and share error.
- The 0.5 threshold re-measured: accuracy above and below it, at ≥ 20 letters.
- Normalisation invariant violations, which must be 0.

**Reporting:**
- No aggregate-only accuracy. The count is shown next to every number.
- Results are labelled preliminary below 100 items per group.
- They are synthetic and say nothing about real documents.

**Reproduction:** `uv run python scripts/eval/run_lang_eval.py` from `backend/`. The generator and the run are deterministic, and the README gives the exact command and the dataset hash.

---

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Linux x86_64 RSS or thread count differs from aarch64 (OpenBLAS sizes by CPU count) | Blocking gate in PR 3.2; `OPENBLAS_NUM_THREADS=1` measured; fallback pycld2 (+6 MiB, but confidence `null`) |
| Short Devanagari fragments in code-mixed text stay unassigned (benchmark: 3 of 8 mixed rows) | Owner decision: leave them unassigned; documented; script still reported |
| Hindi, Marathi and Nepali confusion | Devanagari gate, 3-way score, 0.5 threshold, ≥ 20 letters; confusion matrix reported |
| Devanagari languages unknown to the model (Bhojpuri, Maithili, Awadhi) labelled `hi` | Disclosed in LIMITS and the API docs; asserted in a test; evaluation rows kept |
| The uncalibrated score is read as a probability | Documented in SPEC, the API and this plan; P-3 offers `null` instead |
| Romanised Indic labelled `en` | Out of scope; disclosed |
| Garbled native text | E5 skip; Latin gate catches mojibake |
| NFC changes nukta code points | Canonical-equivalence semantics; the original is kept |
| Unicode version changes the output | `unicode_version` recorded; CI and dev both use Python 3.12 |
| Ground truth written by the same agent as the code | Review sheet; reviewed and unreviewed rows reported separately; results preliminary |
| Scope creep into M4 | Out-of-scope list; any change needs approval |

---

## 9. Resource estimates and validation

### 9.1 Measured

| Item | macOS arm64 (M5) | Linux aarch64 (container on the same M5) | Source |
|---|---|---|---|
| py3langid wheel | 4.39 MiB | 4.39 MiB | benchmark §2, §3.1 |
| numpy wheel | 5.26 MiB | 14.58 MiB (x86_64: 14.99 MiB, downloaded only) | same |
| Installed | 28.4 MiB | 68.6 MiB | same |
| Added RSS, one child | +134.3 MiB (`ru_maxrss`) | +86.9 MiB loaded; **+116.2 MiB peak** (`VmHWM`) | same |
| `VmPeak` under the 2 GiB `RLIMIT_AS` | not enforced on macOS | 427 MiB; import succeeded | §3.1 |
| Two concurrent children | not measured | 190.7 MiB PSS in total | §3.1 |
| Load time | 0.235 s | 0.25 s | §3, §3.1 |
| Per block (rule C) | about 0.05 ms per call | 0.041 ms median, 0.06 ms p99 | §3, §3.1 |
| 50-page synthetic document (2,000 blocks; NFC + detection only) | not measured | 0.041 s | §3.1 |
| Child peak estimate | M2 peak ≤ 442 MiB + 134 MiB ≈ 576 MiB, below the 2 GiB `RLIMIT_AS` | — | LIMITS.md + benchmark |

### 9.2 Pending gate (not passed yet)
- **Linux x86_64**, the CI platform: memory, time, `VmPeak` and thread count have not been measured. PR 3.2 runs `linux_bench.sh` there and then repeats the measurement in the project environment (§6).
- The normaliser, persistence and full pipeline costs are measured in PRs 3.1, 3.3 and 3.6.

---

## 10. Dependency and licence review

| Package | Version | Licence | Use | Status |
|---|---|---|---|---|
| py3langid | 0.4.0 (wheel SHA-256 `c25bd038…0616`) | BSD-3-Clause | Runtime, job child only | Approved (E1), pending the x86_64 gate |
| numpy | 2.5.5 | BSD-3-Clause; bundled OpenBLAS and gfortran runtime checked by the licence job | py3langid dependency | Approved (E1) |
| hypothesis | pinned in PR 3.1 | MPL-2.0 | Test only | Approved (E3), pending the licence and audit jobs |
| pycld2 | 0.42 | Apache-2.0 | Fallback only | Not added unless E1's gate fails |

---

## 11. Decisions

### 11.1 Recorded owner decisions (2026-12-08)
- **E1–E7:** approved as in §2.
- **Constants:** `MIN_LETTERS = 20`, `MIN_CONFIDENCE = 0.5`, `MIXED_MIN_SHARE = 0.20` (0.20 counts), approved as provisional. Their behaviour is tested in PR 3.2 and re-measured in PR 3.5.
- **Short Devanagari fragments:** leave them unassigned; never force them into hi, mr or ne; report the script.
- **`is_mixed`:** keep the column. The API derives the value, and the database cannot hold a contradicting value (§5.3, §5.8).
- **Nukta:** canonical equivalence for U+0958–U+095F. SPEC FR-NORM-2 is amended in this PR. Original text is unchanged.
- **Ground truth:** prepare a review sheet, and do not claim validation until a competent reviewer has checked it (`GROUND-TRUTH-REVIEW.md`: 65 rows, status NOT REVIEWED).

### 11.2 Pending approval
- **P-1:** approve this plan (revision 3) and merge PR #19.
- **P-2:** two changes from revision 2 introduced by the unsupported-language rules: approve shares over **all** letters (sum ≤ 1, remainder unassigned) and `MIN_COVERAGE = 0.5`.
- **P-3:** store py3langid's uncalibrated score in `language_confidence` (recommended, documented as uncalibrated), or store `null` and use the score only internally.
- **P-4:** approve ISO 15924 codes in `blocks.script` (`Latn`, `Deva`, `Gujr`, `Beng`, …, `Zzzz`, `Zyyy`).
- **P-5:** approve the SPEC amendments in this PR:
  - FR-NORM-1 and FR-NORM-2
  - FR-LANG-1 to FR-LANG-6, and the new FR-LANG-7
  - AC-3.1 and AC-3.2
  - the blocks data model
  - the scope line (EN/HI/GU/MR/NE)
- **P-6:** accept the disclosed limit that Devanagari languages unknown to the model can be labelled `hi`.
- **P-7:** name the ground-truth reviewer(s) for Hindi, Marathi, Nepali and Gujarati.
- **P-8:** acknowledge that the Linux x86_64 resource gate is still pending and blocks PR 3.2.

## 12. Effort estimate

There are six PRs. M2 took 12 PRs (#5–#16), merged between 2026-12-06 and 2026-12-08. M3 is estimated at **2–3 days of directed AI-assisted sessions**, plus the owner's time for §11.2 and the ground-truth review. The largest uncertainties are PR 3.2 (the x86_64 resource gate) and PR 3.5 (dataset quality and review).

## 13. After M3: M4 outline (not started)

M4 depends on M3's `normalized_text` (evidence offsets point into it) and on the language fields. It covers:
- Schema definition and validation.
- Rule-based extraction with grounding, statuses and review.
- Deterministic entities with checksums and masking.
- An optional Ollama provider, off by default, using no new model download.
- The upload, library and detail UI, with `lang` attributes and self-hosted Noto fonts.
- Field and entity evaluation, and the M4 acceptance gate (AC-4.1 to AC-4.7).

The second half (RAG, hybrid retrieval, grounded Q&A, citation verification, advanced evaluation, release) needs its own approved scope and plan.
