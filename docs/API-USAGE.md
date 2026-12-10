# API usage (M2, M3, M4)

Examples for the local API at `http://127.0.0.1:8000/api`. Start it with `uv run python -m app` in `backend/`. Interactive docs are at `/api/docs`.

There is no authentication: the API is for **localhost only** (SECURITY.md). Every response carries `X-Request-ID`. Errors always use the same envelope:

```json
{"error": {"code": "unsupported_file_type", "message": "...", "request_id": "..."}}
```

**AC-2.7.1:** `backend/tests/test_api_usage_doc.py` runs every `curl` command below against the real app, in order, and checks the status code in the `<!-- example -->` comment above it. The `$VARS` come from earlier responses. The sample files are SYNTHETIC; make your own with any text editor.

## Health and stats

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/health
```

`llm` reports the optional local model: `{"enabled": false, "reachable": null, "model": null}` unless the server enables it. When it is enabled but Ollama does not answer or does not have the model, `reachable` is `false` and `status` is `degraded`.

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/stats
```

## Upload a document

PDF, DOCX, TXT, PNG and JPEG are accepted. The type is decided from the content, not the filename. A new upload returns `201` with the document, its version and a queued processing run.

<!-- example: expect=201 save=DOC_ID:document.id,VERSION_ID:version.id,RUN_ID:run.id -->
```sh
curl -s -F "file=@invoice.txt;type=text/plain" http://127.0.0.1:8000/api/documents
```

Uploading identical bytes again returns `200` with `"duplicate": true`. Nothing new is stored or processed.

<!-- example: expect=200 -->
```sh
curl -s -F "file=@invoice.txt;type=text/plain" http://127.0.0.1:8000/api/documents
```

Add a new version of an existing document:

<!-- example: expect=201 save=RUN2_ID:run.id -->
```sh
curl -s -F "file=@invoice-v2.txt;type=text/plain" \
  http://127.0.0.1:8000/api/documents/$DOC_ID/versions
```

## Find documents

Each item carries its latest version and, from its latest run, `latest_run_status`, `page_count`, `primary_language` and `inferred_language` (null until that run has finished).

<!-- example: expect=200 -->
```sh
curl -s "http://127.0.0.1:8000/api/documents?q=invoice&type=txt&limit=10"
```

Filter by the primary language of each document's latest run (`en`, `hi`, `gu`, `mr`, `ne` or `und`). A document whose latest run has not finished, or ran before M3, has no primary language and is not matched.

<!-- example: expect=200 -->
```sh
curl -s "http://127.0.0.1:8000/api/documents?language=hi"
```

`language=` matches the latest run's `primary_language`, which uses the M3 rule. `inferred_language=` matches a separate page- and document-level inference (rule `saarthi-lang-agg/1`, M4-PLAN §8). Under that rule, short lines in a supported script count neither for nor against a language, so a form made mostly of short lines can still get a label. It is not a detector output, and it is `und` when the evidence is thin or the scripts conflict. Runs from before M4 have `null` and never match.

<!-- example: expect=200 -->
```sh
curl -s "http://127.0.0.1:8000/api/documents?inferred_language=hi"
```

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/documents/$DOC_ID
```

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/documents/$DOC_ID/runs
```

Download the original bytes. They are served as an attachment with `nosniff`.

<!-- example: expect=200 -->
```sh
curl -s -o original.txt http://127.0.0.1:8000/api/documents/$DOC_ID/file
```

## Processing runs

Poll a run until its `status` is `completed`, `partially_completed`, `failed` or `cancelled`. While it runs, `stage` shows the current step: `parsing`, `ocr_processing` (scanned pages only), `normalizing`, then `detecting_language`.

The run also reports:
- **`primary_language`, `languages`, `content_hash`:** the document-level language and the letter shares of each supported language, plus a SHA-256 over the normalised text. All three are `null` on runs from before M3.
- **`components`:** what produced the text. That is the parser, `normalizer` (`saarthi-norm/1`; runs from before M3 show `identity@m2`), `unicode_version`, `script_profiler` and `language_detector` with its thresholds.
- **`stage_timings_ms`:** `normalize_ms`, `language_model_load_ms` and `detect_ms`, next to `child_ms`.
- **`warnings`:** counts only, never text. `normalization_removed_characters` gives one entry per removed class (`control`, `soft_hyphen`, `bom`, `bidi_control`). `language_skipped_control_chars` gives the number of blocks not language-checked because they contain control characters.
- **`error_code`:** a failure inside these stages is `normalization_failed` or `language_detection_failed`. Neither is retried.

<!-- example: expect=200 wait=RUN_ID -->
```sh
curl -s http://127.0.0.1:8000/api/runs/$RUN_ID
```

