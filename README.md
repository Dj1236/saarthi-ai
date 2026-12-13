# Saarthi AI

A local-first platform for multilingual document intelligence. It turns PDF, DOCX, TXT, PNG and JPEG documents in English, Hindi and Gujarati into structured, validated data. Every extracted value links back to the page, block and exact text span it came from.

> **Status:** v1.0.0 (M1–M8; first half frozen at `first-half-final`, second half merged in PRs #38–#46). Licensed MIT OR Apache-2.0 (from the commit after the tag; see below). Known limit: no screen-reader pass (axe and keyboard tests pass). See [RELEASE-NOTES.md](docs/RELEASE-NOTES.md). Every evaluation is on SYNTHETIC, unreviewed data.

## What it does
- Safe ingestion: content-sniffed type checks, size and bomb limits, SHA-256 dedupe, versioning.
- Parsing with page-level provenance; Tesseract OCR for scans and images.
- Script-safe normalisation that keeps both original and normalised text.
- Per-block language detection with confidence and mixed-language shares.
- Schema-driven extraction with explicit statuses (`extracted`, `missing`, `ambiguous`, `needs_review`, `invalid`, …) and verified evidence.
- Passage search over indexed documents: SQLite FTS5 keyword search (default), optional local-embedding hybrid search.
- Grounded Q&A: a local model proposes claims, and code keeps only citations whose quote is found in the cited passage's real text. It abstains when nothing supports an answer.
- Permanent document deletion, including index and Q&A rows.
- A React UI: library, document detail with pages, entities and search-index status, extraction review, schemas, Search and Ask.

## Constraints
₹0 budget, offline, CPU-only. No paid APIs. Optional local LLM through Ollama.

## Docs
| Doc | Content |
|---|---|
| [SPEC](docs/SPEC.md) | Environment audit, requirements, data model, API, acceptance criteria |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Design, technology choices, second-half integration points |
| [SECURITY](docs/SECURITY.md) | Threat model and controls |
| [IMPLEMENTATION-PLAN](docs/IMPLEMENTATION-PLAN.md) | Milestones and PRs |
| [EVALUATION-PLAN](docs/EVALUATION-PLAN.md) | Dataset and metric definitions |
| [LIMITS](docs/LIMITS.md) | Resource limits and memory budget |
| [Evaluation](docs/evaluation/) | RETRIEVAL, QA, HELDOUT (with Wilson intervals) and the first-half reports |
| [RELIABILITY](docs/RELIABILITY.md) · [ACCESSIBILITY](docs/ACCESSIBILITY.md) | Failure matrix; what was and was not checked |
| [Acceptance records](docs/acceptance/) | M2–M7, PASS / PARTIAL per criterion |
| [RELEASE-NOTES](docs/RELEASE-NOTES.md) | v1.0.0 candidate and open gates |
| [DEPENDENCIES](docs/DEPENDENCIES.md) · [THIRD-PARTY-ASSETS](docs/THIRD-PARTY-ASSETS.md) | Licence inventory (generated) and non-package assets |

## Setup
Prerequisites:
- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 if needed.
- Node.js 24 or newer.
- Optional: Tesseract with Hindi and Gujarati data (macOS: `brew install tesseract tesseract-lang`).

```sh
scripts/setup.sh                  # locked installs + DB migrations
scripts/setup.sh --with-browsers  # also Playwright Chromium, for e2e tests
scripts/dev.sh                    # API on 127.0.0.1:8000, UI on http://127.0.0.1:5173
```

Without Tesseract, the app still runs, and `/api/health` reports OCR as `unavailable`.

## Checks
```sh
cd backend  && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov
cd frontend && npm run lint && npm run typecheck && npm test && npm run build && npm run test:e2e
uv run --project backend python scripts/licenses.py --check   # licence policy
```

## Security note
V1 has no authentication. It binds to localhost and rejects requests whose `Host` header is not localhost. Do not expose it on a network (see [SECURITY](docs/SECURITY.md)).

## Licence

Licensed under either of [Apache License, Version 2.0](LICENSE-APACHE) or [MIT licence](LICENSE-MIT), at your option. The licence was added after the `v1.0.0` tag, which is not moved; it applies to the repository from the commit that added these files. Third-party dependencies keep their own licences ([DEPENDENCIES](docs/DEPENDENCIES.md)).
