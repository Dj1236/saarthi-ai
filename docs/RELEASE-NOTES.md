# Release notes: v1.0.0 candidate (not tagged)

**State on 2026-12-13:** `main` at the M8 docs merge. The tag `v1.0.0` has **not** been created. It is created locally only when every gate below is met, and it is pushed only with the owner's explicit approval.

## Open gates

| Gate | State |
|---|---|
| Licence | **Owner decision needed.** The repository has no licence, so it is "all rights reserved" by default. Options compatible with the dependency inventory (no AGPL, per the M1 constraint): MIT or Apache-2.0 (permissive; Apache adds a patent grant), or keep it unlicensed and private |
| Accessibility (AC-7.5) | PARTIAL: axe and keyboard tests pass; no screen-reader pass. Either a real screen-reader check, or an explicit owner decision to release with this limit recorded |
| Offline run (NFR-2) | Not re-verified for M5–M6 with networking disabled. The code makes no outbound call except to loopback Ollama (SECURITY T23) |
| CI | GitHub Actions blocked by billing; every second-half PR merged on `scripts/local_ci.sh` (fresh clone, 5 jobs) |

## What is in it

- **M1–M4 (first half):** ingestion, parsing and OCR, normalisation and language, entities, schema extraction with evidence, review UI. See [M4-ACCEPTANCE.md](acceptance/M4-ACCEPTANCE.md).
- **M5:** chunk index (`saarthi-chunk/1`), FTS5 lexical search, optional hybrid (`qwen3-embedding:0.6b`, RRF), stale-index detection, permanent deletion, Search UI. See [M5-ACCEPTANCE.md](acceptance/M5-ACCEPTANCE.md).
- **M6:** grounded Q&A with code-validated citations, abstention, conflict reporting, Ask UI. See [M6-ACCEPTANCE.md](acceptance/M6-ACCEPTANCE.md).
- **M7:** held-out evaluation with Wilson intervals, SECURITY T25–T28, reliability matrix, cost at scale, accessibility report. See [M7-ACCEPTANCE.md](acceptance/M7-ACCEPTANCE.md).

## Known limitations (carry into any release text)

- All evaluation data is synthetic and unreviewed. Held-out Q&A answer correctness is 49/59, with a 95% interval of [0.715, 0.905].
- A verified citation proves the quote exists, not that the claim follows from it. The model answered some unanswerable questions with real but irrelevant quotes.
- Cross-lingual retrieval and Q&A (an English question about Hindi or Gujarati text) score 0.
- A single local user; no authentication; not deployed.

## Models (all local, approved)

| Model | Use | Size |
|---|---|---|
| `qwen3:4b-instruct-2507-q4_K_M` (digest `0edcdef3…`) | optional extraction suggestions, Q&A | 2.5 GB |
| `qwen3-embedding:0.6b` (digest `ac6da0df…`) | optional hybrid search | 639 MB |
| Tesseract `eng+hin+guj` | OCR | system package |
