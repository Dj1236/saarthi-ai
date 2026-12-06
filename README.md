# Saarthi AI

A local-first platform for multilingual document intelligence. It turns PDF, DOCX, TXT, PNG and JPEG documents in English, Hindi and Gujarati into structured, validated data. Every extracted value links back to the page, block and exact text span it came from.

> **Status:** specification phase. No application code exists yet. See [`docs/SPEC.md`](docs/SPEC.md).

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

## Setup
Added in Milestone 1 (`scripts/setup.sh`).
