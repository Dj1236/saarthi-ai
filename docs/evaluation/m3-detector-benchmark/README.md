# M3 language-detector candidate benchmark (2026-12-08, revision 2)

**Purpose:** choose a language detector for M3 within the approved constraints. This is a **candidate-selection experiment** on a small SYNTHETIC set. It does **not** measure real-world accuracy.

**Constraints applied:**
- Must support `en`, `hi`, `gu`, `mr` and `ne`.
- Wheel or package of at most 150 MB.
- At most 300 MiB of additional RSS.
- ₹0 cost and no model downloads.

**Setup:**
- Each candidate was installed in its own disposable virtual environment outside the repository (Python 3.12.14, macOS 27.2, Apple M5).
- The project's `pyproject.toml`, `uv.lock` and `DEPENDENCIES.md` were not changed, and no candidate is a project dependency.
- **Linux (revision 2):** measured natively on **Linux aarch64** in a disposable `python:3.12-slim` container on the same Mac (§3.1). **Linux x86_64 memory and time are not measured:** only its wheel sizes were downloaded. x86_64 is the CI platform, so PR 3.2 must still repeat the measurements there (§8).

## 1. Candidates

| Candidate | Version | Licence (checked in the installed `licenses/` file) | Python | Languages in its label set | Outcome |
|---|---|---|---|---|---|
| **py3langid** | 0.4.0 | BSD-3-Clause; depends on numpy 2.5.5 (BSD-3-Clause) | ≥ 3.10; pure-Python wheel | 140 labels, including en, hi, gu, mr, ne, bn, ta | **Selected** |
| pycld2 | 0.42 | Apache-2.0 | cp36–cp313 wheels | 282 codes, including en, hi, gu, mr, ne, bn, ta | Fallback (see §6) |
| langdetect | 1.0.9 | Apache-2.0 (file). Metadata says MIT: a mismatch | `py2-none-any` wheel; last release 2021 | 55 profiles, including en, hi, gu, mr, ne, bn, ta | Rejected |
| lingua-language-detector | 2.2.0 | Apache-2.0 | ≥ 3.12 | 75 languages; **no Nepali** | Rejected earlier: no `ne`, and wheel 162–165 MiB > 150 MB |
| gcld3 | 3.0.13 | not stated on PyPI | sdist only (needs a protobuf build) | — | Not tested: no wheels |
| fasttext-langdetect | 1.2.0 | MIT wrapper | — | — | Not tested: downloads a model at runtime, and the usual `lid.176` model is CC-BY-SA |

Language support was checked in the installed package itself (label list, code table or profile directory), not only in its description.

## 2. Size

| Candidate | Wheel, macOS arm64 | Wheel, Linux x86_64 | Installed (site-packages) |
|---|---|---|---|
| py3langid 0.4.0 | 4.39 MiB (pure Python) | 4.39 MiB | macOS: 4.4 MiB, plus numpy 23.9 MiB = **28.4 MiB**. Linux aarch64: **68.6 MiB** with numpy (§3.1) |
| numpy 2.5.5 (py3langid dependency) | 5.26 MiB | 14.99 MiB (aarch64: 14.58 MiB) | (included above). x86_64 wheel unpacks to 50.3 MiB |
| pycld2 0.42 | 4.60 MiB | 9.43 MiB | 6.3 MiB |
| langdetect 1.0.9 | 0.95 MiB | 0.95 MiB | 2.4 MiB, plus `six` |

All three are far below the 150 MB limit. numpy is not currently in `backend/uv.lock`, so it would be a new transitive dependency.

## 3. Memory and time (macOS, median of 3 fresh processes)

**Method** (`bench.py`, `mem1.py`):
- *Baseline* is the RSS after the interpreter and `psutil` start.
- *Loaded* is the RSS after importing the package and making the first call.
- *Peak* is the process high-water mark (`ru_maxrss`) after running every example 21 times.
- *Load time* covers the import plus the first call.

