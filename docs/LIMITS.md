# Resource Limits

The single source of truth is `backend/app/config.py` (`Limits`). Any limit can be overridden with `SAARTHI_LIMITS__<NAME>`. The values below are sized for the reference machine: Apple Silicon, 10 cores, 16 GB RAM, no GPU. The config validator refuses settings that oversubscribe the CPUs.

| Limit | Default | Why |
|---|---|---|
| `max_upload_bytes` | 25 MiB | Covers typical scanned multi-page PDFs and phone photos; enforced while streaming (T3) |
| `max_pdf_pages` | 300 | Bounds parse time and memory; most business documents are under 50 pages |
| `max_image_pixels` | 40 MP | Above a 300 DPI A3 scan (≈ 17 MP); blocks decompression bombs (T5) |
| `max_image_side_px` | 10 000 | Rejects degenerate shapes (e.g. 1 × 40 M px) that pass the pixel check |
| `docx_max_zip_entries` | 2 000 | Real DOCX files have tens to hundreds of entries (T4) |
| `docx_max_uncompressed_bytes` | 200 MiB | Zip-bomb guard (T4) |
| `docx_max_compression_ratio` | 100 | Per-entry ratio guard; normal XML compresses about 5–20× |
| `max_ocr_pages_per_document` | 100 | 100 pages × ~5–10 s/page ≈ 8–17 min. Pages beyond the cap are recorded as `ocr_status=skipped_limit` and the run is `partially_completed` |
| `ocr_render_dpi` | 300 | Tesseract's recommended resolution; A4 at 300 DPI ≈ 8.7 MP, about 35 MB as RGBA |
| `ocr_threads_per_job` | min(2, CPUs) | Passed as `OMP_THREAD_LIMIT` to Tesseract so concurrent jobs do not each grab every core |
| `max_extracted_chars_per_document` | 5 000 000 | Bounds DB row volume and UI payloads |
| `worker_concurrency` | min(2, CPUs ÷ OCR threads), at least 1 | 2 on the reference machine: 2 jobs × 2 OCR threads = 4 of 10 cores, which keeps it responsive. Derived from the CPU count so smaller machines (e.g. 2-vCPU CI) are not oversubscribed; explicit overrides that oversubscribe are rejected |
| `max_queued_jobs` | 100 | Upload returns `queue_full` (503) beyond this, rather than growing without bound |
| `job_timeout_*` | 120 s + 15 s per OCR page, capped at 1 800 s | Hung or adversarial parsers are killed (T6) |
| `job_max_attempts` | 2 | One retry for transient failures only; deterministic errors are never retried |
| `child_memory_limit_bytes` | 2 GiB | `RLIMIT_AS` on Linux (CI). **macOS does not enforce it**; there, the timeout is the backstop |
| Extraction schema | 64 KiB / 100 fields / depth 3 (constants in `extraction/schema.py`, the single source) | Bounds the cost of compiling and validating schemas |
| Search query (M5) | 500 characters, 32 terms, `k` ≤ 50, ≤ 50 `document_id` filters | Bounds FTS5 work per request; validated in `api/search.py` and `retrieval/query.py` |
| Chunk size (M5) | 800 characters | About 150–200 English words; keeps a Q&A context of 8 passages small for a 4B local model |
| Question (M6) | 500 characters, `k` ≤ 10 passages, ≤ 50 `document_ids`, model timeout `job_timeout_base_seconds` (120 s), 2 attempts on malformed output | 10 × 800-character passages fit the 16 384-token context of the 4B model |
| `max_pattern_length` | 200 | Limits ReDoS surface; extraction also runs under the job timeout (T12) |

## Memory budget (worst case, LLM enabled)

| Component | Estimate |
|---|---|
| API process | ~0.2 GB |
| 2 worker children (parse + OCR + language models) | ≤ 2 × 2 GB |
| Ollama `qwen3:4b-instruct` Q4_K_M (optional, off by default) | ~3.5 GB |
| **Total** | **≈ 8 GB**, leaving about half of the 16 GB for the OS, browser and IDE |

