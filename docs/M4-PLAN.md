# Milestone 4 Plan: Structured Extraction and Initial Product UI

Status: **APPROVED 2026-12-09, with conditions.** Decisions Q-1 to Q-5 and the owner's safeguards are recorded in §15. No M4 application code exists yet. Implementation starts after PR 4.0 is merged.

M4 is the last milestone of the first half (SPEC §3.1). It does not add a milestone after itself, and it builds none of SPEC §3.2: no RAG, embeddings, vector store, hybrid retrieval, Q&A, chat, answer-citation verification, auth, cloud or SaaS.

---

## 1. Objective and boundaries

**Objective.** Run one supported document end to end on a local machine at ₹0, with these steps:
1. Upload it, then process it with the existing M2 and M3 pipeline.
2. Extract entities and schema-defined fields, each tied to a block, a page and a character span.
3. Show every value next to its evidence and its honest status, and let the operator accept or reject it.

**In scope (approved in SPEC):**
- FR-EXT-1 to FR-EXT-8 and FR-ENT-1 to FR-ENT-4.
- The `extracting_entities` stage of FR-JOB-1, and the extraction-run states.
- The extraction, entity and schema endpoints of SPEC §6, plus Ollama reachability in `/health`.
- FR-UI-1 to FR-UI-7 and NFR-10 (axe).
- The extraction evaluation (EVALUATION-PLAN.md) and AC-4.1 to AC-4.7.
- **New and bounded:** a page- and document-level *inferred* language (§8). It fixes M3 defect 1 without touching block labels or M3 thresholds.

**Out of scope:**
- Value correction. SPEC §3.3 limits V1 review to accept and reject.
- ML NER (FR-ENT-4) and translation.
- New OCR languages or new models, and any model download.
- GPU work.
- Reopening M1 to M3, except for regressions.

---

## 2. Baseline (verified 2026-12-09)

| Item | Finding |
|---|---|
| `main` | `51cb2de4a0c45232ce051f941ffaea1d65f8520b`, equal to `origin/main` |
| Tree | Clean. This plan sits on branch `docs/m4-plan` |
| Open PRs | None |
| Remote branches | 7 stale merged M3 branches (`docs/m3-plan`, `m3/3.1` to `m3/3.6`); they are harmless |
| CI on `main` | Run 48332455974 succeeded: backend, frontend, e2e, licences and fresh-setup |
| Local backend suite | 516 passed, 1 skipped (Linux-only `RLIMIT_AS`), in 89 s on this branch |
| Ollama | 0.40.16 with `qwen3:4b-instruct-2507-q4_K_M` already pulled, so no download is needed |

**Implemented and tested:**
- Ingestion, sniffing, dedup and versions.
- The job queue, the worker thread and the timed child process (`RLIMIT_AS` 2 GiB on Linux).
- PDF, DOCX, TXT and image parsers, plus Tesseract OCR for eng, hin and guj.
- Normalisation, including `compare_form()`, which is built but has no user yet.
- Script and language detection.
- 14 API routes and the generated `schema.d.ts`.
- The dashboard UI and one Playwright spec, which runs against the real backend.

**Documented but not built:**
- Entities, extraction, schemas and the Ollama provider.
- Every UI view except the dashboard.
- axe checks and the extraction evaluation.

**Already present and unused:**
- Tables: `entities`, `extraction_schemas`, `extraction_runs` and `extracted_fields`, all in the initial migration.
- CHECKs: `extracted_has_evidence`, `invalid_has_no_value`, `evidence_span_valid` and `conf_unit`.
- Enums: `ExtractionRunStatus`, `ValidationStatus`, `FieldStatus`, `ReviewStatus` and `RunStatus.EXTRACTING_ENTITIES`.

So M4 needs **one** small migration (§11), not a schema build-out.

**Repository gaps found:**
- SPEC §9 cites "the 20-point list from the brief" as the first-half Definition of Done, but that list is not in the repository. Q-5 replaces it with the mapping in §18.
- IMPLEMENTATION-PLAN.md and EVALUATION-PLAN.md are still headed "DRAFT". This plan supersedes their M4 sections once approved, the same way M2-PLAN and M3-PLAN did.

---

## 3. Components to reuse (not rewrite)

| Need | Reuse |
|---|---|
| Timed, memory-capped execution | `orchestration/runner.run_child` and `child_main(pipeline=<dotted path>)`, which already resolves any pipeline function |
| Job claiming and recovery | `orchestration/queue` (claim, recover) and the `Worker` loop; extended with a second job kind |
| Stage progress | `Worker._progress` and `_before`, the forward-only progress used for M3 stages |
| Evidence comparison | `normalization.text.compare_form` (FR-NORM-5) |
| Language facts | `detect.BlockLanguage` (letters, assigned, skipped), `shares`, `label` and the M3 constants |
| Persistence pattern | `services/runs.persist_result`, `_check_analysis` and the CHECK-constraint style with `json_extract` |
| API pattern | Thin routes, the error envelope, the Pydantic `*Out` models and `gen:api` type generation |
| Fixture generation | `scripts/fixtures/ocr_fixtures.mjs`, which renders HTML to PDF with Playwright and Noto fonts |
| Evaluation pattern | `scripts/eval/` (generator, runner, `--e2e`, results JSON with dataset SHA-256, REVIEW.md) |
| Acceptance pattern | `scripts/acceptance/m3_functional.py` and `measure_rss.py --check` |
| UI | `QueryState`, the react-query client, `Layout`, and the Playwright `webServer` real-backend setup |