| Candidate | Baseline | Loaded | Peak | **Added (peak − baseline)** | Load time | Per-call latency (median / p95 / max) |
|---|---|---|---|---|---|---|
| py3langid, model loaded once (`mem1.py`) | 18.7 MiB | 152.5 MiB | 153.0 MiB | **+134.3 MiB** | 0.235 s | 0.047 / 0.066 / 0.109 ms |
| pycld2 | 20.1 MiB | 20.7 MiB | 26.2 MiB | **+6.1 MiB** | < 0.01 s warm; 0.51 s with a cold file cache | 0.002 / 0.003 / 0.013 ms |
| langdetect (seed 0) | 20.3 MiB | 86.6 MiB | 86.8 MiB | **+66.5 MiB** | 0.075 s | 0.40 / 1.54 / 6.08 ms |

- **py3langid:**
  - The model is decompressed into numpy arrays in every process that loads it.
  - Restricting it to 5 or 3 languages with `set_languages` does **not** reduce memory: +134.1 to +134.5 MiB in every mode.
  - `bench.py` loads three identifiers, so its own figure (+301.8 MiB) counts the model three times. The single-load figure above is the one that applies.
- **In the job child:** with py3langid, each spawned job child would pay about 0.24 s and about 134 MiB on macOS. With 2 workers that is up to about 268 MiB extra across both children.

### 3.1 Linux aarch64 (revision 2; `linux_bench.sh` + `linux_bench.py`)

**Platform:** Linux 6.8 aarch64 (colima VM, 2 vCPU) on the same Apple M5; Python 3.12.16; glibc 2.41; py3langid 0.4.0 and numpy 2.5.5 from PyPI into a throwaway venv in the container. Raw output: `results/linux-aarch64.json` and `results/linux-aarch64-wheels.txt` (wheel names, byte sizes and SHA-256).

**Method:**
- Each measurement runs in a fresh interpreter. It first applies the job child's **2 GiB `RLIMIT_AS`**, as `backend/app/orchestration/child.py` does, and only then imports numpy and py3langid.
- It uses the **rule-C prototype with one model instance** (`rule3.py`, §5.4), not three identifiers.
- *Baseline* is `VmRSS` before the import. *Loaded* is `VmRSS` after it. *Peak* is `VmHWM` after running both sets 3 times, the latency loop and the 50-page run.

| Measure | Result (3 fresh processes) | Limit |
|---|---|---|
| Wheels | py3langid 4,600,605 bytes (4.39 MiB); numpy aarch64 15,284,117 bytes (14.58 MiB); numpy x86_64 15,720,599 bytes (14.99 MiB) | 150 MB per package |
| Installed footprint (site-packages delta) | 70,284 KiB = **68.6 MiB** | — |
| Interpreter baseline RSS | 16.9 MiB | — |
| Loaded RSS | 103.8 MiB, so **+86.9 MiB** | — |
| Peak (`VmHWM`) | 133.1 MiB, so **+116.2 MiB** | **300 MiB added** |
| `VmPeak` (virtual) | 427 MiB, inside the 2 GiB `RLIMIT_AS`; import and load succeeded under the limit | 2 GiB |
| Threads after load | 2 (one per vCPU; OpenBLAS sizes its pool by CPU count) | — |
| Load time (import + model) | 0.252–0.260 s | — |
| `rank()` latency, 2,000 calls on long sentences | median 0.030 ms; p99 0.043–0.046 ms | — |
| Rule-C `block()` latency, same inputs | median 0.041 ms; p99 0.057–0.062 ms; max 0.70 ms | — |
| 50-page synthetic document: 2,000 blocks, 83,391 characters, NFC + rule C | **0.041 s** | 120 s base job timeout |
| Two concurrent processes, sampled together after both loaded and ran the sets | RSS 104.4 + 104.4 = 208.7 MiB; **PSS 95.4 + 95.4 = 190.7 MiB**; each +116.0 MiB peak | 300 MiB added per child |

- **Not included:** parsing, OCR, the real normaliser (not written yet) and the M3 persistence code. The 50-page figure covers detection plus NFC only.
- **The two concurrent children do not share the model:** PSS is close to RSS, so 2 workers cost about 2 × 116 MiB.
- **macOS reports more:** +134.3 MiB on macOS against +116.2 MiB peak on Linux aarch64. Both are within the limit. They use different counters (`ru_maxrss` against `VmHWM`).

## 4. Benchmark set (`benchset.json`, generated by `make_set.py`)