These are design estimates. The parse, OCR, M3 language and M4 rule-extraction part is measured (below): it peaked well below the 2 GiB per-child allowance. Ollama is measured separately (below): about 3.7 GiB resident at the app's context size, close to the estimate.

## Measured peak memory (PR 2.7)

**Results file:** `docs/measurements/rss-2026-12-07-3cbae9b.json`. It holds every run, including the input sizes and timings. `3cbae9b` is a commit on PR #14's branch; after the squash merge it is reachable as `refs/pull/14/head`, and its script is identical to the one on `main`.

**Reproduce from the repo root:**
```sh
uv run --project backend python scripts/measure_rss.py --runs 5
```

**Environment:**
- Apple M5, 10 cores, 16 GB RAM, macOS 27.2 (Darwin 27.2.0 arm64).
- Python 3.12.14, Tesseract 5.5.5.
- OCR languages `eng+hin+guj` (the app default).
- `ocr_threads_per_job` = 2; `ocr_render_dpi` = 300.

**Method:**
- Each run uses the real `run_child` spawn child, the same code path the worker uses.
- Inside that child, a wrapper runs `app.pipeline.process`. It then reads the kernel's peak counters, not sampled values:
  - **Job child:** `getrusage(RUSAGE_SELF).ru_maxrss`, the peak resident memory of the child process.
  - **Tesseract:** `getrusage(RUSAGE_CHILDREN).ru_maxrss`. This is the peak of the **largest single** Tesseract process the child waited for. It is a maximum, not a sum.
- These counters are resident memory (RSS), not virtual size. A high-water mark cannot miss a short peak the way polling can.
- **Upper bound for the whole job:** the job child waits while Tesseract runs one page, so at most these two processes are alive at once. The table reports `child + Tesseract` as an upper bound on the job's process tree. It is not a measured simultaneous value.
- **Check on the method:** the child's counter read 37–38 MiB before parsing in every run, which is a fresh interpreter. So the spawn child's counter does not include the API parent's memory.

**Runs:** 5 per input, 50 in total. All 50 succeeded, and none were excluded. The table gives the range across runs, and the bound column is the highest of the 5.

| Input (all SYNTHETIC) | Pages / OCR pages | Job child peak (MiB) | Tesseract peak (MiB) | Job bound (MiB) | Max seconds |
|---|---|---|---|---|---|
| TXT, 1 MiB, mixed scripts | 1 / 0 | 44 | — | 44 | 0.09 |
| DOCX, 2 000 paragraphs | 1 / 0 | 57 | — | 57 | 0.79 |
| Native PDF, English | 1 / 0 | 63–64 | — | 64 | 0.15 |
| Native PDF, Hindi (routed to OCR) | 1 / 1 | 68 | 74–75 | 143 | 0.42 |
| Scanned PDF, clean, English+Gujarati | 1 / 1 | 87 | 75 | 162 | 0.46 |
| Scanned PDF, degraded, Hindi | 1 / 1 | 74–75 | 75–76 | 151 | 0.57 |
| Scanned PDF, 50 A4 pages at 300 DPI | 50 / 50 | 143 | 96 | **239** | 17.48 |
| PNG, Gujarati | 1 / 1 | 60 | 69–70 | 130 | 0.34 |
| JPEG, English+Hindi | 1 / 1 | 60 | 77 | 138 | 0.39 |
| PNG at the `max_image_pixels` limit (7000 × 5714, ≈ 40 MP) | 1 / 1 | 171 | 270–271 | **442** | 1.55 |

The single-page inputs come from `data/evaluation/ocr`. The script builds the TXT, DOCX, 50-page scan and 40 MP image from fixed content, so they are the same on every run.