---

## 4. Missing work (exact)

1. The schema definition model, validator, compiler and endpoints, plus three seeded schemas: invoice, letter and form.
2. Entity extractors with checksums and masking, as a pipeline stage.
3. The extraction engine:
   - candidate finding, the rule-based provider and typed coercion
   - Pydantic validation, the grounder and the status logic
   - extraction jobs, endpoints and the review PATCH
4. The optional Ollama provider and the `/health` reachability field.
5. The inferred page and document language: storage, API and filter.
6. The UI:
   - upload and library
   - document detail, with page image, block overlay, history, entities, reprocess and cancel
   - the extraction workspace and the schema editor
   - Playwright workflows and axe
7. The extraction and entity evaluation, measurements, the M4 acceptance record, portfolio updates and the freeze.

---

## 5. Backend design

### 5.1 Entities (FR-ENT): a new pipeline stage
- New package `app/entities/`:
  - `patterns.py`: email, phone, date, money, URL, PAN, GSTIN, IFSC, Aadhaar-like, document number and organisation.
  - `checksums.py`: GSTIN mod-36 and Verhoeff.
- `pipeline.analyse` gains an `extracting_entities` step after language detection. It runs inside the existing child, so it is under the same timeout and `RLIMIT_AS`.
- Spans index into `normalized_text`.
- Regexes are fixed and linear (no nested quantifiers), and a 1 MiB-block test proves it (T22 style).
- `persist_result` writes entities with the real `block_id`. `components.entity_extractor = "saarthi-ent/1"`.
- **No entities** and **not computed** stay distinct. A run with no `entity_extractor` component reports `entities: null` in the API, and older runs get entities only by reprocessing. Entities are not backfilled.
- **Masking:**
  - Sensitive types are Aadhaar-like, PAN and phone.
  - For sensitive entities, `entities.text` and `entities.normalized_value` store **only the masked form**, so the DB keeps no second raw copy. The raw value already exists once, in the block's text, which M2 stores as the document's content.
  - `reveal=true` re-derives the raw value from `block.normalized_text[char_start:char_end]`. Without `reveal`, the API returns only the masked form.
  - Format and checksum checks (PAN format, GSTIN mod-36, Aadhaar-like Verhoeff, IFSC format) are described **only** as format and checksum validity, never as identity or authenticity verification. The API field is `checksum_valid`; it does not say `verified`, and neither does the UI or any document.
  - The logging filter and a log-capture test cover entity values (T13).

### 5.2 Schemas (FR-EXT-1, FR-EXT-2)
`app/extraction/schema.py` defines these Pydantic models:
- **`SchemaDefinition`:** `name`, `version` ≥ 1, `document_type`, `description` and `fields[]`.
- **`FieldDef`:**
  - `name`: a snake-case identifier
  - `type`: one of the 8 FR-EXT-1 types
  - `required` and `description`
  - `labels`: 1 to 20 phrases, each 1 to 100 characters, in any script
  - `pattern` (optional): at most 200 characters, compiled at creation time (T12)
  - `values` (for `enum`), `fields` (for `object`) and `items` (for `array`)

**Limits:** ≤ 100 fields in total, nesting depth ≤ 3, ≤ 200 array items extracted, and a definition of ≤ 64 KiB.

**Errors:** an invalid definition returns 422 `invalid_schema`, with `details.errors[] = {loc, msg}`, which gives the field-level errors that AC-4.1 requires.

**Compilation:** `compile(definition)` builds a model with `pydantic.create_model`. It is the **only** gate to `valid` (FR-EXT-2).

**Immutability:** schemas cannot be changed. There is no PUT; a new version is a new row, and a duplicate `(name, version)` returns 409.

**Seeds:**
- `invoice`: number, date, seller, GSTIN, buyer, `line_items[]{description, quantity, amount}`, total and currency enum.
- `letter`: date, reference number, sender organisation and subject.
- `form`: applicant name, date of birth, phone, address and an ID-type enum.

Labels are in English, Hindi and Gujarati. The seeds are loaded by a data migration, so the DB stays Alembic-owned.

### 5.3 Extraction engine (FR-EXT-3 to FR-EXT-7)
`app/extraction/` contains:

| Module | Job |
|---|---|
| `candidates.py` | Label anchors and table column labels → `RawCandidate{path, raw_text, block_id, start, end}` |
| `providers.py` | `ExtractionProvider` protocol, `RuleBasedProvider` and (PR 4.4) `OllamaProvider` |
| `coerce.py` | Typed parse: the 4 date forms and month names (EN, HI, GU); numbers with lakh and crore grouping; Indic digits converted for parsing only |
| `ground.py` | `Grounder.locate(quote, block) -> span or None`, which compares in `compare_form` with an offset map back to `normalized_text`. It returns only spans that really exist and never makes up a quote, offset, page or box |
| `status.py` | The FR-EXT-6 decision table |
| `run.py` | The child entry point |

