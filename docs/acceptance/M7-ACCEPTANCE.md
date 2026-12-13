# M7 acceptance record (2026-12-13)

**Scope:** held-out evaluation with confidence intervals, security additions, reliability matrix, performance and accessibility reports ([SECOND_HALF_PLAN.md](../SECOND_HALF_PLAN.md) M7). The data is SYNTHETIC and NOT REVIEWED. The gate is `scripts/local_ci.sh`.

| AC | Status | Evidence |
|---|---|---|
| AC-7.1 held-out report with CIs | PASS, with a caveat | [HELDOUT.md](../evaluation/HELDOUT.md): generated after the M5/M6 code freeze and never used for tuning; Wilson 95% intervals (`scripts/eval/wilson.py`, self-checked against Newcombe 1998). **Caveat:** values are held out, but template wording is shared with the dev set (19/73 questions, 51/156 queries) |
| AC-7.2 threat model + tests | PASS | SECURITY.md T25 (Q&A injection, citation spoofing), T26 (deletion races), T27 (query and question size limits), T28 (cross-document leakage and masking), each tied to named tests |
| AC-7.3 reliability matrix passes or is documented | PASS | [RELIABILITY.md](../RELIABILITY.md). New this milestone: disk full while staging is now `507 storage_full` with no residue; indexing failure rolls back the whole run; a question interrupted by a restart is failed. The items not automated (power loss, real full volume, one unexplained OCR test flake) are documented there |
| AC-7.4 performance report | PASS | HELDOUT.md "Cost at larger scale" (240 documents: DB growth 29.6 KB per page against an empty DB, re-index 2 ms per page, search p50 62 ms, API RSS 106 MiB); Q&A latency p50 9.6 s / p95 55.5 s. This closes the AC-5.8 gaps |
| AC-7.5 accessibility report | PARTIAL | [ACCESSIBILITY.md](../ACCESSIBILITY.md): axe on every page, keyboard-only e2e. **No screen-reader pass** (it could not be done honestly) |
| AC-7.6 updated LIMITS | PASS | LIMITS.md schema row now matches `extraction/schema.py`; the unused `Limits.max_schema_*` settings were removed (audit item); M6 question limits |

**Held-out headline:** lexical Recall@10 0.923 [0.870, 0.955]; Q&A answer correct 49/59 = 0.831 [0.715, 0.905]; citation validity 82/82; abstention recall 12/18. Cross-lingual retrieval and Q&A are 0 on both sets.