**What this shows:**
- The highest job bound measured is 442 MiB, for an image at the pixel limit.
- A 50-page 300 DPI scan stayed under 240 MiB. On this machine that is well inside NFR-3's 1.5 GB target for a 50-page PDF.
  - The formal NFR-3 check is still part of the M4 evaluation.
- Pages are processed one at a time, so 50 scanned pages peaked at 143 MiB in the job child, against 87 MiB for one scanned page.
- Tesseract's peak depends on the image size, not on the number of pages.

**Limits of this measurement:**
- It is one machine, a few synthetic inputs and 5 runs each. It is not a universal memory requirement.
- Real scans, larger pages and other Tesseract builds will differ.
- **macOS compresses memory.** Compressed pages are not counted as resident, so RSS can understate the real footprint under memory pressure. This machine was not under memory pressure.
- The API parent process was not measured here. Its ~0.2 GB in the table above is still an estimate.
- On Linux, `ru_maxrss` is reported in KiB. The script converts it, but these figures are from macOS only.
- The 2 GiB `RLIMIT_AS` cap is enforced on Linux only (see Job execution).

## Upload disk usage and cleanup (PR 2.1)

Each upload passes through two temporary copies before it is stored (accepted for M2; no custom multipart parser):

1. **Starlette spool.** The multipart file part goes to a `SpooledTemporaryFile`: in memory up to 1 MiB, then in the **system** temp dir. On macOS and Linux this file is unlinked as soon as it is created, so it never appears in a directory listing. The OS frees its space when the descriptor closes, including when the process is killed. It is bounded by the request body cap: `max_upload_bytes` + 64 KiB.
2. **App staging copy.** `var/tmp/<32 hex>.part`, mode 0600, created with `O_EXCL | O_NOFOLLOW`. It holds at most `max_upload_bytes`. It is moved atomically into `var/storage/objects/` or deleted.

**Peak transient disk use** is about 2 × 25 MiB ≈ 50 MiB per in-flight upload, plus the stored object once it is accepted.

**Simultaneous-upload cap (PR 2.7):**
- `max_concurrent_uploads` defaults to 4, and must be between 1 and 64.
- The request middleware checks it **before the body is read**. An extra upload gets `429 too_many_uploads` and uses no disk.
- So the peak transient upload disk use is about 4 × 50 MiB = **200 MiB**.
- The slot is released in a `finally` block: on success, error, body over the cap, client disconnect and cancellation (all tested).
- The cap covers `POST /api/documents` and `POST /api/documents/{id}/versions`.

| Event | Spool (system tmp) | `var/tmp/*.part` | Stored object | DB rows |
|---|---|---|---|---|
| Rejected file (type, size, archive, image) | freed at request end | deleted in `finally` | none | none |
| Body over cap mid-stream | freed (unlinked file) | never created | none | none |
| Client disconnect mid-upload | freed | never created (the handler does not run) | none | none |
| Failure after the object was stored | freed | deleted | deleted if this request created it, while the DB write lock is still held | rolled back |
| Process killed or crashed | freed by the OS | removed by the startup sweep | may remain unreferenced (see below) | uncommitted, so absent |

**Startup sweep scope.** It removes only entries named `^[0-9a-f]{32}\.part$` directly inside `var/tmp`. It skips directories (for example future `job-*` scratch dirs) and unlinks a symlink itself, never its target. It does not recurse and never leaves `var/tmp`. Run only one app instance per data dir: the sweep assumes it owns `var/tmp`.

**Orphaned objects (PR 2.7):** a hard kill between the object move and the DB commit can leave an object that no row references. They are cleaned up at every startup:
- **Which files:** objects that no `document_versions.storage_key` references and that are older than `orphan_grace_seconds` (default 3600, minimum 60) are deleted.
- **Lock:** the check runs while holding SQLite's write lock. Uploads hold that lock from their INSERT, through the object move, until commit, so an in-flight upload's object is never mistaken for an orphan (tested with an upload paused between the move and the commit).
- **What it never touches:** only `objects/<2 hex>/<64 hex>` regular files are candidates. Symlinks (to objects or shard dirs), other names and directories are skipped and never followed. `var/tmp` is not touched.
- **Failures:** a failure is logged as `orphan_reconcile_failed` and never blocks startup. Per-file errors are counted.