- **Execution:**
  - `POST /runs/{rid}/extractions` creates a `queued` `extraction_run`. It returns 409 `run_not_ready` unless the processing run is `completed` or `partially_completed`.
  - The worker claims processing runs first, then extraction runs.
  - For an extraction run, the parent loads the run's blocks into the job spec. The child runs `app.extraction.run.extract` under the same timeout and `RLIMIT_AS`, with the user's regex running inside the child (T12). The child returns field results, and the parent persists them in one transaction.
  - States: `queued` → `extracting` → `validating_output` → `completed` | `failed`.
  - A timeout is retried once (FR-JOB-3). `provider_unavailable` and `invalid_schema` are not retried.
- **Statuses:** applied in this order, and unit-tested as a table.

  | Condition | Status | Stored |
  |---|---|---|
  | No candidate | `missing` | value null, no evidence |
  | ≥ 2 candidates with different coerced values | `ambiguous` | value null; all candidates with spans kept in `raw_output.candidates[path]` |
  | A candidate fails coercion or Pydantic validation | `invalid` | value null (DB CHECK), `raw_text` kept, `validation_errors` filled |
  | Grounded, but the evidence block's OCR confidence is < 0.60, or an LLM value has no locatable quote | `needs_review` | value kept; evidence null when ungrounded |
  | Object or array with some required children missing | `partially_extracted` | value with the children found |
  | Grounded, valid and unambiguous | `extracted` | value and evidence; DB CHECK `extracted_has_evidence` |

- **Run result:** `validation_status` is `valid` only when every required field is `extracted`. Otherwise it is `partial`, or `failed` on a processing error (FR-EXT-7).
- **Method and confidence:**
  - `method` is `rule:label`, `rule:table` or `llm:ollama/<model>` (FR-EXT-4).
  - The rule-based provider stores `confidence=null` (ARCHITECTURE §7).
  - LLM self-reported confidence is never stored.
- **Review:** `PATCH /extractions/{eid}/fields/{fid}` accepts `{review_status}` only and sets `reviewed_at`. Values cannot be edited.
  - `accepted` is refused with 409 `conflict` when the field has no evidence. An unverifiable value can be rejected, but never accepted.
- **Sensitive fields:** a field may be marked `sensitive: true` in the schema; the form seed's phone and ID number are. The API masks its `value`, `raw_text` and `evidence_text`, and the matching keys in `validated_output` and `raw_output`, unless `reveal=true`.
  - The DB keeps the value, because the validated output is the product of the run. It is never logged, put in an error, or written to an evaluation report.
- **Reliability tests:**
  - Extraction-run timeout with one retry.
  - Worker restart: `recover()` requeues a running extraction run once, then fails it.
  - Extraction on a `partially_completed` run.
  - Processing-run cancellation during the new `extracting_entities` stage.
- **Extraction-run cancellation is not added.** SPEC defines no `cancelled` state for extraction runs. These runs are short and bounded by the child timeout. Adding cancellation would need a new state, a new column and a new endpoint, so it stays out of scope (§15).

### 5.4 Ollama provider (FR-EXT-4; optional, off by default; Q-2)
- `SAARTHI_LLM_PROVIDER=off` is the default, with `SAARTHI_OLLAMA_URL` and `SAARTHI_OLLAMA_MODEL`.
- The URL host must be a loopback address, or config validation fails. This blocks SSRF and data egress.
- The call is an HTTP request from the child, with a timeout, using the stdlib `urllib.request`. `httpx2` is only a dev dependency, so this adds no runtime dependency.
- The prompt has a fixed system policy, the schema, and the document text inside `<document>` delimiters. Output is constrained with the JSON-schema `format`.
- Every returned value goes through the same coercion, validation and grounding as rule-based values. An ungrounded value becomes `needs_review` with `evidence=null` (FR-EXT-5, T11).
- `/health` adds `llm: {enabled, reachable, model}` and reports the truth.
- **Opt-in at two levels.** The server setting must enable the provider, and each request must name `provider: "ollama"`. The rule-based provider is always the default.
- **No external fallback.** If Ollama is unavailable, the run fails with `provider_unavailable`. It never falls back to another provider, and never quietly falls back to rule-based output under the LLM label.
- **Failure handling:** each failure has a deterministic code, and none is retried except a timeout.
  - Connection refused or model missing: `provider_unavailable`.
  - Timeout: `processing_timeout`, retried once.
  - Non-JSON or schema-violating output: `provider_output_invalid`.
  - A model error response: `provider_unavailable`.
- **Labelling.** Model values are labelled *model suggestion* in the API (`method` = `llm:ollama/<model>`) and in the UI, with a separate badge. They are never mixed into a rule-based run: each extraction run has exactly one provider.
- **Testing:**
  - CI uses a fake transport only.
  - One opt-in local test is marked `ollama` and is skipped unless `SAARTHI_TEST_OLLAMA=1`.
  - **Acceptance gate:** one genuine local run with `qwen3:4b-instruct-2507-q4_K_M` over the evaluation set, recorded with the model digest. It is required for M4 acceptance (AC-4.13).

---

## 6. Data model

There are no new tables. §2 lists the existing ones. The one migration (§11) adds:
- `pages.inferred_language` and `processing_runs.inferred_language`: `String(8)`, nullable, CHECK that the value is in {en, hi, gu, mr, ne, und}.
- `pages.language_inference` and `processing_runs.language_inference`: JSON `{rule, languages:[{code, share}], assigned_letters, denominator_letters, short_supported_letters, reason}`.
  - A CHECK requires both columns to be null or both present.
  - The share CHECKs reuse M3's `LANGUAGE_CHECKS` pattern.