The sentences were written by the AI assistant and the categories are known by construction. **No native speaker has checked the text yet:** the owner or a speaker must spot-check it before any result is used beyond candidate selection.

| Category | Count | Content |
|---|---|---|
| long | 40 | 8 sentences each in en, hi, gu, mr, ne, on the same topics (bills, forms, meetings) |
| short (< 20 letters) | 20 | 4 each in en, hi, gu, mr, ne |
| ambiguous | 6 | Devanagari words shared by hi, mr and ne (for example भारत सरकार, दिनांक) |
| mixed | 8 | en+hi ×3, en+gu ×2, en+mr ×1, en+ne ×1, hi+gu ×1 |
| digits only | 5 | ASCII, Devanagari and Gujarati digits; a date; a ₹ amount |
| out of set | 8 | Bengali ×4, Tamil ×4 |
| corrupted | 5 | Hindi and Gujarati with every third character replaced by U+0000; UTF-8 mojibake; 12 × U+0000; symbols only |
| **Total** | **92** | |

"Letters" means Unicode categories L\* and M\*, so combining marks count with their base character.

Revision 2 adds `supplement.json` (generated by `make_supplement.py`, 28 rows), described in §5.5.

**Dataset versions:**

| File | Rows | SHA-256 |
|---|---|---|
| `benchset.json` | 92 | `3786d5730c0cf9b2fa60ca703f59b3d345e8dc1ef55d414b910bc5b767bb11cb` |
| `supplement.json` | 28 | `cab5ce9f2984f48cce0879334d58981cf7114ef34621f2fcf902314b549319b1` |

## 5. Results

**Raw detector:** each library's own top label. **Proposed rule:** variant B in `rule2.py`, which is the M3 plan's rule (M3-PLAN §6). All three detectors gave identical outputs across 3 fresh processes.

### 5.1 Long text, raw detector (8 per language)

All three candidates labelled all 40 long sentences correctly. Every per-language precision and recall is 8/8, and the confusion matrix is diagonal:

| true \ predicted | en | hi | gu | mr | ne | other | und |
|---|---|---|---|---|---|---|---|
| en | 8 | 0 | 0 | 0 | 0 | 0 | 0 |
| hi | 0 | 8 | 0 | 0 | 0 | 0 | 0 |
| gu | 0 | 0 | 8 | 0 | 0 | 0 | 0 |
| mr | 0 | 0 | 0 | 8 | 0 | 0 | 0 |
| ne | 0 | 0 | 0 | 0 | 8 | 0 | 0 |

**This set does not tell the candidates apart on clean long text.** The sentences contain distinctive function words (है, आहे, छ, છે). This is a limitation of the set, not evidence of real-world accuracy.

### 5.2 Where the candidates differ (raw output)

**Short text: correct raw labels out of 20.** Under FR-LANG-3, every one of these must become `und` anyway.
- py3langid: 17. `Paid` → `se`; one mr → `ne`; one ne → `hi`.
- pycld2: 19. One ne → `hi`.
- langdetect: 16.

**Ambiguous Devanagari (6), raw labels:**
- py3langid: `ne`, `sa` ×4, `gom`.
- pycld2: `hi` ×4, `ne` ×2.
- langdetect: `hi`, `ne` ×2, `mr` ×3.

All three are effectively guesses. FR-LANG-3 must abstain.

**Mixed (8), raw top label:**
- py3langid: one label per block; English+Marathi → `gom` 0.46 vs `mr` 0.42.
- pycld2: reports two languages with percentages for 7 of 8 blocks.
- langdetect: one or two labels.

**Digits only (5), raw labels:**
- py3langid: `zxx`, `ne`, `gu`, `sr`, `ko`.
- pycld2: `un` ×5.
- langdetect: `und`, `ne`, `gu`, `und`, `und`.

**Bengali and Tamil (8):** all three return `bn` or `ta`, which is correct and outside the M3 set.

**Corrupted (5):**
- py3langid and langdetect label the U+0000-interleaved Hindi and Gujarati as `hi` and `gu`.
- pycld2 **raises** (`error: input contains invalid UTF-8`) on U+0000 and on C1 control characters.

### 5.3 Proposed rule with py3langid (`rule2.py`, output in `results/rule-b-output.txt`)

