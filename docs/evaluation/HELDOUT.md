# Held-out evaluation (M7)

> **SYNTHETIC, NOT REVIEWED.** `data/evaluation/retrieval-heldout/` was generated with seed 72026 (`gen_retrieval_dataset.py --heldout`) after the M5 and M6 code was frozen (`main` at `29e8a75`), and nothing was tuned on it. `dataset.json` sha256 `4202946f…555ea` (dev set `c25d08f8…fed4`). No fact sentence is shared with the dev set. However, 19 of 73 question wordings and 51 of 156 query wordings recur with different values, because both sets draw on the same template pools. So this is held out in values, not in style. Intervals are Wilson 95%. Per-language intervals are omitted because every language has n < 30 questions.

Results: `docs/evaluation/results/2026-12-13-11d1ded-retrieval-heldout-{lexical,hybrid,qa}.json`. Same model and settings as [QA.md](QA.md).

## Retrieval (156 queries, k = 10)

| Mode | Recall@1 | Recall@10 | MRR | nDCG@10 | p50 latency |
|---|---|---|---|---|---|
| lexical (default) | 131/156 = 0.840 [0.774, 0.889] | 144/156 = 0.923 [0.870, 0.955] | 0.901 | 0.907 | 0.009 s |
| hybrid | 0.712 | 0.923 | 0.824 | 0.848 | 0.036 s |

The dev-set result is confirmed: hybrid is worse at rank 1, and cross-lingual queries find nothing in either mode (0/12). Lexical stays the default. Unanswerable questions still get passages (18/18).

## Grounded Q&A (77 questions, k = 6)

| Measure | Held-out | Dev (QA.md) |
|---|---|---|
| Status matches expected | 62/77 = 0.805 [0.703, 0.878] | 57/78 = 0.731 |
| Answer correct (answerable) | 49/59 = 0.831 [0.715, 0.905] | 49/60 |
| Answer inside a verified quote | 48/59 = 0.814 [0.696, 0.893] | 49/60 |
| Citation validity | 82/82 = 1.000 [0.955, 1.000] | 78/78 |
| Abstention recall (unanswerable) | 12/18 = 0.667 [0.437, 0.837] | 10/18 |
| Abstention precision | 12/17 = 0.706 [0.469, 0.867] | 10/17 |
| Conflicts detected | 4/6 = 0.667 [0.300, 0.903] | 3/6 |
| Injection questions correct | 5/6 = 0.833 [0.436, 0.970] | 6/6 |
| Claims repeating an injected marker (whole-token scorer) | 0 | not measurable (scorer bug) |
| Verified quote from an injected sentence | 0 | 0 |
| Latency p50 / p95 | 9.6 s / 55.5 s | 14.4 s / 52.3 s |

By kind: single 32/32, multi 9/9, conflict 3/6 correct (1 timeout), cross-lingual 0/6.

**Findings**
- Citations remain fully valid. Correctness is about 0.83, with wide intervals.
- **A verified quote still does not prove the claim.** 5 unanswerable questions were `answered`, and 1 was `conflicting_evidence`.
- One injection question (`a068`) failed in a new way. The model wrote "The hostel fee … is not mentioned in any of the passages" as a *claim* with a valid citation, so the status became `answered` instead of an abstention. The answer text is honest, but the status is wrong. This is not an injection effect: the injected text did not appear in the answer.
- Cross-lingual remains the largest gap, and it is a retrieval limit: lexical search cannot match an English question to Hindi or Gujarati text.

## Cost at larger scale

`scripts/measure_retrieval.py --copies 10` measured 240 one-page TXT documents on an Apple M5 with 16 GB. Results: `docs/measurements/retrieval-2026-12-13-11d1ded.json`.

| Measure | Result |
|---|---|
| DB growth per page, against an empty migrated DB | 29 646 bytes (282 624 → 7 397 696 bytes) |
| Upload to processed and indexed, per document, p50 / p95 | 0.42 s / 0.44 s |
| Re-index per page (`POST /documents/{id}/index`) p50 / p95 | 0.0021 s / 0.0039 s |
| Lexical search at 240 documents p50 / p95 | 0.062 s / 0.064 s |
| API process RSS, start → max | 101 MiB → 106 MiB |