- An index on `processing_runs(inferred_language)`, for the filter.
- A separate data migration, in PR 4.1, that inserts the 3 seed schemas. This makes PR 4.1 usable on its own.

`entities` and `extraction_*` keep their M1 shape. PR 4.3 adds two CHECKs to `extracted_fields`:
- `review_status != 'unreviewed'` exactly when `reviewed_at` is set.
- An `ambiguous` or `missing` field has a null value.

That is a second, tiny batch migration, kept in PR 4.3 so that each PR owns its schema change.

*As built (PR 4.3):* the same migration also makes `extracted_fields.value` nullable. M1 created it NOT NULL, which contradicted M1's own `invalid_has_no_value` CHECK and would have made `missing`, `ambiguous` and `invalid` rows impossible to store.

---

## 7. Provenance and validation

- **Evidence:** every `extracted` field and every entity points to `(block_id, page_number, start, end)` in `normalized_text`.
  - `evidence_text == block.normalized_text[start:end]` is asserted in the service before the insert.
  - Hypothesis checks it over the whole evaluation set (AC-4.2).
  - The DB CHECK backs it up.
- **Grounding:** the grounder never creates a span. A quote that cannot be located gives `evidence=null`, so the field cannot be `extracted`.
- **Run provenance:** each extraction run records `provider`, `provider_version` (`saarthi-ext/1` or the Ollama model with its digest), and the schema `(name, version)` through `schema_id`.
- **Processing provenance:** each processing run records `components.entity_extractor` and `components.language_inference` (rule id).
- **Re-extraction:** running extraction again creates a new extraction run. Old runs and their reviews are never changed (FR-VER-2 style).

---

## 8. Inferred document-level language (M3 defect 1; Q-1)

**Problem.** M3's `distribution()` divides assigned letters by **all** letters. Form-like pages are mostly lines under 20 letters, which are never assigned, so their coverage falls below 0.5 and the page becomes `und`. In the M3 end-to-end run this affected 2 native Hindi pages and 4 OCR scans.

**Fix: a separate inference with its own fields.** The M3 fields `primary_language` and `languages` are not touched, and neither are block labels or the M3 constants.

Rule `saarthi-lang-agg/1`, applied per page and per document over non-skipped blocks:
1. **Long blocks** have at least `MIN_LETTERS` (20) letters. Their assigned letters `A[code]` are the evidence. All their letters go into the denominator, including those of blocks that came out `und` (low score, unsupported language).
2. **Short blocks** have fewer than 20 letters. Their letters in scripts outside Latn, Deva and Gujr go into the denominator, so unsupported scripts count against a label. Their letters in supported scripts are **neutral**: they are not evidence for any language and they do not dilute the share. Their per-script counts `S[script]` are kept.
3. If `ΣA < MIN_LETTERS`, the result is `und` with reason `insufficient_evidence`. This covers an all-short page.
4. The shares are `A[code] / denominator`. If `ΣA / denominator < MIN_COVERAGE` (0.5), the result is `und` with reason `low_coverage`.
5. If the short-line text outweighs the decided evidence (`ΣS > ΣA`) and less than `MIN_COVERAGE` of `ΣS` is in the script of the top language, the result is `und` with reason `script_conflict`. This is the contradiction check. It uses script, which is deterministic, never a guessed language.
6. Otherwise, `inferred_language` is the top code, with `languages` = shares and the mixed semantics of M3.

**Guarantees:**
- **No new thresholds.** Every number is an existing M3 constant.
- **No block changes.** No `und` block gets a label. Tests assert that block fields and the M3 page and document fields are identical before and after.

**API:**
- `RunOut` and `PageOut` add `inferred_language` and `language_inference`, documented as "inferred from block-level evidence; not a detector output".
- `GET /documents?inferred_language=hi` is added.
- `language=` keeps its exact M3 meaning.
- The UI shows both values, for example "Detected: und · Inferred: hi (312 of 480 letters)".

**Evaluation:**
- **Rerun:** the M3 end-to-end set, reporting before and after.
- **New form-like cases:**
  - hi form, gu form and OCR'd form scans
  - a bilingual form with English labels and Hindi values
  - all-short lines, expected `und`
  - short Bengali lines with one Hindi paragraph, expected `und` by rule 2 and rule 4
  - short Latin lines around one Hindi paragraph, expected `und` by rule 5
  - a Bhojpuri paragraph, where the known `hi` limit is carried through and disclosed, not fixed
- **Reported:** accuracy, abstention rate and every wrong label. The evaluation is synthetic and not reviewed (P-7).

**Rows before M4.** Their inferred fields are `NULL`. Reprocessing fills them; there is no backfill.

---

## 9. Evaluation (PR 4.7)

**Dataset.** `scripts/eval/gen_extract_dataset.py` uses fixed seeds and writes to `data/evaluation/extraction/`:
- Invoice in EN, HI, GU, EN+HI and EN+GU, as native PDF, scanned PDF, DOCX, TXT and PNG.
- Letter in EN, HI and GU.
- Form in EN, HI and GU, including the §8 form-like cases.
- **Negative and difficult cases:**
  - missing total and duplicated conflicting totals (ambiguous)
  - a bad date and a bad GSTIN checksum (invalid)
  - a low-confidence OCR scan (needs_review)
  - the prompt-injection invoice (AC-4.7)
  - an empty and a malformed document
  - an unsupported-script document