| Category | Expected | Correct |
|---|---|---|
| long | the true language | 40 / 40 |
| short | `und` (fewer than 20 letters) | 20 / 20 |
| ambiguous | `und` | 6 / 6 |
| mixed | both languages present and `is_mixed` | 5 / 8 |
| digits | `und` | 5 / 5 |
| out of set | `und` | 8 / 8 |
| corrupted | `und` | 3 / 5 |

**The two corrupted failures** are the U+0000-interleaved Hindi and Gujarati, still labelled `hi` and `gu`. The M3 plan therefore skips detection for any block whose `original_text` contains a C0 control other than tab, newline or carriage return. That is the same signal M2 uses to route pages to OCR.

**The three mixed failures:**
- en+hi with fewer than 20 Devanagari letters gave `en` only. This happened twice.
- hi+gu with fewer than 20 Devanagari letters gave `gu` only.

Short Devanagari fragments cannot be split between hi, mr and ne, so they stay unassigned. This is a documented limitation. The owner has since decided to leave them unassigned (M3-PLAN §11).

**Rule A (`rule.py`, not committed) was rejected.** It used the full-model posterior as confidence: Devanagari posteriors were only 0.53–0.80, and one Marathi sentence fell below 0.5. It also gave 1/8 on mixed text, because Latin fragments inside Indic blocks are shorter than 20 letters.

### 5.4 Rule C with py3langid (revision 2: `rule3.py`, output in `results/rule-c-output.txt`)

Rule C is the rule in M3-PLAN revision 3, §5.2. It changes rule B in five ways:
- **E5 skip:** uses M2's own control-character definition (`backend/app/parsers/quality.py::_is_control`: C0 except tab, newline and carriage return; DEL; C1).
- **Devanagari gate:** the pooled Devanagari letters must get a full-model top label in {hi, mr, ne}. Otherwise they stay unassigned. The equivalent gate already applied to Latin (`en`).
  - Without the gate, the 3-way restriction would force the Sanskrit row into `ne` (score 0.73) and the Konkani row into `mr` (0.84). Both are above the 0.5 threshold, so the threshold alone would not catch them.
  - With the gate, the full model's top labels are `sa` and `gom`, and both rows are `und`.
  - The cp1252 mojibake rows are caught by the Latin gate: the full model's top labels are `yo` 0.28 and `gcf` 0.25.
- **One model instance:** the 3-way score is the full-model score renormalised over {hi, mr, ne}. This gives the same labels as `set_languages` on all 120 rows, with a score difference of at most 9.8 × 10⁻⁵ (float32 rounding). It halves memory compared with loading two identifiers.
- **Shares over all letters:** shares are divided by all the block's letters, so they sum to at most 1. The remainder is unassigned letters (unsupported script, short fragment or abstention).
- **Coverage:** a block gets a language only when the assigned letters cover at least half of its letters (`MIN_COVERAGE = 0.5`).

| Category | Rows | Expected | Correct |
|---|---|---|---|
| long | 40 | true language | 40 |
| short | 20 | `und` | 20 |
| ambiguous | 6 | `und` | 6 |
| mixed | 8 | both languages, `is_mixed` | 5 (same three failures as rule B) |
| digits | 5 | `und` | 5 |
| out of set (bn, ta) | 8 | `und` | 8 |
| corrupted | 5 | `und` | **5** (rule B: 3) |
| empty and whitespace | 4 | `und` | 4 |
| digits and symbols | 4 | `und` | 4 |
| unsupported script (pa, ur, te, ru, zh) | 5 | `und` | 5 |
| unsupported Latin (fr, es, de) | 3 | `und` | 3 |
| unsupported Devanagari (sa, gom, bho) | 3 | `und` | **2:** Bhojpuri → `hi` 0.947 |
| mixed with unsupported | 2 | en-majority + bn: `en` with share < 1; ta-majority + en: `und` | 2 |
| mojibake | 3 | `und` | 3 |
| control (C1 NEL, DEL, form feed) | 3 | `und` (skipped) | 3 |
| U+FFFD in place of one vowel sign | 1 | `hi` | 1 |

**Single-label view** (110 rows; the 10 mixed rows have two truths and are scored above):