Pages, with text source and OCR status:

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/runs/$RUN_ID/pages
```

One page with its blocks. Each block has `original_text` (exactly as extracted), `normalized_text` (Unicode NFC plus the documented clean-up; ZWJ and ZWNJ are kept), `extraction_method`, `bbox`, `confidence` (OCR only; `null` when the engine gave none), `source_location`, `script` (an ISO 15924 code such as `Deva`, `Gujr` or `Latn`) and `language` (`en`, `hi`, `gu`, `mr`, `ne`, or `und` when undetermined). Each page also has `primary_language` and `languages`. Each block also has:
- **`languages`:** `[{"code": "en", "share": 0.62}, {"code": "hi", "share": 0.38}]`, the share of the block's letters per supported language. The rest is unassigned.
- **`language_uncertain`:** `true` exactly when `language` is `und`.
- **`is_mixed`:** `true` when two languages each have a share of at least 0.2. It is derived from `languages`.
- **`language_confidence`:** an **uncalibrated detector score**, not a probability. A value of 0.5 does not mean 50% certainty. It is `null` when no model decided, for example Gujarati, which is assigned by its script.

On runs from before M3, `language`, `languages`, `language_uncertain` and `is_mixed` are `null`.

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/runs/$RUN_ID/pages/1
```

Reprocess a version. Earlier runs are kept unchanged.

<!-- example: expect=202 save=RUN3_ID:id -->
```sh
curl -s -X POST http://127.0.0.1:8000/api/versions/$VERSION_ID/runs
```

Cancel a run. A run that has already finished returns `409 conflict`.

<!-- example: expect=202|409 -->
```sh
curl -s -X POST http://127.0.0.1:8000/api/runs/$RUN3_ID/cancel
```

## Entities (M4)

Deterministic extractors find email, phone, date, money, URL, PAN, GSTIN, IFSC, Aadhaar-like numbers, labelled document numbers and organisation names. Spans point into the block's `normalized_text`.
- **Masking.** Sensitive values (Aadhaar-like, PAN, phone) are masked unless `reveal=true` is passed. The database stores only the masked form.
- **Checksums.** `checksum_valid` is a format check only: GSTIN mod-36 and Aadhaar-like Verhoeff. It does not verify identity or authenticity.
- **Not computed.** `entity_count` on a run is `null` when the run predates the entity stage.

<!-- example: expect=200 -->
```sh
curl -s "http://127.0.0.1:8000/api/runs/$RUN_ID/entities?type=money"
```

## Images and page previews

Images are OCRed with the local Tesseract (`eng+hin+guj` by default). PDF and image pages get a PNG preview.

<!-- example: expect=201 save=IMG_RUN_ID:run.id -->
```sh
curl -s -F "file=@scan.png;type=image/png" http://127.0.0.1:8000/api/documents
```

<!-- example: expect=200 wait=IMG_RUN_ID -->
```sh
curl -s http://127.0.0.1:8000/api/runs/$IMG_RUN_ID
```

<!-- example: expect=200 -->
```sh
curl -s -o page-1.png http://127.0.0.1:8000/api/runs/$IMG_RUN_ID/pages/1/image
```

## Extraction schemas (M4)

A schema says which fields to extract. It is JSON, validated before it is stored, and never changed afterwards: publish a new `version` instead (SPEC FR-EXT-1). Three schemas are installed with the database: `invoice`, `letter` and `form`, each version 1.

<!-- example: expect=200 save=SCHEMA_ID:0.id -->
```sh
curl -s http://127.0.0.1:8000/api/extraction-schemas
```

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/extraction-schemas/$SCHEMA_ID
```

Field types are `string`, `number`, `integer`, `date`, `boolean`, `enum`, `object` and `array`. A value field needs at least one label: the anchor phrases, in any script, that the rule-based provider looks for. Rules:
- `enum` fields need `values`.
- `array` fields need `items`, and an array of objects also needs `fields`.
- `pattern` is allowed only on string fields. It is at most 200 characters, and it is a regular expression without look-around or back-references.
- `sensitive: true` marks a field whose value is masked by default.
- Limits: 100 fields in total, 3 levels of nesting, and 64 KiB per definition.

`receipt-schema.json`:

```json
{"name": "receipt", "version": 1, "document_type": "receipt",
 "fields": [
   {"name": "receipt_number", "type": "string", "required": true, "labels": ["Receipt No", "रसीद संख्या"]},
   {"name": "paid_on", "type": "date", "required": true, "labels": ["Date", "તારીખ"]},
   {"name": "amount", "type": "number", "required": true, "labels": ["Amount"]}]}