- **Target:** about 40 documents and about 400 field truths.
- **Files:** truth JSON per document; `DATASET.md`; the dataset SHA-256; `REVIEW.md` marked NOT REVIEWED.

**Runner.** `scripts/eval/run_extract_eval.py` runs **real** pipeline runs through the API on a throwaway data dir, like `--e2e` in M3. It writes `docs/evaluation/results/<date>-<sha>-extraction.json` and a markdown summary.

**Metrics.** The predefined EVALUATION-PLAN metrics, reported per language, format and doc type:
- field exact match, precision and recall
- a status confusion matrix
- schema validation rate and evidence correctness
- entity precision, recall and F1, per type
- the abstention rate on negatives
- invalid and missing counts
- failures and per-stage latency (median and p95)

**Reported separately, never blended:** precision, recall and exact match; abstention; invalid values; needs-review counts. Each is reported per language (EN, HI, GU, mixed) and per case group: form-like pages, tables, missing fields, ambiguous values, unsupported content.

**Rules:**
- Synthetic results and any future human-reviewed results go in separate files and separate tables. No human-reviewed results exist.
- Sensitive values are masked in results files and summaries.
- No production-accuracy claim is made.
- Below 100 items a result is labelled **preliminary**.
- Results are labelled synthetic, with no claim of real-world accuracy.
- Rule-based and Ollama results are separate tables, and the Ollama table is marked optional and run locally.
- Thresholds are fixed before the first measurement and are not tuned on the evaluation set.

---

## 10. Frontend plan

**Routes:**
- `/`: the existing Dashboard.
- `/documents`: library with upload.
- `/documents/:id`: document detail.
- `/documents/:id/extract`: the extraction workspace.
- `/schemas`: schema list and create.

**Rules:**
- No new runtime dependencies: React 19, react-query, react-router, native XHR for upload progress, and a `<textarea>` JSON editor.
- Types come only from `schema.d.ts`.
- No business logic in the UI: statuses, masks and languages are rendered exactly as the API sends them.

| View | Content (FR-UI) |
|---|---|
| Upload | Drag-and-drop plus a picker. Pre-checks mirror `/stats` limits, and the server stays the authority. Per-file progress. The server's error code and message. Then a live status poll (FR-UI-2) |
| Library | Filename, type, date, detected and inferred language, pages and status. `q`, status, type, `language` and `inferred_language` filters. Cursor pagination (FR-UI-3) |
| Detail | Metadata, versions and runs history with errors and warnings. Live stage progress. Page navigator with the page PNG and a bbox overlay. Original or normalised toggle. OCR confidence. Language badges with `lang` attributes. Entities with masking and a reveal toggle. Reprocess and cancel (FR-UI-4) |
| Extraction | Schema picker, run, and field table: value, status, method, confidence (`—` when null), evidence snippet. Clicking a row scrolls to and highlights the source block. Ambiguous candidates are listed. Accept and reject (FR-UI-5) |
| Schemas | List and create, with server 422 errors shown inline by `loc` (FR-UI-6) |
| All | Text nodes only (lint ban exists, T10). Loading, empty, error and retry states through `QueryState`. Status shown with text as well as colour (FR-UI-7, NFR-10) |

**Schema editor validation.** On the client, the editor only checks that the text is valid JSON. The server's validator is the only authority on the approved schema format (§5.2), and its 422 errors are shown inline at each `loc`. Repeating those rules in the client would duplicate backend business logic.

**Accessibility:**
- All controls work with a keyboard, including the field table, where Enter on a row jumps to its evidence.
- Every input has a visible label.
- Focus moves to the highlighted evidence block and returns to the row afterwards.
- Run and extraction status changes are announced through an `aria-live="polite"` region.
- `lang` attributes are set on rendered text.
- Passing axe is reported as "no automated violations found", never as WCAG compliance. A manual keyboard walkthrough is recorded for PR 4.6.

**Fonts.** Noto Sans Devanagari and Gujarati are self-hosted from `data/fonts` (OFL, already in the inventory) and copied into the build. They are not loaded from a CDN.

**New dev dependency.** `@axe-core/playwright` (MPL-2.0, already allowed by `scripts/licenses.py`) provides the NFR-10 axe checks.

---

## 11. API and migration changes

**New routes** (all in SPEC §6 already):
- `GET /runs/{rid}/entities?type=&reveal=`
- `POST` and `GET /runs/{rid}/extractions`
- `GET /extractions/{eid}`
- `PATCH /extractions/{eid}/fields/{fid}`
- `GET` and `POST /extraction-schemas`
- `GET /extraction-schemas/{sid}`

**Changed** (additive only, so existing clients keep working):
- `RunOut` and `PageOut` gain `inferred_language` and `language_inference`.
- `RunOut` gains `entity_count` (null when not computed).
- `GET /documents` gains `inferred_language`.
- `/health` gains `llm`.

**Error codes** (already in SPEC §7): `invalid_schema`, `run_not_ready`, `provider_unavailable` and `provider_output_invalid`. M4 adds `extraction_failed` for an unexpected exception in the extraction child; it is not retried.

**Migrations:**
- **PR 4.1:** the seed schemas (data only).
- **PR 4.2:** inferred-language columns and CHECKs.
- **PR 4.3:** the `extracted_fields` CHECKs.

Each migration is a batch rebuild with a literal copy of its CHECKs, like M3. Each ships with tests for up, down and up again over M3 data, CHECK-rejection tests, and `test_models_match_migrations`.