| truth \ predicted | en | hi | gu | mr | ne | und |
|---|---|---|---|---|---|---|
| en (12) | 8 | 0 | 0 | 0 | 0 | 4 |
| hi (13) | 0 | 9 | 0 | 0 | 0 | 4 |
| gu (12) | 0 | 0 | 8 | 0 | 0 | 4 |
| mr (12) | 0 | 0 | 0 | 8 | 0 | 4 |
| ne (12) | 0 | 0 | 0 | 0 | 8 | 4 |
| und (49) | 0 | **1** | 0 | 0 | 0 | 48 |

- **Precision:** en 8/8, hi 9/10, gu 8/8, mr 8/8, ne 8/8.
- **Recall:** 8/12 for each language except hi (9/13). Every miss is a short row that FR-LANG-3 requires to be `und`.
- **Coverage:** 41 of 61 supported-truth rows answered; abstention 20/61; accuracy among answered 41/41.
- **`und`-truth rows:** 48/49 `und`. The one wrong label is the Bhojpuri row.

**The Bhojpuri failure is a known limit of the model, not of the rule.** py3langid has no Bhojpuri, Maithili or Awadhi label, so it cannot reject them. Its nearest known language is Hindi. M3 must say so in the API documentation and in LIMITS.

**One expectation was corrected before these results were recorded:** row `s19` was meant as English-majority text with a Bengali tail. As first written, the Bengali was longer than the English, and rule C correctly abstained. The row was rewritten so English is the majority. The Tamil-majority row `s20` covers the opposite case. Rule C itself was not changed.

### 5.5 Supplementary set (`supplement.json`)

| Category | Rows | Content |
|---|---|---|
| empty | 4 | `""`, a space, `"\n\t\n"`, NBSP + ZWSP |
| digits_symbols | 4 | ₹ with Devanagari digits; a Gujarati-digit date; a phone number; symbols |
| unsupported_script | 5 | Punjabi (Gurmukhi), Urdu (Arabic), Telugu, Russian, Chinese |
| unsupported_latin | 3 | French, Spanish, German |
| unsupported_devanagari | 3 | Sanskrit, Konkani, Bhojpuri |
| mixed_unsupported | 2 | English-majority + Bengali; English + Tamil-majority |
| mojibake | 3 | Hindi and Gujarati UTF-8 read as cp1252; English UTF-16 read as Latin-1 |
| control | 3 | C1 NEL in Hindi; DEL in Gujarati; form feed after English |
| replacement_char | 1 | Hindi with one vowel sign replaced by U+FFFD |

The same caveat applies: the AI assistant wrote it, and nobody has independently checked it. The Konkani and Bhojpuri sentences in particular need a reviewer (`GROUND-TRUTH-REVIEW.md`).

## 6. Confidence semantics of py3langid 0.4.0 (`confidence.py`, output in `results/confidence-output.txt`)

Read from the installed source (`py3langid/langid.py`, `_decide`) and checked by measurement.

**What the number is:**
- The model computes a naive-Bayes log score per language.
- With `norm_probs=True`, it divides the scores by √(input length in UTF-8 bytes) and applies a softmax over the **currently active** candidate languages.
- The source comment says this "keeps softmax calibrated across lengths". **No calibration data ships with the package, and none was measured here.** The value is an **uncalibrated, length-tempered softmax score**: comparable only within one candidate set, one model version and similar lengths. It is not a probability that the label is correct, and the M3 documents must not call it one.

**Measured behaviour:**
1. Scores over the active set sum to 1.000000.
2. **No features means a uniform score.** `""` and whitespace score 1/3 for each of {hi, mr, ne}, and 2/142 for the full model's top label (142 model columns, 140 labels; `sr` folds two columns).
3. **Restriction inflates the score.** Restricting to {hi, mr, ne} renormalises: the same Marathi sentence scores 0.49 in the full model and 0.81 restricted. A threshold is therefore only meaningful together with its candidate set.
4. **Length matters.** Over prefixes of the 24 long Devanagari sentences, the median 3-way score rises from 0.46 (≤ 5 letters) to 0.70 (≤ 20) and 0.89 (whole sentence). Below 20 letters, many prefixes are wrong while still scoring ≥ 0.5.
5. **Threshold behaviour at ≥ 20 letters** (120 prefixes from the same 24 sentences, so not independent; not a calibration study):

   | Threshold | Correct at or above it | Correct below it |
   |---|---|---|
   | 0.4 | 117 / 120 | 0 / 0 |
   | 0.5 | 112 / 113 | 5 / 7 |
   | 0.6 | 103 / 103 | 14 / 17 |
   | 0.7 | 84 / 84 | 33 / 36 |

   Errors concentrate below each threshold, and accuracy at or above it does not fall as the threshold rises. 0.5 rejects 7 prefixes, 2 of them wrong, and keeps 1 wrong. This supports keeping 0.5 together with the 20-letter minimum, but the evidence is thin.
