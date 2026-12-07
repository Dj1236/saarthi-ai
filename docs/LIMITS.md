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
| `max_schema_bytes / fields / depth` | 64 KiB / 200 / 4 | Bounds the cost of compiling and validating schemas |
| `max_pattern_length` | 200 | Limits ReDoS surface; extraction also runs under the job timeout (T12) |

## Memory budget (worst case, LLM enabled)

| Component | Estimate |
|---|---|
| API process | ~0.2 GB |
| 2 worker children (parse + OCR + language models) | ≤ 2 × 2 GB |
| Ollama `qwen3:4b-instruct` Q4_K_M (optional, off by default) | ~3.5 GB |
| **Total** | **≈ 8 GB**, leaving about half of the 16 GB for the OS, browser and IDE |

These are design estimates. Measured peak RSS is reported in the Milestone 4 evaluation (NFR-3).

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
- **Shutdown** kills running children and requeues their runs without spending an attempt.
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