---

## 12. Security, privacy and resources

**Security:**
- **T11 (prompt injection):** the grounding gate plus the AC-4.7 fixture.
- **T12 (ReDoS):** pattern length ≤ 200, compiled at creation, and run in the timed child. A catastrophic pattern must end as a clean `processing_timeout`.
- **T13 (PII):** masking, `reveal` and log capture over an entity fixture.
- **T10 (XSS):** an e2e fixture that contains `<script>` and `<img onerror>` text, asserted to render as text.
- **New T23 (LLM egress):** the Ollama URL must be a loopback address, there is no external fallback, and the LLM is off by default.
- **New T24 (schema bombs):** limits on field count, depth, definition size and label length.

**Privacy:**
- No document text, field values or entity values appear in logs or error messages.
- Evaluation and fixture data is synthetic and marked SYNTHETIC.

**Resources:**
- Entity and extraction work runs inside the existing 2 GiB child.
- `measure_rss.py --check` stays a CI gate, and the 50-page acceptance stays ≤ 120 s.
- NFR-3 (peak < 1.5 GB for 50 pages) is re-measured on x86_64 CI and on macOS.
- **Extraction overhead** is measured separately: the time and peak memory of the entity stage, and of rule-based extraction runs. Inputs are the 50-page document, a table-heavy PDF with about 200 table rows, and a pathological text input. Results go into LIMITS.
- No existing M1–M3 test, threshold or limit is weakened.
- The Ollama server's memory is outside the job limit. It is the operator's optional process, and this is disclosed in LIMITS.

---

## 13. Test strategy

| Layer | Tests |
|---|---|
| Unit | Schema validator errors. The compiler for all 8 types. Coercion tables (dates, numbers, Indic digits). Checksums (GSTIN, Verhoeff), with known-good and known-bad cases. The entity regex corpus. The grounder offset map, with Hypothesis checking span ⇒ substring. The status decision table. Aggregation rules 1–6 with one case each, plus Hypothesis checking that M3 fields are unchanged |
| Integration | Extraction jobs through the worker and child: timeout, retry and `provider_unavailable`. Masking and `reveal`. The review PATCH. A 409 for a run that is not ready. The `inferred_language` filter. Migration up, down and up, plus CHECK rejections. Log capture. The ReDoS timeout. The prompt-injection fixture. A fake Ollama transport |
| Frontend (Vitest) | Each view's loading, empty, error, retry and data states. Upload pre-checks. Field-row click to highlight. Masked rendering |
| E2E (Playwright, real backend) | (1) Upload a native invoice PDF, wait, open the detail view, run extraction, click a field and see the block highlighted, then accept the field (AC-4.5). (2) A document with missing or ambiguous fields shows those statuses. (3) A malformed upload and a failed run show the error states. (4) Reprocess, and both runs appear in the history. (5) Create a schema, and an invalid one shows inline errors. axe runs on every route |
| Evaluation | `run_extract_eval.py` is reproducible: the same dataset SHA gives identical rule-based results across two runs, which a test asserts |
| Acceptance | `scripts/acceptance/m4_functional.py` runs on a fresh clone with no paid services |

The e2e documents are native PDF, DOCX and TXT, so the CI e2e job needs no Tesseract. OCR paths are covered by the backend job, which installs Tesseract.

---

## 14. Acceptance criteria → evidence

| AC | Criterion | Evidence |
|---|---|---|
| AC-4.1 | A schema with nested object, array, enum, date, number and optional fields is created; an invalid one is rejected with field-level errors | `test_schemas.py`, plus e2e (5) |
| AC-4.2 | Rule-based extraction works on EN, HI and GU invoices; `evidence_text == normalized_text[start:end]` for every extracted field | `test_extraction.py` fixtures, plus the Hypothesis property over the evaluation set |
| AC-4.3 | `missing`, `ambiguous`, `invalid` and `needs_review` each come from a fixture; an invalid value is never stored | Status table tests, plus the DB CHECK test |
| AC-4.4 | GSTIN and Aadhaar checksums are checked; sensitive values are masked by default and absent from logs | `test_entities.py`, plus the log-capture test |
| AC-4.5 | Playwright against the real backend: upload, process, extract, click a field, block highlighted | e2e (1) in CI |
| AC-4.6 | The evaluation writes `results/*.json` and a summary from real runs, with dataset size disclosed | The results file, plus the reproducibility test |
| AC-4.7 | The injection fixture leaves rule-based output unchanged; LLM values that cannot be grounded become `needs_review` | `test_injection.py`, rule-based and fake-LLM |
| AC-4.8 (new) | The inferred language fixes form-like `und` where the evidence supports it, abstains where it does not, and leaves M3 fields unchanged | `test_language_inference.py`, plus the before and after evaluation table |
| AC-4.9 (new) | Every FR-UI view has loading, empty, error and retry states; axe reports no serious or critical violations | Vitest, plus axe in e2e |
| AC-4.10 (new) | Resources: all `measure_rss` inputs complete under 2 GiB; 50 pages ≤ 120 s; NFR-3 peak < 1.5 GB | CI `measure_rss --check`, plus LIMITS |
| AC-4.11 (new) | Migrations go up, down and up over M3 data | `test_migrations.py` |
| AC-4.12 (new) | A fresh clone sets up and passes the functional script with no paid services | `m4_functional` log, plus the fresh-setup CI job |
| AC-4.13 (new) | One genuine local Ollama run over the evaluation set: ungrounded values are `needs_review`, model values are labelled as suggestions, and an unavailable Ollama gives `provider_unavailable` | Recorded results file with the model digest, plus a log of the unavailable case |
| AC-4.14 (new) | Sensitive identifiers are masked by default in the API, the UI, logs, errors and evaluation reports; checksum checks are never described as identity verification | Masking and log-capture tests, a grep test over the evaluation output, and a docs wording check |
| DoD | Every requirement in the §18 replacement mapping has implementation and verification evidence | `M4-ACCEPTANCE.md` traceability table (Q-5) |

