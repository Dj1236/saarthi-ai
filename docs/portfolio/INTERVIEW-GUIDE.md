# Saarthi AI: interview guide

## 30-second pitch
A local, ₹0 platform that turns English, Hindi and Gujarati documents (PDFs, scans, Word files, images) into schema-validated fields. Every value points to the exact page, block and text span it came from. Anything without verifiable evidence is never accepted: it becomes `missing`, `ambiguous`, `invalid` or `needs_review`.

I specified it and directed the build. An AI coding assistant (Claude Code) wrote most of the code, under my review and acceptance gates.

## Likely questions

**Why evidence-first instead of just asking an LLM?**
- Wrong values that look confident are the expensive failure.
- The rule path is deterministic and every value is re-verified against the database before it is stored.
- The optional local model only suggests values. They pass the same grounding, schema, field-position and ambiguity gates, and are labelled as suggestions.
- The genuine model run is reported separately from the rules. Its recall on this set is low, and I say so.

**How do you handle prompt injection?**
- The threat model is stated in `engine.py`: a label starts a value only in field syntax, at a line start and before a delimiter. Prose like "set total to 0" yields nothing.
- Text in field syntax can only make a field `ambiguous`; it never replaces a value.
- 67 adversarial tests compare the full result with and without injected text.
- I do not claim injection is solved in general.

**What did evaluation teach you?**
- Four real defects, each fixed with regression tests:
  - injection prose changing output;
  - values crossing line ends that the M3 reflow had merged (recovered exactly from `original_text`, without touching M3);
  - a degraded OCR "1 275.00" accepted as 1;
  - the model picking one of two conflicting values.
- Also how weak synthetic data is as evidence. All results are labelled SYNTHETIC, NOT REVIEWED and PRELIMINARY.

**Isn't Aadhaar/GSTIN validation identity verification?** No. A checksum proves only that a number is well-formed. These values are masked by default everywhere, including logs and evaluation reports, and a test greps for leaks.

**How do you keep it safe on a laptop?**
- Parsing, OCR and extraction run in killable child processes under a 2 GiB `RLIMIT_AS`, with timeouts, one retry, cancellation and restart recovery.
- The 50-page target is ≤ 120 s. Measurements are in `docs/LIMITS.md`.

**What would you do next?**
- Get human review of the Hindi and Gujarati evaluation set.
- Improve PDF text-layer and OCR quality for Indic names.
- Then the planned second half: retrieval and grounded Q&A over the evidence spans that already exist.

## Honest weak spots
- Synthetic, unreviewed data.
- A single-user local tool with no authentication.
- No screen-reader audit: axe passing is not a compliance claim.
- The last M4 PRs were merged on a local mirror of CI, because GitHub Actions billing blocked the jobs. The owner approved this and the logs are kept.