## DOCX container limits

Before `zipfile` parses the archive, the end-of-central-directory record must show ≤ `docx_max_zip_entries` entries, a central directory ≤ 1 MiB, and no ZIP64. After parsing, the entry count is checked again, along with per-entry compression ratio, total uncompressed size and duplicate entry names. Every entry is then probed for a nested ZIP signature.

**Unsupported: DOCX files with embedded ZIP-based objects.** Embedded spreadsheets (`word/embeddings/*.xlsx`), other embedded Office documents, and any other ZIP-based attachment are rejected with `archive_limits_exceeded` (`limit: nested_archive`). This is deliberate (SECURITY T4) and is not weakened. Remove the embedded object or save as PDF before uploading.

## Job execution (PR 2.2)

- **Isolation:** each run executes in a `multiprocessing` **spawn** child: a fresh interpreter with no inherited DB handles or threads. The API process only waits on a pipe and writes short DB transactions.
- **At most `worker_concurrency` children** exist at once: one per worker thread. This is measured in `test_concurrency_never_exceeds_limit`.
- **Deadline:** `job_timeout_seconds(ocr_pages)`. It starts at `job_timeout_base_seconds` and is extended when the child reports its OCR page count, capped at `job_timeout_max_seconds`. On expiry the child gets SIGTERM, then SIGKILL after 2 s, and is always reaped.
- **Retries:** a timeout or crash is retried while `attempts < job_max_attempts`. Deterministic error codes (for example `encrypted_pdf` and `parser_error`) are final.
- **Cancellation** is checked every 0.5 s while a child runs; the child is killed. A queued run is cancelled at once.
- **Shutdown** kills running children and requeues their runs without spending an attempt. A run with a pending cancel request ends `cancelled` instead.
- **Abandoned children:** a child polls its parent PID every second and exits if the parent has died, for example after SIGKILL of the API. This is tested in `test_orphaned_child_exits_when_its_parent_dies`.
- **Restart recovery:** runs left active are requeued, or failed with `worker_crashed` once their attempts are used up. Stale `var/tmp/job-<uuid>` scratch dirs are removed; only that exact name pattern is touched, and symlinks are never followed.
- **Scratch:** `var/tmp/job-<run id>` (mode 0700) is created by the parent and removed in `finally` after success, failure, timeout, cancel or shutdown.
- **Memory:** `RLIMIT_AS = child_memory_limit_bytes` is set in the child on Linux; the Linux CI job tests it. **macOS does not enforce it**, so the timeout, page limits and pixel limits are the only backstops there.
- **Process group:** the child calls `setpgid(0, 0)`, and the parent signals the whole group, so an OCR subprocess dies with its job (timeout, cancel, shutdown or orphaned child). Tested in `test_job_kill_also_kills_ocr_subprocess`.
- **Known limitation:** a child killed by SIGKILL cannot report anything. Its run is retried as `worker_crashed`, and no result can be recovered from a killed child.

## PDF parsing (PR 2.4)

- `max_pdf_pages` (300) is checked from the PDFium page count **before** any page is parsed.
- PDFs that need a user password → `encrypted_pdf`. PDFs encrypted with an **empty** user password (owner restrictions only) open normally and carry the run warning `pdf_encrypted_empty_user_password`.
- Pages are processed one at a time and closed (`page.close()`) to bound memory.
- Previews (D5) are rendered at 100 DPI in the child and scaled down so they never exceed `max_image_pixels` or `max_image_side_px`; scaling adds a `preview_downscaled` page warning. They are stored under `var/storage/derived/<run id>/page-<n>.png`. The parent adopts only `page-<n>.png` regular files.
- OCR routing: a page with fewer than 20 native characters **and** an image, or a native-text quality below 0.8, is marked `needs_ocr`. Quality is the share of characters that are not `(cid:N)`, private-use, U+FFFD or control characters. Any control character (for example U+0000 from unmapped glyphs) routes the page to OCR on its own; see docs/evaluation, finding 1. Native text is always kept.

