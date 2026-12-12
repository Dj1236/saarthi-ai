# Second-half audit (read-only, 2026-12-12)

**Purpose:** record the real state of the repository before any second-half (M5–M8) work. Nothing in the application was changed to produce this file.

**Method:** everything below was inspected directly in this session: git state, docs, source tree sizes, models, migrations, config, routes, installed tools and models, and the test gates (run locally). Where something was **not** inspected or run, it says so.

## 1. Actual current state

| Item | Finding | How checked |
|---|---|---|
| Branch / tree | `main` at `55ed154`, equal to `origin/main`, clean working tree | `git status`, `git log` |
| Tag | `first-half-final` (annotated): "Saarthi AI first half (M1-M4) frozen. Not a v1 release." | `git tag -n1` |
| Remote | `Dj1236/saarthi-ai`, **PRIVATE** | `gh repo view` |
| Open PRs | none | `gh pr list` |
| Remote branches | 15 stale merged branches (`m3/*`, `m4/*`, `docs/m3-plan`, `docs/m4-plan`) | `git branch -a` |
| GitHub Actions | **still failing to start**: the last 3 runs (2026-12-10) ended in 4–5 s, consistent with the billing block recorded in M4-ACCEPTANCE §1 | `gh run list` |
| Untracked folder | `video-learning/` (a first-half learning-video project, excluded through `.git/info/exclude`, not in git). A separate product film lives outside the repo in `~/projects/saarthi-ai-video/` | `ls`, `.git/info/exclude` |
| Machine | Apple M5, 16 GiB RAM, 196 GiB free disk, macOS (Darwin 27.2.0) | `sysctl`, `df` |

### Scope rules in force today
- `docs/SPEC.md` §3.2: RAG, embeddings, vector store, hybrid search, grounded Q&A, citation verification, agents and the V1 release are "designed for, NOT built now".
- `CLAUDE.md` hard rule: "First-half scope only. Do not build RAG, vector search, Q&A or agents."
- **Consequence:** M5 and M6 cannot start until the owner explicitly lifts this rule. The plan's first PR (5.0) would amend `CLAUDE.md` and SPEC §3 only after that approval.

## 2. Verified completed features (M1–M4)

Code size: 8 176 lines of Python in `backend/app` (74 source files), 36 files in `backend/tests`, 6 frontend feature folders.

| Milestone | Built | Evidence on record |
|---|---|---|
| M1 foundation | FastAPI app, config/`Limits`, JSON logs with request ID, error envelope, `/api/health`, `/api/stats`, SQLite + Alembic with startup head check, React/Vite shell, CI workflow, setup script, licence policy | M2-ACCEPTANCE, M4-ACCEPTANCE §6 |
| M2 ingestion and parsing | Streaming upload with size cap, SHA-256, content sniffing, duplicate handling, versions, content-addressed store, DB queue + worker thread + spawn child with timeout/retry/cancel/restart recovery, TXT/DOCX/PDF/image parsers, Tesseract CLI OCR (eng/hin/guj), previews, orphan reconciliation | `docs/acceptance/M2-ACCEPTANCE.md` |
| M3 multilingual | Script-aware normaliser (ZWJ/ZWNJ kept), header/footer tagging, script profiler + py3langid (en/hi/gu/mr/ne), block/page/document distributions, `und` abstention | `docs/acceptance/M3-ACCEPTANCE.md` |
| M4 extraction and UI | Schema definitions + compiler, rule-based extraction with grounded evidence, statuses, entities with checksums and masking, optional loopback-only Ollama provider, library/upload/detail/extraction/schema UI, extraction evaluation | `docs/acceptance/M4-ACCEPTANCE.md` |

API routes present (from `backend/app/api/*.py`): health, stats, documents (upload, list, get, versions, runs, file), runs (get, cancel, reprocess, pages, page, page image, entities), extractions (start, list, get, review PATCH), extraction-schemas (list, create, get).