---

## 15. Risks, limitations and decisions

**Decisions approved by the owner (2026-12-09):**
- **Q-1. Inferred language: approved.**
  - Separate page- and document-level `inferred_language` fields, using rule `saarthi-lang-agg/1` (§8).
  - It reuses only M3's evidence and constants.
  - M3 block labels, fields and behaviour stay unchanged, and so does the `language=` filter. A separate `inferred_language=` filter is added.
  - It abstains on insufficient evidence or a script conflict.
  - Form-like documents are in the tests and the evaluation.
- **Q-2. Ollama: approved.**
  - Disabled by default, with explicit opt-in.
  - It uses the installed `qwen3:4b-instruct-2507-q4_K_M` only. No download and no paid service.
  - Loopback only, with no external fallback.
  - Unavailable server, model errors, malformed output and timeouts are handled (§5.4).
  - CI uses a fake provider. Final acceptance needs one genuine local run (AC-4.13).
  - Values are labelled as model suggestions and validated against the schema and the evidence rules.
- **Q-3. Release name: tag `first-half-final`.** Nothing is called `v1.0.0`. The full V1 release stays in the second-half roadmap (SPEC §3.2, unchanged).
- **Q-4. Ground truth:** NOT REVIEWED until an independent human reviews it. Results are synthetic and preliminary.
- **Q-5. Definition of Done:** the missing 20-point list is replaced by the mapping in §18 (AC-1.1 to AC-4.14 and NFR-1 to NFR-10).

**Owner safeguards adopted (2026-12-09):**
- **Sensitive data:** masking and no extra raw copies (§5.1, §5.3); never described as identity verification (AC-4.14).
- **Evidence:** no accept without evidence (§5.3); no fabricated quotes, offsets, pages or boxes (§5.3, §7).
- **Resources:** extraction overhead measured; cancellation, retry, timeout, restart and partial-failure tests (§5.3, §12).
- **Accessibility:** §10.
- **Evaluation:** separated metrics (§9).

**Open items (no decision needed now):**
- Extraction runs cannot be cancelled. SPEC defines no such state, and adding it is scope expansion (§5.3). They stay bounded by the child timeout.

**Risks:**
- **Rule-based recall on HI and GU.** Label anchors work only when the labels match. Recall will be reported per language, not hidden.
- **Table line items.** pdfplumber table detection varies, so `line_items` can come out `partially_extracted`. This is disclosed and expected.
- **OCR-derived evidence.** Low OCR confidence pushes fields to `needs_review`. That is honest, but it means many review items on scans.
- **UI scope creep.** Each view in §10 is bounded, and nothing beyond FR-UI is added.
- **Ollama variability.** The model is non-deterministic, so it is excluded from CI and from reproducibility claims.
- **CI time.** The e2e job grows by 5 specs, an estimated +2–3 min.

**Limitations carried over:**
- M3 defects 2 to 7 (Bhojpuri and Maithili, uncalibrated confidence, unreviewed evaluation, Linux RSS upper bounds, 8 native pages, Linux-only RLIMIT).
- No value correction, no ML NER, and no auth, so the product is localhost only.

---

## 16. PR sequence

**PR 4.0: this plan** (docs only, with Q-1 to Q-5 and the safeguards recorded).

**4.1 Schemas** (needs 4.0)
- *Files:* `app/extraction/schema.py`, `api/schemas.py`, `services/schemas.py`, the seed data, `schema.d.ts`, API-USAGE.
- *AC:* AC-4.1.
- *Tests:* validator, compiler, endpoints (201, 409, 422), immutability.

**4.2 Pipeline additions: entities and inferred language** (needs 4.1 for migration order)
- *Files:* `app/entities/`, `pipeline.analyse`, `services/runs.persist_result`, `language/aggregate.py`, `models.py`, the migration, `GET /runs/{rid}/entities`, the `inferred_language` filter, `RunOut` and `PageOut`, LIMITS, SECURITY T13.
- *AC:* AC-4.4, AC-4.8, AC-4.11 (part), AC-4.14 (part).
- *Tests:* unit and integration, migration, log capture, pathological regex input.
- *Manual:* rerun the M3 end-to-end set and record before and after.

**4.3 Extraction engine** (needs 4.1 and 4.2)
- *Files:* `app/extraction/{candidates,providers,coerce,ground,status,run}.py`, worker job kind, `api/extractions.py`, `services/extractions.py`, the `extracted_fields` CHECK migration, ARCHITECTURE §7 as built.
- *AC:* AC-4.2, AC-4.3, AC-4.7 (rule-based part).
- *Tests:* status table, Hypothesis grounding property, worker timeout and retry, ReDoS, review PATCH.

