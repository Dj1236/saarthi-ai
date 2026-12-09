# M3 language evaluation (PR 3.5)

**SYNTHETIC, NOT REVIEWED, PRELIMINARY.** These results come from a set written by the AI assistant, with labels known by construction. No native or competent speaker has reviewed it (owner decision P-7). The numbers say nothing about accuracy on real documents. They make no claim of production accuracy or of calibrated confidence.

## Dataset

- **File:** `data/evaluation/language/dataset.json`, version `saarthi-lang-eval/1`. Its SHA-256 is recorded with every result.
- **Generator:** `scripts/eval/gen_lang_dataset.py`. It uses a fixed seed, and regeneration is byte-identical (tested).
- **Rows:** 485, all marked `NOT REVIEWED`. The registers are forms, letters, notices, lists and tables. These differ from the detector benchmark, which is not reused here.
- **Categories:**
  - long (≥ 50 letters; 30 per language)
  - medium (20–49; 20 per language)
  - short (< 20; 10 per language)
  - mixed (en+hi, en+gu, en+mr, en+ne and hi+gu; 10 each)
  - short code-mixed fragments (20)
  - ambiguous Devanagari built from words shared by hi, mr and ne (20)
  - digits, dates and amounts in three digit systems, and symbols (15)
  - empty (5)
  - unsupported scripts and languages: Bengali, Tamil, Punjabi, Urdu, Telugu, French, Spanish (30)
  - other Devanagari: Sanskrit and Konkani; Bhojpuri and Maithili as known-limit rows (10)
  - supported and unsupported text mixed, with the majority each way (10)
  - corrupted (25): U+0000-interleaved, C1, DEL, mojibake, U+FFFD and symbol noise
- **Truth:** the language the row was built from. Exceptions:
  - Rows under 20 letters, unsupported rows and control-character rows expect `und`.
  - Mixed rows expect the language with the larger share, and their shares are known by construction.
  - Ambiguous rows have no truth. Only their outcomes are counted.
- **End to end** (`--e2e`, needs Tesseract) runs the full pipeline on committed files:
  - the 8 native hi/gu PDFs, whose pages route to OCR through the U+0000 rule. M3-PLAN §7 expected 12 pages; the committed set has 8.
  - the 16 clean scans of the OCR dataset, with the truth language taken from `scripts/eval/documents.json`

## Review status

`data/evaluation/language/REVIEW.md` lists 194 rows for review. These are every Marathi, Nepali, ambiguous and other-Devanagari row, every mixed row with mr or ne, and a seeded 20% of the Hindi and Gujarati rows. **No row has been reviewed.** Until a reviewer completes the sheet, every figure below is from unreviewed rows, and no row is described as validated. Corrections go into the generator, and the set is then regenerated.

## Reproduce

```sh
uv run --project backend python scripts/eval/gen_lang_dataset.py      # dataset.json, REVIEW.md
uv run --project backend python scripts/eval/run_lang_eval.py --e2e   # results/<date>-<sha>-language.json
uv run --project backend python scripts/eval/run_lang_eval.py --summary docs/evaluation/results/<file>
```

`tests/test_lang_eval.py` checks the following:
- Regeneration is byte-identical.
- The table below matches its results file.
- The results name the committed dataset's SHA-256.
- The stored per-row predictions still reproduce. Labels must match exactly; scores may differ by at most 1e-4 across CPUs.

## Results

<!-- results:2026-12-09-168e9aa-language.json -->
Results file: `docs/evaluation/results/2026-12-09-168e9aa-language.json`  
Dataset: `data/evaluation/language/dataset.json` `saarthi-lang-eval/1`, SHA-256 `ec216beea7b1f2720a304fb54141f7861b9ec32b9f6855cd9b31d3e3e4fd13cc`, 485 rows, 0 reviewed.  
**SYNTHETIC, NOT REVIEWED, PRELIMINARY: says nothing about real documents.** Groups under 100 rows are marked *prelim*.

Reviewed rows: none. All figures below are from **unreviewed** rows.

**By language (long, medium and short rows)**