```

<!-- example: expect=201 -->
```sh
curl -s -H "Content-Type: application/json" -d @receipt-schema.json \
  http://127.0.0.1:8000/api/extraction-schemas
```

Sending the same `name` and `version` again returns `409 conflict`. An invalid definition returns `422 invalid_schema`, with one `{loc, msg, type}` entry per problem. For example, `bad-schema.json` has an `enum` field without `values`:

<!-- example: expect=422 code=invalid_schema -->
```sh
curl -s -H "Content-Type: application/json" -d @bad-schema.json \
  http://127.0.0.1:8000/api/extraction-schemas
```

## Extraction (M4)

Run a schema over a finished processing run. The run must be `completed` or `partially_completed`; otherwise the answer is `409 run_not_ready`. `extract.json` names the `invoice` schema: `{"schema_id": "6f0c2f7e-4b7a-4c1e-9d3a-000000000001"}`. `provider` defaults to `rule_based`.

**Optional local model.** `"provider": "ollama"` asks the local Ollama model `qwen3:4b-instruct-2507-q4_K_M` instead. It is off by default and must be enabled on the server first: start it with `SAARTHI_LLM_PROVIDER=ollama` (and, if needed, `SAARTHI_OLLAMA_URL`, which must be a loopback address such as `http://127.0.0.1:11434`). Otherwise the request returns `409 provider_unavailable`. Nothing is downloaded, and nothing leaves the machine. The model only suggests a value and a quote: a value counts as `extracted` only when its quote is found in the document, and the value is then read from the document text. Other suggestions are `needs_review` with `evidence: null`. Fields from the model have `method: "llm:ollama/<model>"`, so they are always labelled as model suggestions. A run uses one provider only. If Ollama is down the run fails with `provider_unavailable`, and unusable output fails it with `provider_output_invalid`; neither falls back to the rule-based provider.

<!-- example: expect=202 save=EXTRACTION_ID:id -->
```sh
curl -s -H "Content-Type: application/json" -d @extract.json \
  http://127.0.0.1:8000/api/runs/$RUN_ID/extractions
```

The extraction runs in the background: poll it until `status` is `completed` or `failed`. Each field has a `status`:
- `extracted`: the value is valid and backed by `evidence`, which gives the block, page, character span and the exact text.
- `needs_review`: the value comes from an OCR block with confidence under 0.60, or its evidence could not be checked. Check it before you use it.
- `partially_extracted`: an object or table row with required parts missing.
- `ambiguous`: different values were found; they are listed in `candidates`.
- `invalid`: the text found is not a valid value of the field's type or pattern, so the value is `null`; see `validation_errors`.
- `missing`: nothing was found.

`validated_output` holds the `extracted` values, and is set only when every required field is `extracted` (`validation_status: valid`). `confidence` is `null`: the rule-based provider has no calibrated probability. Fields that the schema marks `sensitive` are masked unless you add `?reveal=true`.

<!-- example: expect=200 wait=EXTRACTION_ID save=FIELD_ID:fields.0.id -->
```sh
curl -s http://127.0.0.1:8000/api/extractions/$EXTRACTION_ID
```

Review a field by accepting or rejecting it (`review.json`: `{"review_status": "rejected"}`). Values cannot be edited. A field without evidence cannot be accepted (`409 conflict`), only rejected.

<!-- example: expect=200 -->
```sh
curl -s -X PATCH -H "Content-Type: application/json" -d @review.json \
  http://127.0.0.1:8000/api/extractions/$EXTRACTION_ID/fields/$FIELD_ID
```

All extraction runs of a processing run:

<!-- example: expect=200 -->
```sh
curl -s http://127.0.0.1:8000/api/runs/$RUN_ID/extractions
```

## Error responses

A file whose content is not an accepted type, whatever its name:

<!-- example: expect=415 code=unsupported_file_type -->
```sh
curl -s -F "file=@program.pdf;type=application/pdf" http://127.0.0.1:8000/api/documents
```

An unknown ID:

<!-- example: expect=404 code=not_found -->
```sh
curl -s http://127.0.0.1:8000/api/runs/00000000-0000-0000-0000-000000000000
```

A write from another web origin (CSRF protection):

<!-- example: expect=403 code=forbidden_origin -->
```sh
curl -s -X POST -H "Origin: https://evil.example" \
  http://127.0.0.1:8000/api/versions/$VERSION_ID/runs
```

Other codes you may see:
- `413 file_too_large`
- `422 archive_limits_exceeded`, `image_too_large`, `malformed_image`, `invalid_encoding`
- `415 macro_enabled_document`, `extension_mismatch`
- `409 conflict`
- `429 too_many_uploads`
- `503 queue_full`

The full list is in SPEC §7.
