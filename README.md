# Saarthi AI

A local-first platform for multilingual document intelligence. It turns PDF, DOCX, TXT, PNG and JPEG documents in English, Hindi and Gujarati into structured, validated data. Every extracted value links back to the page, block and exact text span it came from.

> **Status:** first half (M1–M4) complete and frozen at the tag `first-half-final`. It is not a v1 release. Evaluations are on SYNTHETIC, unreviewed data. See [`docs/acceptance/M4-ACCEPTANCE.md`](docs/acceptance/M4-ACCEPTANCE.md) and [`docs/portfolio/PROJECT-SUMMARY.md`](docs/portfolio/PROJECT-SUMMARY.md). The second half (SPEC §3.2) is not started and needs its own approved plan.

## What it does (first-half scope)
- Safe ingestion: content-sniffed type checks, size and bomb limits, SHA-256 dedupe, versioning.
- Parsing with page-level provenance; Tesseract OCR for scans and images.
- Script-safe normalisation that keeps both original and normalised text.
- Per-block language detection with confidence and mixed-language shares.
- Schema-driven extraction with explicit statuses (`extracted`, `missing`, `ambiguous`, `needs_review`, `invalid`, …) and verified evidence.
- A React UI for inspecting pages, text, entities and extracted fields.

It does **not** do Q&A or retrieval yet. Those are planned for the second half.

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