**4.4 Optional Ollama provider** (needs 4.3)
- *Files:* `providers.py` (Ollama), config, `/health` `llm`, SECURITY T11 and T23.
- *AC:* AC-4.7 (LLM part), AC-4.13 (code side; the genuine run is recorded in 4.7).
- *Tests:* fake transport (grounded, ungrounded, invalid JSON, down), loopback-only config, opt-in local test.
- *Manual:* one local run.

**4.5 UI: documents** (needs 4.2)
- *Files:* `features/{library,upload,document}/`, router, fonts, `@axe-core/playwright`.
- *AC:* FR-UI-1 to FR-UI-4 and FR-UI-7, AC-4.9 (part).
- *Tests:* Vitest per view, plus e2e (3) and (4) with axe.

**4.6 UI: extraction and schemas** (needs 4.3 and 4.5)
- *Files:* `features/{extraction,schemas}/`.
- *AC:* AC-4.5, FR-UI-5 and FR-UI-6, AC-4.9.
- *Tests:* Vitest, plus e2e (1), (2) and (5).
- *Manual:* a keyboard-only walkthrough.

**4.7 Evaluation, hardening and closeout** (needs 4.1 to 4.6)
- *Files:* the evaluation generator, runner and dataset; `docs/evaluation/*`; `m4_functional.py` with its log; `measure_rss` inputs; LIMITS, SECURITY and ARCHITECTURE; `M4-ACCEPTANCE.md`; the portfolio files (summary, architecture, demo, interview, resume); README reproducibility; SPEC status lines.
- *AC:* AC-4.6, AC-4.10, AC-4.12, AC-4.13, AC-4.14, DoD (§18 traceability).
- *Tests:* the reproducibility test, plus the full CI.

Each PR merges only after all 5 CI jobs are green, using `--match-head-commit`. Each PR description has Purpose, Scope, Summary, Tests run, Risks and Acceptance criteria.

---

## 17. Definition of M4 completion and the freeze

M4 is complete when all of these hold:
1. PRs 4.1 to 4.7 are merged, CI is green on each PR and on `main`, `main` equals `origin/main`, the tree is clean and no PRs are open.
2. AC-4.1 to AC-4.14 each have the evidence named in §14, and the §18 traceability table is complete. Both are recorded in `docs/acceptance/M4-ACCEPTANCE.md`.
3. Evaluation results are committed with the dataset SHA-256, labelled SYNTHETIC, PRELIMINARY and NOT REVIEWED, with rule-based and model-assisted results in separate tables.
4. The portfolio docs separate four things:
   - implemented and tested
   - demonstrated on synthetic data only
   - optional and model-assisted
   - not implemented, which is the whole of SPEC §3.2
5. Following the demo guide on a fresh clone completes all 8 demo steps of the brief.

**The freeze:**
- An annotated tag `first-half-final` is put on the final `main`. It is not a V1 release, and no `v1.x` tag or version claim is made.
- After the tag, only fixes for regressions found in the frozen scope are allowed, each through a PR.
- The second half needs its own approved plan.

---

## 18. Definition of Done: adopted replacement mapping (Q-5)

**This is not the original list.** SPEC §9 refers to a "20-point list from the brief" that was never committed. On 2026-12-09 the owner approved this mapping as its replacement.

| Requirement | Implementation | Verification evidence |
|---|---|---|
| AC-1.1 Setup from lockfiles | `scripts/setup.sh` | Fresh-setup CI job |
| AC-1.2 Truthful health | `api/health.py` | `test_health.py`; fresh-setup job |
| AC-1.3 Migration round trip | `db/migrations` | `test_migrations.py` |
| AC-1.4 Dashboard on real values | `features/dashboard` | Vitest; `dashboard.spec.ts` |
| AC-1.5 CI gates | `.github/workflows/ci.yml` | 5 green jobs per PR |
| AC-2.1 to AC-2.6 Ingestion and parsing | `ingestion/`, `parsers/`, `orchestration/` | M2-ACCEPTANCE.md |
| AC-3.1 to AC-3.4 Multilingual | `normalization/`, `language/` | M3-ACCEPTANCE.md |
| AC-4.1 to AC-4.14 | PRs 4.1 to 4.7 (§16) | §14 evidence, in M4-ACCEPTANCE.md |
| NFR-1 Cost ₹0 | No paid dependency | `licenses.py --check`; dependency review in each PR |
| NFR-2 Offline | Local pipeline; Ollama loopback only | No-network integration test |
| NFR-3 Peak RSS < 1.5 GB at 50 pages | Child under `RLIMIT_AS` | `measure_rss.py --check`; LIMITS |
| NFR-4 Throughput | Reported, not promised | LIMITS measurements |
| NFR-5 Limits in `Limits` | `config.py` | Config tests; LIMITS |
| NFR-6 Isolation | Child process | Hanging and crashing parser tests |
| NFR-7 Reproducibility | `uv sync --locked`, `npm ci` | Fresh-setup job |
| NFR-8 Observability, no text in logs | JSON logs, redaction | Log-redaction tests |
| NFR-9 Quality gates, coverage ≥ 85% | ruff, mypy, eslint, tsc | CI; coverage report in M4-ACCEPTANCE |
| NFR-10 Accessibility | §10 | axe in e2e (no automated violations) plus a manual keyboard walkthrough; no compliance claim |

PR 4.7 fills in the final evidence column with run IDs, file paths and test names. Anything without evidence is reported as incomplete.