Database tables (`backend/app/db/models.py`, 5 migrations): `documents`, `document_versions`, `processing_runs`, `pages`, `blocks`, `entities`, `extraction_schemas`, `extraction_runs`, `extracted_fields`. All foreign keys are `ON DELETE RESTRICT`.

### M4 evaluation numbers (verified against M4-ACCEPTANCE §4 and `docs/evaluation/EXTRACTION.md`)
SYNTHETIC, NOT REVIEWED, PRELIMINARY. Dataset SHA-256 `ed447e27…5e5e`, 52 documents, 353 field truths (317 positives, 36 negatives).

| | Rule-based final | Ollama `qwen3:4b-instruct-2507-q4_K_M` (one run) |
|---|---|---|
| Precision | 299/309 | 96/96 |
| Recall | 299/317 | 96/317 (30.3%) |
| Negatives kept out of `extracted` | 36/36 | 36/36 |
| Median / p95 extraction (s) | 0.09 / 0.10 | 12.4 / 19.1 |

These stay labelled as historical M4 results. New second-half results will be reported separately.

## 3. Incomplete or partial requirements (inherited)

| Item | Status | Source |
|---|---|---|
| AC-1.5 CI gates | PARTIAL: PRs #35–#37 merged on local gates; Actions still cannot start jobs | M4-ACCEPTANCE §6, `gh run list` |
| AC-4.8 inferred language | PARTIAL: form set 4/12 correct, 2 wrong (Hindi forms → `mr`) | M4-ACCEPTANCE §2 |
| AC-4.10 / NFR-3 resources | PARTIAL: not re-run on Linux under enforced `RLIMIT_AS` for M4 code | M4-ACCEPTANCE §2, §5 |
| NFR-2 offline | PARTIAL: no whole-pipeline test with networking disabled | M4-ACCEPTANCE §5 |
| NFR-10 accessibility | PARTIAL: axe only; no manual keyboard or screen-reader walkthrough | M4-ACCEPTANCE §5 |
| Human review | NONE: evaluation truths, PRs and UI accessibility were never reviewed by a person | M4-ACCEPTANCE §6 |
| Extraction-run cancellation | Not built (open item from M4) | project memory, M4 notes |
| Document deletion | **Not built.** No `DELETE` route exists, and every FK is `RESTRICT`. M5–M8 require deletion and index cleanup | route list, `models.py` |

## 4. Technical debt found

1. **Doc/code drift on schema limits.** `docs/LIMITS.md` says schemas allow 200 fields and depth 4 (`Limits.max_schema_fields/depth/bytes` in `config.py`). The code enforces `MAX_FIELDS = 100` and `MAX_DEPTH = 3` hardcoded in `app/extraction/schema.py`. The three `Limits` fields are never read anywhere in `app/`. SECURITY.md T24 matches the code, LIMITS.md does not.
2. `shortcut:` notes left in code (`grep shortcut:`):
   - `extraction/ollama.py:25`: documents over 30 000 characters are cut before the model sees them.
   - `extraction/engine.py:185`: a value on the line after its label is not read.
   - `services/extractions.py:143`: no queue-size limit for extraction runs.
   - `extraction/schema.py:43`: `number` is a binary float.
3. `docs/IMPLEMENTATION-PLAN.md`, `SECURITY.md` and `EVALUATION-PLAN.md` still carry "DRAFT — awaiting review" status lines although the work is built.
4. 15 merged remote branches were never deleted.
5. The known gap from ARCHITECTURE §4b: garbled native PDF blocks are stored next to their OCR replacements. **This matters for retrieval**: indexing both would duplicate passages and index garbage text.

## 5. Architecture constraints for the second half

