# Saarthi AI: local demo guide (M1 + M2)

Everything runs on one machine, offline after setup, at ₹0. All sample documents are **SYNTHETIC** and are committed under `data/evaluation/ocr/`. Every endpoint below appears in `docs/API-USAGE.md`, whose examples are run by a test. Each step here was run against the app at commit `1c5e1ec`.

The demo is through the REST API. The product UI arrives in M4; the M1 dashboard shows only health and counts.

## 1. Prerequisites

- **macOS or Linux** with `git`, `curl` and `python3`.
- **[uv](https://docs.astral.sh/uv/):** it installs Python 3.12 from the lockfile.
- **Node.js ≥ 24** with npm.
- **Tesseract 5 with `eng`, `hin` and `guj`:**
  - macOS: `brew install tesseract tesseract-lang`
  - Debian/Ubuntu: `apt install tesseract-ocr tesseract-ocr-hin tesseract-ocr-guj`
  - Without it, the app still runs: health reports `degraded`, and OCR pages are `unavailable`.

## 2. Fresh setup

```sh
gh repo clone Dj1236/saarthi-ai && cd saarthi-ai
scripts/setup.sh                   # locked installs + database migrations
scripts/setup.sh --with-browsers   # optional: also Playwright Chromium, for e2e tests and dataset regeneration
```

The repository is private: cloning needs a GitHub account with access to it, signed in to the `gh` CLI (`gh auth login`).

The script warns, without failing, if Tesseract or a language pack is missing.

## 3. Start, health and stats

```sh
scripts/dev.sh     # API on 127.0.0.1:8000, UI on http://127.0.0.1:5173; Ctrl-C stops both
```

In a second terminal:

```sh
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8000/api/stats
```

**What to expect:**
- `health` returns `"status":"ok"`, `"database":{"status":"ok","revision":"ecff915bbd8b","head":"ecff915bbd8b"}`, and `"ocr":{"status":"available",...,"languages":["eng","hin","guj"]}`.
- Swagger UI is at http://127.0.0.1:8000/api/docs, and the dashboard at http://127.0.0.1:5173.

## 4. Upload and inspect

**Shell helpers:**

```sh
API=http://127.0.0.1:8000/api
D=data/evaluation/ocr
json() { python3 -c "import sys,json,functools; print(functools.reduce(lambda d,k: d[k], sys.argv[1:], json.load(sys.stdin)))" "$@"; }  # json KEY...: value at that key path
upload() { curl -s -F "file=@$1" $API/documents | json document latest_run id; }  # also works for duplicates
wait_run() { while :; do s=$(curl -s $API/runs/$1 | json status); case $s in completed|partially_completed|failed|cancelled) echo $s; return;; esac; sleep 0.5; done; }
```

**Step 1: a scanned Hindi PDF, processed by OCR.**

```sh
RUN=$(upload $D/hi-form.scan-degraded.pdf); wait_run $RUN          # → completed
curl -s $API/runs/$RUN | python3 -m json.tool | head -20             # components: parser pdf, normalizer identity@m2
curl -s $API/runs/$RUN/pages                                          # text_source "ocr", ocr_status "done"
curl -s $API/runs/$RUN/pages/1 | python3 -m json.tool | head -60      # blocks
curl -s -o page-1.png $API/runs/$RUN/pages/1/image                    # 100 DPI preview rendered in the child
```

In the blocks, look for:
- `extraction_method: "ocr_tesseract"`
- `bbox` in PDF points
- `confidence` between 0 and 1 (Tesseract's value ÷ 100, or `null`)
- `source_location.words`, with a box and confidence for each word
- `original_text` in Devanagari, with `normalized_text` identical to it (decision D4: normalisation is M3)

**Step 2: a native Hindi PDF with a garbled text layer** (the evaluation finding).

```sh
RUN=$(upload $D/hi-report.native.pdf); wait_run $RUN               # → completed
curl -s $API/runs/$RUN/pages                                          # text_source "mixed", ocr_status "done"
```

`native_text_quality` is about 0.88, above the 0.8 threshold. The page goes to OCR because its native text contains U+0000 control characters: any control character routes a page on its own.

Page 1 holds both kinds of block:
- `native_pdf` blocks with garbled text (U+0000 characters, kept as found)
- `ocr_tesseract` blocks with the readable text

**Step 3: the other formats.** Each should end `completed`, with the expected block types.

| Upload | Expected `text_source` | `extraction_method` | Page image |
|---|---|---|---|
| `$D/en-report.native.pdf` | `native` | `native_pdf` | 200 |
| `$D/gu-report.scan-clean.pdf` | `ocr` | `ocr_tesseract` | 200 |
| `$D/gu-form.png` | `ocr` (`unit` px) | `ocr_tesseract` | 200 |
| `$D/en-gu-invoice.jpg` | `ocr` | `ocr_tesseract` | 200 |
| A `.txt` file you write yourself | `native` | `plain_text` (`line_start`, `line_end`) | 404 |
| A `.docx` saved from any word processor | `native` | `docx_xml` (`body_index`) | 404 |

**Step 4: other API calls to try.** The full set is in `docs/API-USAGE.md`.
- Upload the same file again: `200` with `"duplicate": true`.
- `POST $API/versions/<version id>/runs` reprocesses a version: `202`. The earlier run is left unchanged.
- `POST $API/runs/<id>/cancel` cancels a run. A run that has already finished returns `409`.
- Upload a renamed executable, for example `cp /bin/ls fake.pdf`: you get `415 unsupported_file_type`, and nothing is stored.

## 5. OCR evaluation (SYNTHETIC)

Run these from the repo root. The first command needs `--with-browsers` from setup.

```sh
node scripts/eval/gen_pdfs.mjs                                 # native PDFs (Chromium)
uv run --project backend python scripts/eval/gen_dataset.py    # scans, images, truth, manifest
git status --short data/                                       # expect no output: byte-identical
uv run --project backend python scripts/eval/run_ocr_eval.py   # writes docs/evaluation/results/<date>-<sha>.json (~45 s on an M5)
```

**What to expect:** 144 samples with 0 failures. The tables match `docs/evaluation/README.md` (results `2026-12-07-2ef22a1.json`); only the timings differ.
- Native Hindi PDF text layer: CER 29.7%; OCR on the same pages: 1.1%.
- Gujarati: 29.6% vs 3.0%.

These are clean synthetic pages, not real-world accuracy.

**Peak memory measurement:**

```sh
uv run --project backend python scripts/measure_rss.py --runs 5
```

It writes `docs/measurements/rss-<date>-<sha>.json`.

## 6. Tests

```sh
(cd backend  && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov)
(cd frontend && npm run lint && npm run typecheck && npm test && npm run build && npm run test:e2e)
```

**At `1c5e1ec`:** 327 backend tests passed and 1 was skipped on macOS (328 passed, none skipped, on Linux CI). 10 Vitest tests and 2 Playwright tests passed.

## 7. Shutdown and cleanup

- **Stop:** press Ctrl-C in the `scripts/dev.sh` terminal. Both servers stop.
- **Leftovers:** files written by the demo commands, `page-1.png` and any `docs/evaluation/results/<today>-*.json` or `docs/measurements/rss-<today>-*.json`. Delete them if you do not want to keep them.
- **Reset all demo data:** this permanently deletes every uploaded document and result. Stop the servers, delete `var/`, then recreate the database with `cd backend && uv run alembic upgrade head`.