| group | rows | correct | abstained (und) | accuracy when labelled | coverage of supported |
|---|---|---|---|---|---|
| en *prelim* | 60 | 59/60 (98.3%) | 11/60 (18.3%) | 49/49 (100.0%) | 49/50 (98.0%) |
| gu *prelim* | 60 | 60/60 (100.0%) | 10/60 (16.7%) | 50/50 (100.0%) | 50/50 (100.0%) |
| hi *prelim* | 60 | 58/60 (96.7%) | 12/60 (20.0%) | 48/48 (100.0%) | 48/50 (96.0%) |
| mr *prelim* | 60 | 60/60 (100.0%) | 10/60 (16.7%) | 50/50 (100.0%) | 50/50 (100.0%) |
| ne *prelim* | 60 | 57/60 (95.0%) | 13/60 (21.7%) | 47/47 (100.0%) | 47/50 (94.0%) |

**By category**

| group | rows | correct | abstained (und) | accuracy when labelled | coverage of supported |
|---|---|---|---|---|---|
| ambiguous_devanagari *prelim* | 20 | 0/0 (n/a) | 19/20 (95.0%) | 0/0 (n/a) | 0/0 (n/a) |
| code_mixed_short *prelim* | 20 | 20/20 (100.0%) | 20/20 (100.0%) | 0/0 (n/a) | 0/0 (n/a) |
| corrupted *prelim* | 25 | 24/25 (96.0%) | 22/25 (88.0%) | 3/3 (100.0%) | 3/4 (75.0%) |
| digits_symbols *prelim* | 15 | 15/15 (100.0%) | 15/15 (100.0%) | 0/0 (n/a) | 0/0 (n/a) |
| empty *prelim* | 5 | 5/5 (100.0%) | 5/5 (100.0%) | 0/0 (n/a) | 0/0 (n/a) |
| long | 150 | 150/150 (100.0%) | 0/150 (0.0%) | 150/150 (100.0%) | 150/150 (100.0%) |
| medium | 100 | 94/100 (94.0%) | 6/100 (6.0%) | 94/94 (100.0%) | 94/100 (94.0%) |
| mixed *prelim* | 50 | 50/50 (100.0%) | 0/50 (0.0%) | 50/50 (100.0%) | 50/50 (100.0%) |
| mixed_unsupported *prelim* | 10 | 10/10 (100.0%) | 5/10 (50.0%) | 5/5 (100.0%) | 5/5 (100.0%) |
| short *prelim* | 50 | 50/50 (100.0%) | 50/50 (100.0%) | 0/0 (n/a) | 0/0 (n/a) |
| unsupported *prelim* | 30 | 30/30 (100.0%) | 30/30 (100.0%) | 0/0 (n/a) | 0/0 (n/a) |
| unsupported_devanagari *prelim* | 10 | 6/10 (60.0%) | 6/10 (60.0%) | 0/4 (0.0%) | 0/0 (n/a) |

**By length (letters)**

| group | rows | correct | abstained (und) | accuracy when labelled | coverage of supported |
|---|---|---|---|---|---|
| <20 | 106 | 94/94 (100.0%) | 106/106 (100.0%) | 0/0 (n/a) | 0/0 (n/a) |
| 20-49 | 137 | 119/129 (92.2%) | 38/137 (27.7%) | 94/98 (95.9%) | 94/100 (94.0%) |
| 50-199 | 242 | 241/242 (99.6%) | 34/242 (14.0%) | 208/208 (100.0%) | 208/209 (99.5%) |
| >=200 *prelim* | 0 | 0/0 (n/a) | 0/0 (n/a) | 0/0 (n/a) | 0/0 (n/a) |

**By mixed pair**

| group | rows | correct | abstained (und) | accuracy when labelled | coverage of supported |
|---|---|---|---|---|---|
| en+gu *prelim* | 10 | 10/10 (100.0%) | 0/10 (0.0%) | 10/10 (100.0%) | 10/10 (100.0%) |
| en+hi *prelim* | 10 | 10/10 (100.0%) | 0/10 (0.0%) | 10/10 (100.0%) | 10/10 (100.0%) |
| en+mr *prelim* | 10 | 10/10 (100.0%) | 0/10 (0.0%) | 10/10 (100.0%) | 10/10 (100.0%) |
| en+ne *prelim* | 10 | 10/10 (100.0%) | 0/10 (0.0%) | 10/10 (100.0%) | 10/10 (100.0%) |
| hi+gu *prelim* | 10 | 10/10 (100.0%) | 0/10 (0.0%) | 10/10 (100.0%) | 10/10 (100.0%) |