- Modular monolith: one FastAPI process, one SQLite file (WAL, one writer), one worker thread, spawn children for risky work. No broker.
- The parent never parses untrusted files; children never open the database.
- `blocks` are the unit of provenance: stable ID, page, `normalized_text`, char spans, language, `extraction_method`. Processing runs are immutable; "latest" = highest `run_number` with `completed`/`partially_completed`.
- `extraction/ground.py` already maps a quote to an exact `normalized_text` span in compare form. It is the natural citation-verification primitive.
- Ollama access: `extraction/ollama.py`, stdlib `urllib`, loopback-only URL enforced at startup, proxy env ignored, redirects refused, only the approved model accepted.
- Local tools available: SQLite 3.53.1 with **FTS5** (`unicode61` and `trigram` tokenizers both work; a Devanagari word match was checked), `enable_load_extension` available, numpy 2.5.5 already a dependency.
- **No embedding model or embedding library is installed for the project.** `sqlite_vec`, `sentence_transformers`, `torch`, `onnxruntime`, `fastembed` and `rank_bm25` all fail to import in the backend venv. Ollama 0.40.16 has only generative models: `qwen3:4b-instruct-2507-q4_K_M`, `qwen3:4b`, `qwen3:8b`, `qwen2.5:1.5b`. Outside the project, `~/.cache/chroma/onnx_models/all-MiniLM-L6-v2` (166 MiB with its archive) exists; it is English-only and would need `onnxruntime` and a tokenizer added to the project.
- FFmpeg (`/opt/homebrew/bin/ffmpeg`), Tesseract and Node 26.5.0 are installed.

## 6. Test baseline (this session, on `55ed154`, macOS arm64)

| Gate | Result |
|---|---|
| `uv run ruff check .` | All checks passed |
| `uv run mypy app` | Success: no issues found in 74 source files |
| `uv run pytest` | 750 passed, 2 skipped (opt-in Ollama test; `RLIMIT_AS` test on macOS) in 111.6 s |
| `npm run lint` | passed |
| `npm run typecheck` | passed |
| `npm test` (Vitest) | 7 files, 26 tests passed |
| `npm run build` | built |
| Playwright e2e | **not run in this audit** (needs the real backend running; last recorded green: local gate for #37) |
| `measure_rss.py`, `measure_detector.py`, `pip-audit`, `npm audit`, licences | **not run in this audit** |
| GitHub Actions | cannot start jobs (billing) |

## 7. Existing limitations (carried forward, see `docs/LIMITS.md`, `SECURITY.md`, `docs/evaluation/*`)

- All evaluation data is synthetic and unreviewed.
- `RLIMIT_AS` is not enforced on macOS; memory caps only apply on Linux.
- No authentication; localhost only.
- Hindi/Gujarati native PDF text layers and OCR still garble some names.
- Bhojpuri/Maithili can be labelled `hi`; some Hindi forms are labelled `mr`.
- Prompt injection is not solved in general; text in field syntax can make a field `ambiguous`.
- Checksums are format checks only, never identity verification.

## 8. Risks to the first-half implementation from M5–M8

| Risk | Why | Mitigation in the plan |
|---|---|---|
| Deletion breaks provenance invariants | Every FK is `RESTRICT`; runs and objects are shared by versions | Deletion is one service, one transaction, ordered child-first; object removal after commit; reconciliation already handles orphans |
| Indexing adds write load on the single SQLite writer | Uploads and run persistence hold the write lock | Index in the worker, short transactions, measured under the soak test |
| Index drift after reprocessing | A new run replaces "latest" | Index rows carry `processing_run_id` and an index version; stale chunks are excluded, never silently used |
| Garbled + OCR blocks both indexed | ARCHITECTURE §4b gap | Chunker uses only one text source per page (rule written and tested before indexing) |
| Q&A model output treated as fact | LLM fluency | Claim-level citation validation with `ground.py`; unsupported claims are dropped or flagged, never shown as verified |
| New dependencies blow the 150 MB / 300 MiB limits | Embedding stacks pull torch | No new Python ML dependency without approval; embeddings via the existing Ollama HTTP path if approved |
| CI cannot run | Billing | Local gates (`scripts/local_ci.sh`) need the owner's approval again for the second half |
| First-half tests change | Shared code (ground.py, worker) | First-half tests must pass unchanged in every PR |
