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

RESULTS_PLACEHOLDER

## Findings and limitations

- **Abstention is by design.** Every row under 20 letters is `und`, so 106 rows here abstain. Six medium Hindi or Nepali rows abstain because their hi/mr/ne score is below 0.5.
- **Known limit (P-6):** Bhojpuri rows are labelled `hi` and Maithili rows `ne`. Sanskrit and Konkani are rejected by the Devanagari gate. Unsupported-language recognition is **not** solved. Only the abstention rules (§5.2) keep text from being forced into a supported label.
- **Document- and page-level `und` on form-like pages:**
  - A page or document is labelled only when its assigned letters cover at least half of all its letters (`MIN_COVERAGE`).
  - Forms and invoices have many lines under 20 letters. Those lines count in the denominator but are never assigned.
  - Two native Hindi PDF pages and four OCR scans (`en-invoice`, `en-hi-invoice`, `hi-form`, `hi-invoice`) therefore get `und` as their primary language, even though their block languages are correct.
  - This follows the approved rule, and the documents are not mislabelled. It does make the `language=` filter miss such documents. It is recorded as an M3 defect for the owner to decide on, and the rule has not been changed.
- **Confidence:** `language_confidence` is an uncalibrated detector score. On the 150 hi/mr/ne long and medium rows, every score ≥ 0.5 was correct, while the few below 0.5 were mixed. That is thin evidence on a synthetic set. It is **not** a calibration.
- **Synthetic text:** the sentences are clean, short and grammatical. Real documents, with OCR noise, tables and other dialects, will perform differently.
