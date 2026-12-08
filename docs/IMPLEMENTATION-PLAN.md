# Implementation Plan (First Half)

Status: **DRAFT — awaiting review**.

Workflow: one feature branch per PR, small diffs, and tests in the same PR as the code. A PR merges only after it passes locally and CI is green. Every PR description contains Purpose · Scope · Summary · Tests run · Risks · Acceptance criteria.

## 0. Prerequisites needing approval
| Item | Action | Size / cost |
|---|---|---|
| Tesseract | `brew install tesseract` | ~40 MB, Apache-2.0, ₹0 |
| Hindi + Gujarati OCR data | Download `hin.traineddata`, `guj.traineddata` from `tesseract-ocr/tessdata_fast` into `var/tessdata/` (script: `scripts/fetch_tessdata.sh`, with checksum pinning) | ~5 MB, Apache-2.0 |
| GitHub remote | `gh repo create` (public is recommended: unlimited free Actions minutes; private allows 2 000 min/month free) | ₹0 |
| Ollama model | **None.** Use the already-present `qwen3:4b-instruct-2507-q4_K_M` | 0 |
| Playwright Chromium | `npx playwright install chromium`, used for e2e tests and for generating shaped Indic PDF fixtures from HTML | ~150 MB |

## Milestone 1: Engineering foundation
| PR | Content |
|---|---|
| 1.1 | Docs (this set), README, CLAUDE.md, `.gitignore`, `.editorconfig` |
| 1.2 | Backend skeleton: uv project, config, JSON logging with request ID, error envelope, `/api/health`, ruff + mypy + pytest |
| 1.3 | DB: SQLAlchemy models for all §5.1 tables, initial Alembic migration, up/down test, startup head check |
| 1.4 | Frontend skeleton: Vite + React + TS, router, API client with generated types, layout, dashboard shell reading `/health` + `/stats`, eslint + vitest |
| 1.5 | CI: backend, frontend and audit jobs; `scripts/setup.sh` |

**Exit:** AC-1.1 to AC-1.5.

**As delivered:** PR 1.1 = initial commit `88fd64e`; #1 = 1.2; #2 = 1.3; #3 = 1.4; #4 = 1.5. Deviation from the plan: each PR added its own CI job, so every PR was CI-gated from the start. PR 1.5 added the licence policy job and a fresh-checkout setup job.

## Milestone 2: Ingestion and parsing

**Superseded in detail by [M2-PLAN.md](M2-PLAN.md)** (approved 2026-12-06): PRs 2.1–2.7, decisions D1–D6, and the OCR evaluation moved into M2. The table below is the original outline.
| PR | Content |
|---|---|
| 2.1 | Ingestion: streaming upload, limits, sha256, sniffing, extension check, object store, duplicate logic, `POST/GET /documents`, versions; security tests T1–T5, T7 |
| 2.2 | Orchestration: state machine, DB queue, worker thread, child-process runner with timeout/retry/cancel/restart recovery; `runs` endpoints |
| 2.3 | Canonical models + TXT and DOCX parsers + pages/blocks persistence and endpoints |
| 2.4 | PDF parser: blocks, tables, metadata, needs-OCR detection, native-text quality heuristic, encrypted/malformed handling, page images |
| 2.5 | OCR: `OcrEngine`, Tesseract adapter, unavailable state, image parser, scanned-PDF routing, partial-run semantics |

**Exit:** AC-2.1 to AC-2.6.

## Milestone 3: Multilingual understanding
| PR | Content |
|---|---|
| 3.1 | Normalisation (script-aware rules, header/footer tagging) + Hypothesis property tests |
| 3.2 | Script profiler + language detection (block, page and document distributions); detector and PR sequence superseded by [M3-PLAN.md](M3-PLAN.md) |
| 3.3 | Multilingual fixture generator (`scripts/gen_fixtures.py`: HTML → PDF via Playwright, DOCX via python-docx, scanned variants via rasterise + noise) and EN/HI/GU/mixed test suite |
| 3.4 | Re-processing and versioning endpoints and tests; `content_hash` similarity flag |

**Exit:** AC-3.1 to AC-3.4.

## Milestone 4: Extraction and UI
| PR | Content |
|---|---|
| 4.1 | Schema definition model, validation, compiler, schema endpoints, seeded example schemas (invoice, letter, form) |
| 4.2 | Rule-based provider, typed coercion, grounding, statuses, extraction jobs + endpoints, review PATCH |
| 4.3 | Entity extractors + checksums + masking + log-redaction test |
| 4.4 | Ollama provider (optional, off by default; tests use a fake transport, plus one opt-in local test) |
| 4.5 | UI: upload, library, document detail (page image + block overlay, original/normalised, history) |
| 4.6 | UI: extraction workspace, schema editor, Playwright e2e + axe |
| 4.7 | Evaluation dataset, ground truth, `run_eval.py`, `docs/evaluation/*`, first real results |
| 4.8 | Hardening pass, known-limitations doc, handover report |

**Exit:** AC-4.1 to AC-4.7 + the first-half Definition of Done.

## Second-half roadmap (not started in this phase)
1. Chunking over persisted blocks (language-aware, size-bounded, block-ID provenance).
2. Local embeddings (multilingual-e5-small or similar, after a hardware check) + sqlite-vec.
3. FTS5 lexical index + hybrid ranking (RRF).
4. Grounded Q&A with the local LLM; answers must cite block spans; the existing `Grounder` verifies every quote.
5. Citation-verification engine and abstention ("not in the documents").
6. Retrieval + QA evaluation (recall@k, faithfulness) added to `run_eval.py`.
7. Optional ML NER (IndicNER) behind the provider interface, gated on resource checks.
8. Benchmark dashboard page; packaging and release of V1.