6. **Repeatable:** 1,000 calls on one input give one distinct float.
7. **Input handling inside py3langid:** all-uppercase input is lowercased, and the text is NFC-normalised again internally.

**Consequence for M3:**
- Store it as `language_confidence` only with the meaning "detector score among the recorded candidate set, uncalibrated".
- Record the candidate set and `norm_probs` in provenance (E6).
- Treat `null` as "no model decided" (Gujarati by script; Latin runs under 20 letters).
- If the owner does not accept an uncalibrated score in `language_confidence`, the alternative is to store `null` and use the score only internally for the 0.5 abstention rule. That gives up no detection behaviour.

## 7. Recommendation

**Select py3langid 0.4.0 (with numpy 2.5.5) for M3.** Reasons:
- **Within both limits:** wheel 4.39 MiB plus numpy 5.26 / 14.99 MiB; +134 MiB RSS on macOS and +116 MiB peak on Linux aarch64, against a 300 MiB limit.
- **Covers all five languages,** Nepali included.
- **Restricts candidates natively:** `set_languages(["hi", "mr", "ne"])`, which is FR-LANG-1 stage 2.
- **Returns the model's own score** (§6), so nothing is invented. It is an uncalibrated softmax score, not a probability.
- **Deterministic** across processes. Pure Python plus numpy, with no native build.

**pycld2 as fallback:**
- Smaller and faster (+6 MiB), with per-language percentages.
- It has no probability, so `language_confidence` would always be `null`.
- It cannot be restricted to candidates, and it raises on control characters.

**Rejected:** langdetect (unmaintained since 2021, slower, Python 2 wheel tag, metadata licence mismatch), lingua (no `ne`, oversized), gcld3 and fasttext (see §1).

## 8. Pending gate before PR 3.2 merges

Linux aarch64 passed every limit (§3.1). **Linux x86_64 memory and time have not been measured.** PR 3.2 must:
1. Run `linux_bench.sh` on an x86_64 Linux runner, and again with the project's own locked environment once numpy and py3langid are in `uv.lock`.
2. Record every row of the §3.1 table, plus the runner's CPU count. OpenBLAS sizes its thread pool by CPU count, so the 2-vCPU figures may grow on a larger runner.
3. **Stop without merging** if a wheel is over 150 MB, if peak added RSS is over 300 MiB, or if the import fails under the 2 GiB `RLIMIT_AS`. The limits are not changed.
4. Pass the licence and audit jobs with numpy in the lockfile.

## 9. Reproduce

Run from this directory:
```sh
python3 make_set.py                                   # writes benchset.json
uv venv -p 3.12 /tmp/v && uv pip install --python /tmp/v/bin/python py3langid==0.4.0 psutil==7.1.3
/tmp/v/bin/python -I bench.py py3langid results/out-py3langid-1.json
/tmp/v/bin/python -I mem1.py full                     # single-load memory
/tmp/v/bin/python -I rule2.py                         # rule B
python3 make_supplement.py                            # writes supplement.json
/tmp/v/bin/python -I rule3.py benchset.json supplement.json   # rule C (§5.4)
/tmp/v/bin/python -I confidence.py benchset.json      # §6
python3 analyse.py                                    # tables in §5 (needs all results/out-*.json)
# Linux (§3.1), in a disposable container; colima only mounts $HOME, so write output there:
docker run --rm -v "$PWD":/bench:ro -v "$PWD/results":/out python:3.12-slim sh /bench/linux_bench.sh
```
The same steps with `pycld2==0.42` or `langdetect==1.0.9` produce the other `out-*.json` files.