## OCR (PR 2.5)

- **Invocation (D1):** `tesseract stdin stdout -l <langs> --psm 3 [--dpi N] tsv`, with fixed argv and no shell. The page is sent as PNG bytes on stdin, and TSV is read from stdout, so no temp files are written. Language names must match `[A-Za-z0-9_]{1,32}`.
- **Per page:** `ocr_page_timeout_seconds` (60). On expiry the process is killed and the page gets `ocr_status=failed` with warning `ocr_failed` (`reason=timeout`); the other pages continue. Output is capped at 16 MiB (`failed` if larger). stderr is discarded.
- **Threads:** `OMP_THREAD_LIMIT=ocr_threads_per_job`.
- **Budget:** at most `max_ocr_pages_per_document` (100) pages are OCRed; later pages get `skipped_limit` and warning `ocr_page_limit`. Each OCR page is reported to the parent, which extends the job deadline by `job_timeout_per_ocr_page_seconds`.
- **Scanned PDF pages** are rendered in grayscale at `ocr_render_dpi` (300), scaled down to stay within `max_image_pixels` and `max_image_side_px`. OCR boxes are converted to PDF points.
- **Images (PNG, JPEG):** the pixel limits are checked again before decoding (decompression-bomb warnings are errors), EXIF orientation is applied, and the preview is at most 2000 px on its longest side.
- **Languages:** the configured `ocr_languages` are probed once per document. Missing packs give the run warning `ocr_languages_missing`. If none are installed, or the binary is missing, pages are `unavailable`, and the run is `partially_completed`, or `failed` with `ocr_unavailable` if there is no text at all.
- **Measured (Apple M5, Tesseract 5.5.5):** a dense synthetic A4 page of 45 lines at 300 DPI (2550×3301 px) took 0.81 s with `eng` and 1.16 s with `eng+hin+guj`. `OMP_THREAD_LIMIT` 1 vs 2 made no difference for this build. This is one synthetic page, not a benchmark; PR 2.6 measures latency across the evaluation set.


## Language detection (M3 PR 3.2)

`scripts/measure_detector.py --check` runs in the CI backend job (Linux x86_64, ubuntu-24.04, 2 vCPUs, Python 3.12.3) under the 2 GiB `RLIMIT_AS`. It fails the build if a wheel exceeds 150 MB, if the detector adds more than 300 MiB of peak RSS, or if the import fails (M3-PLAN P-8).

