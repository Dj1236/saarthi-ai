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