**Precision and recall** (rows with a defined truth)

| language | precision | recall |
|---|---|---|
| en | 87/87 (100.0%) | 87/88 (98.9%) |
| hi | 52/54 (96.3%) | 52/55 (94.5%) |
| gu | 60/60 (100.0%) | 60/60 (100.0%) |
| mr | 53/53 (100.0%) | 53/53 (100.0%) |
| ne | 50/52 (96.2%) | 50/53 (94.3%) |

**Confusion matrix** (rows: truth; columns: prediction)

| truth | en | hi | gu | mr | ne | und |
|---|---|---|---|---|---|---|
| en | 87 | 0 | 0 | 0 | 0 | 1 |
| hi | 0 | 52 | 0 | 0 | 0 | 3 |
| gu | 0 | 0 | 60 | 0 | 0 | 0 |
| mr | 0 | 0 | 0 | 53 | 0 | 0 |
| ne | 0 | 0 | 0 | 0 | 50 | 3 |
| und | 0 | 2 | 0 | 0 | 2 | 152 |

**Mixed blocks:** both languages found 50/50 (100.0%); `is_mixed` correct 50/50 (100.0%); largest share error 0.0.  
**Unsupported, corrupted and no-language rows that are `und`:** 102/106 (96.2%).  
**Wrong supported labels:** `unsupported_devanagari-007` (bho → hi, known limit), `unsupported_devanagari-008` (bho → hi, known limit), `unsupported_devanagari-009` (mai → ne, known limit), `unsupported_devanagari-010` (mai → ne, known limit).  
**Ambiguous Devanagari outcomes:** ne 1, und 19.  
**0.5 threshold re-measured** (hi, mr and ne long and medium rows; correct means the best of hi/mr/ne is the truth): score>=0.5 145/145 (100.0%); score<0.5 2/5 (40.0%); gate_rejected 0/0 (n/a).  
**Normalisation invariant violations:** 0.

**End to end** (the full pipeline, Tesseract `eng+hin+guj`):
- Native hi/gu PDFs, U+0000 routing: page primary language correct 6/8 (75.0%) pages; OCR status per page: done 8.
- OCR dataset scans: document language correct (all truth languages found; single-language documents also need the primary language) 12/16 (75.0%). Wrong: `en-hi-invoice` (en+hi → und ['en']), `en-invoice` (en → und ['en']), `hi-form` (hi → und ['hi']), `hi-invoice` (hi → und ['hi', 'ne']).
<!-- /results -->

## Findings and limitations

- **Abstention is by design.** Every row under 20 letters is `und`, so 106 rows here abstain. Six medium rows (20–44 letters) also abstain:
  - Five are Hindi or Nepali rows whose hi/mr/ne score is below 0.5. For both Hindi rows the best candidate was `ne`, so the threshold prevented two wrong labels. For two of the three Nepali rows it rejected a correct one.
  - One is an English fragment (`Item description, quantity and`) that the unrestricted model did not label `en`.
- **Known limit (P-6):** Bhojpuri rows are labelled `hi` and Maithili rows `ne`. Sanskrit and Konkani are rejected by the Devanagari gate. Unsupported-language recognition is **not** solved. Only the abstention rules (§5.2) keep text from being forced into a supported label.
- **Document- and page-level `und` on form-like pages:**
  - A page or document is labelled only when its assigned letters cover at least half of all its letters (`MIN_COVERAGE`).
  - Forms and invoices have many lines under 20 letters. Those lines count in the denominator but are never assigned.
  - Two native Hindi PDF pages and four OCR scans (`en-invoice`, `en-hi-invoice`, `hi-form`, `hi-invoice`) therefore get `und` as their primary language, even though their block languages are correct.
  - This follows the approved rule, and the documents are not mislabelled. It does make the `language=` filter miss such documents. It is recorded as an M3 defect for the owner to decide on, and the rule has not been changed.
- **Confidence:** `language_confidence` is an uncalibrated detector score. On the 150 hi/mr/ne long and medium rows, every score ≥ 0.5 was correct, while the few below 0.5 were mixed. That is thin evidence on a synthetic set. It is **not** a calibration.
- **Synthetic text:** the sentences are clean, short and grammatical. Real documents, with OCR noise, tables and other dialects, will perform differently.