**Results file:** `docs/evaluation/m3-detector-benchmark/results/linux-x86_64-ci.json` (run 48213999918, PR #23).

| Measure | Linux x86_64 (CI, gate) | Linux arm64 (colima, M3-PLAN §9) | macOS arm64 (dev) | Limit |
|---|---|---|---|---|
| Wheels, this platform | py3langid 4.60 MB, numpy 15.72 MB | py3langid 4.60 MB, numpy 15.28 MB | — | 150 MB each |
| Largest numpy wheel, any platform | 17.12 MB | — | — | 150 MB |
| Installed size (py3langid + numpy) | 54.6 MiB | 68.6 MiB | 24.1 MiB | — |
| Added peak RSS (VmHWM − baseline) | 115.8–115.9 MiB (3 runs) | 116.2 MiB | 130.7 MiB | 300 MiB |
| VmPeak (virtual) of the loaded child | 253 MiB | 427 MiB | — | 2 GiB `RLIMIT_AS` |
| Model load | 0.39–0.41 s | 0.25 s | — | — |
| Median block latency | 0.116 ms | 0.041 ms | 0.052 ms | — |
| 50 pages × 40 blocks (2,000 blocks) | 0.17–0.18 s | 0.041 s | 0.074 s | 120 s for the whole 50-page acceptance run |
| Two concurrent workers, sum of PSS | 189.4 MiB | 190.7 MiB | — | — |

- The model loads once per job child, lazily. The API (parent) process never imports numpy or py3langid.
- Detection adds well under 1 s to a 50-page document. The 120-second 50-page requirement is dominated by OCR, not by detection.

**Whole pipeline with the M3 stages (PR 3.3):** `scripts/measure_rss.py --runs 3` on the same Apple M5 as PR 2.7. The results file is `docs/measurements/rss-2026-12-09-64fcb70.json`. Method and caveats are as in "Measured peak memory" above; M2 used 5 runs per input, this used 3.

| Input (all SYNTHETIC) | Job child peak, M2 → M3 (MiB) | Job bound, M2 → M3 (MiB) | Max seconds, M3 |
|---|---|---|---|
| TXT, 1 MiB, mixed scripts | 44 → 181 | 44 → 181 | 0.94 |
| DOCX, 2 000 paragraphs | 57 → 190 | 57 → 190 | 1.46 |
| Native PDF, English | 64 → 188 | 64 → 188 | 0.49 |
| Native PDF, Hindi (routed to OCR) | 68 → 193 | 143 → 268 | 0.85 |
| Scanned PDF, clean, English+Gujarati | 87 → 205 | 162 → 280 | 0.91 |
| Scanned PDF, degraded, Hindi | 75 → 199 | 151 → 275 | 1.07 |
| Scanned PDF, 50 A4 pages at 300 DPI | 143 → 260 | 239 → 356 | 23.82 |
| PNG, Gujarati | 60 → 190 | 130 → 260 | 0.73 |
| JPEG, English+Hindi | 60 → 191 | 138 → 268 | 0.98 |
| PNG at the `max_image_pixels` limit | 171 → 293 | 442 → **564** | 2.35 |

- The detector model adds 117–137 MiB to the job child, in line with the PR 3.2 measurement. The highest job bound is 564 MiB, well under the 2 GiB `RLIMIT_AS`.
- A 50-page 300 DPI scan took at most 23.8 s, within the unchanged 120 s base timeout. The M3 stages took about 0.35 s of that: `language_model_load_ms` 326, `detect_ms` 19 and `normalize_ms` 6.
- `tests/test_m3_pipeline.py::test_fifty_page_scan_completes_within_base_timeout` repeats the 50-page check through the real worker in Linux CI. It asserts `child_ms` < 120 000 and prints the stage timings to the CI log.

**Whole pipeline in Linux CI (PR 3.6):** the CI backend job runs `scripts/measure_rss.py --runs 1 --check` on ubuntu-24.04 x86_64 with 2 vCPUs (run 48329049120).
- Every one of the 10 inputs completed under the enforced 2 GiB `RLIMIT_AS`.
- The 50-page 300 DPI scan took 56.84 s, against the 120 s base timeout.
- The highest job bound was 716 MiB, for the 40 MP image. The 50-page bound was 656 MiB, below NFR-3's 1.5 GB.
- **Method limit on Linux:** `ru_maxrss` survives `exec`, so the spawned child's counter starts at the measuring parent's 524 MiB. Linux job-child figures are therefore upper bounds, not peaks. The macOS figures above are true child peaks, with a baseline of 38 MiB.

**Whole pipeline with M4 rule extraction (PR 4.7c):** `scripts/measure_rss.py --runs 3 --check` on the same Apple M5 (macOS, Python 3.12.14, Tesseract 5.5.5). The results file is `docs/measurements/rss-2026-12-10-0fb3233.json`. Each job child now also runs the rule-based invoice extraction over its parsed blocks. The worker runs extraction as a separate job, so these figures are an upper bound for either job alone. A table-heavy DOCX (500 rows) was added.

| Input (all SYNTHETIC) | Job child peak (MiB) | Job bound (MiB) | Max seconds, whole job | Max seconds, extraction |
|---|---|---|---|---|
| TXT, 1 MiB, mixed scripts, a label on every line | 252 | 252 | 2.36 | 0.26 |
| DOCX, 2 000 paragraphs | 211 | 211 | 1.49 | 0.26 |
| DOCX, table with 500 rows | 208 | 208 | 0.48 | 0.03 |
| Native PDF, English | 210 | 210 | 0.47 | 0.00 |
| Native PDF, Hindi (routed to OCR) | 215 | 290 | 0.75 | 0.00 |
| Scanned PDF, clean, English+Gujarati | 227 | 302 | 0.79 | 0.00 |
| Scanned PDF, degraded, Hindi | 221 | 297 | 0.90 | 0.00 |
| Scanned PDF, 50 A4 pages at 300 DPI | 281 | 377 | **18.04** | 0.05 |
| PNG, Gujarati | 212 | 282 | 0.66 | 0.00 |
| JPEG, English+Hindi | 212 | 289 | 0.72 | 0.00 |
| PNG at the `max_image_pixels` limit | 314 | **585** | 1.89 | 0.01 |

- **Gate:** all 33 runs completed. The highest job bound was 585 MiB, against the 2 GiB cap and NFR-3's 1.5 GB target. The 50-page scan took at most 18.0 s, against the 120 s requirement (NFR-1).
- **Defect found and fixed:** the first run with extraction included (`rss-2026-12-10-5e4afe4.json`, script then uncommitted) timed out on the 1 MiB TXT in all 3 runs. Label search was quadratic in the number of label hits in a block. `df0216d` made it linear (0.26 s); the extraction eval's outcome hash is unchanged, and `test_injection.py::test_label_search_is_linear_in_block_size` guards it.
- **Not measured here:** Linux. `RLIMIT_AS` is not enforced on macOS, and GitHub Actions was unavailable for M4 PR 4.7 (account billing), so the Linux CI figure is still the PR 3.6 one above.

**Ollama, measured separately (PR 4.7c):** `docs/measurements/ollama-2026-12-10-0fb3233.json`. Ollama 0.40.16 with `qwen3:4b-instruct-2507-q4_K_M` (digest recorded) loaded with the app's options (`num_ctx` 16 384, temperature 0), on loopback only.
- `ollama ps` reports 3.9 GB, 100% on the GPU (Apple unified memory).
- The `llama-server` process had 3.66 GiB resident (RSS, which includes the memory-mapped weights). Its macOS physical footprint, which excludes file-backed pages, was 1.3 GB. `ollama serve` itself used 27 MiB.
- Per document, model extraction took a median of 12.4 s and a p95 of 19.1 s on the 52-document evaluation set (`2026-12-10-54cfd79-extraction-ollama.json`). The model runs in the Ollama process, outside the 2 GiB job child, so `RLIMIT_AS` does not bound it; the job timeout bounds the call.
- Worst case with the model loaded: about 0.2 GB API + 2 × 0.6 GB measured job bounds + 3.9 GB model ≈ 5.3 GB, inside the 8 GB budget above. One machine, one load: not a benchmark.

**Known limits (M3-PLAN P-6):**
- `language_confidence` is an **uncalibrated detector score**: a softmax among the candidate languages. It is not a probability, and 0.5 does not mean 50% certainty.
- Bhojpuri and Maithili text in Devanagari is often labelled Hindi. Unsupported-language recognition is not solved. Text is set to `und` only by the abstention rules: too few letters, a full-model label outside the supported set, a low score or low coverage.
- Evaluation so far is synthetic and preliminary. The ground truth is **NOT REVIEWED** by native speakers (P-7).
