# Security Threat Model

Status: **DRAFT — awaiting review**.

## Assumptions
- V1 is a single-user local application. The API binds to `127.0.0.1`, and CORS allows only the configured dev origin.
- **V1 has no authentication.** Exposing the API beyond localhost is unsupported, and the server warns at startup if it is bound to a non-loopback address.
- Every uploaded document, and all text extracted from one, is **untrusted**.

## Threats and controls

| # | Threat | Control | Test |
|---|---|---|---|
| T1 | Path traversal through the filename | The filename is never used in a path. Storage key = sha256, and paths are built only from `[0-9a-f]`. The display name is stripped of path separators and control characters | `../../etc/passwd`, `..\\x.pdf`, NUL in the name |
| T2 | MIME and extension spoofing | Content sniffing decides the type; the extension must match; the client MIME is ignored for decisions | PDF→`.png`, HTML→`.pdf`, EXE→`.txt`, polyglot PDF/ZIP |
| T3 | Oversized upload / disk exhaustion | Streaming size cap (25 MB) aborts mid-stream; the temp file is deleted | 26 MB stream; truncated stream |
| T4 | Decompression / zip bombs (DOCX) | Before `zipfile` parses the archive, the end record must show ≤ `docx_max_zip_entries` entries, a central directory ≤ 1 MiB and no ZIP64. Then `zipfile` checks entry count again, total uncompressed size, per-entry ratio, duplicate names and nested archives (any ZIP signature). DOCX files with embedded ZIP-based objects are unsupported (LIMITS.md) | Generated bomb, understated-count, ZIP64, nested, duplicate-name and encrypted-member fixtures |
| T5 | Image bombs | Pillow `MAX_IMAGE_PIXELS` = 40 MP (DecompressionBombError becomes `image_too_large`); max side 10 000 px; checked before decode | 50 MP PNG, header-only huge dimensions |
| T6 | Malformed or hostile PDF (parser crash, infinite loop, memory blow-up) | Parse runs in a child process with a timeout; page limit 300; on Linux, RLIMIT_AS caps child memory (macOS ignores it, which is documented); encrypted PDFs are rejected | Truncated PDF, encrypted PDF, 301-page PDF, fake hanging parser |
| T7 | Macros and embedded content | `.docm` content types rejected; macro parts (`vbaProject.bin`) rejected; embedded objects are never extracted or executed; PDF JavaScript and attachments are ignored (text only) | `.docm` renamed `.docx`; DOCX with `vbaProject.bin` |
| T8 | XXE in DOCX XML | python-docx uses lxml with `resolve_entities=False`; any extra XML is parsed with the same settings | DOCX with an external entity |
| T9 | SQL injection | SQLAlchemy bound parameters only; no string-built SQL; filter values validated against enums | Injection strings in `q` / filters |
| T10 | XSS from extracted text | React text nodes only; ESLint bans `dangerouslySetInnerHTML`; API sends `Content-Type: application/json` + `X-Content-Type-Options: nosniff`; strict CSP on the SPA (`default-src 'self'`); original-file download uses `Content-Disposition: attachment` | Fixture with `<script>`/`<img onerror>` text; Playwright asserts no execution |
| T11 | Prompt injection in documents (LLM provider) | System policy kept separate from delimited document data; output constrained by JSON schema; **grounding check**: values without a verbatim quote become `needs_review`; LLM is off by default and never has tools | Injection fixture (AC-4.7) |
| T12 | ReDoS through user-supplied schema `pattern` | Pattern length ≤ 200. Patterns are compiled at schema creation and evaluated only by pydantic-core's Rust regex engine, which has no backtracking: look-around and back-references are rejected as invalid, and matching is linear in the input (M4 PR 4.1). Extraction still runs in the timed child process | `test_schemas.py`: `^(a+)+$` against 50 000 characters finishes; look-around and back-reference patterns are rejected |
| T13 | PII disclosure | Logs never contain document text, field values or entity values (logging filter + test). Sensitive entities (Aadhaar-like, PAN, phone) are stored **masked only**; the API returns the masked form unless `reveal=true`, which re-derives the raw value from the block span (M4 PR 4.2). Checksums are described only as format checks, never as identity verification. `var/` gitignored; fixtures are synthetic | `test_m4_pipeline.py`: masked by default, stored masked, absent from captured logs; `reveal` round trip |
| T14 | Unsafe error messages | Error envelope with safe messages; stack traces only in server logs with the request ID; 500 returns `internal_error` + request ID | Forced exception test |
| T15 | Secret leakage | No secrets needed in V1; `.env` gitignored; CI has no secrets | Optional gitleaks check in CI |
| T16 | Resource exhaustion through many uploads | At most `max_concurrent_uploads` (4) uploads in flight, enforced before the body is read (429 `too_many_uploads`); queue cap `max_queued_jobs` (503 `queue_full`); worker concurrency bound; per-run timeout; orphaned objects reclaimed at startup. Rate limiting is unnecessary on localhost, which is documented | — |
| T17 | Dependency vulnerabilities | Lockfiles; `pip-audit` and `npm audit --audit-level=high` in CI | CI |
| T18 | Stored file served back as active content | Download endpoint uses `attachment` + `nosniff` + the sniffed MIME; page images are re-rendered PNGs, never the original bytes | Header assertions |
| T19 | DNS rebinding: a malicious web page rebinds its domain to 127.0.0.1 and talks to the unauthenticated API as same-origin | The request middleware allows only `127.0.0.1`/`localhost` Host headers (configurable `allowed_hosts`) | Foreign `Host` → 400 `invalid_host` |
| T20 | Cross-site request forgery: any page open in the browser sends a multipart `POST` (a CORS "simple request", no preflight) to the local API | For non-safe methods, the request middleware rejects a present `Origin` that is neither in `cors_origins` nor the request's own host. A missing `Origin` (non-browser clients) is allowed | Foreign or `null` Origin on `POST` → 403 `forbidden_origin`, nothing stored |
| T21 | Command injection or runaway work through the OCR subprocess | Tesseract is run with a fixed argv list and no shell. The image goes in on stdin, so no file path is ever passed. Language names come from config and must match `[A-Za-z0-9_]{1,32}`. Each call has a timeout (the process is killed), and stdout is capped at 16 MiB. The job child leads its own process group, and the parent kills the whole group | `test_engine_*`, `test_ocr_timeout_fails_only_that_page`, `test_job_kill_also_kills_ocr_subprocess` |
| T22 | Pathological Unicode in document text (M3): very long combining-mark runs, bidi-control floods, a 1 MiB single-line block, control characters | Normalisation and detection run in the timed, memory-capped job child. The normaliser uses linear, possessive regexes (no per-character Python loops on large inputs). Bidi controls are removed from `normalized_text` and counted; `original_text` keeps them. A block containing a control character is never language-checked (E5). The parent re-checks every label, and SQLite CHECKs reject contradicting rows. Logs and warnings carry counts and codes only | `tests/test_normalization.py` (pathological, each < 1 s); `tests/test_m3_pipeline.py::test_pathological_unicode_stays_fast_and_bounded` (each < 5 s, measured 0.05–0.45 s); `test_m3_stage_failure_is_final_and_never_leaks_text`; the M3 functional gate (1 MiB single line through the API in 0.5 s) |
| T24 | Schema bombs: huge or deeply nested extraction schemas | At most 100 fields in total, nesting depth ≤ 3, ≤ 20 labels of ≤ 100 characters, ≤ 50 enum values, a definition of ≤ 64 KiB, and no control characters in labels; arrays are capped at 200 items at validation time (M4 PR 4.1) | `test_schemas.py` limit tests |

## Residual risks (accepted for V1, disclosed)
- Native parsers (pdfminer, pdfium, libtesseract) can still have memory-safety bugs. Process isolation limits the damage, but it is not a sandbox.
- macOS does not enforce RLIMIT_AS, so memory caps apply only on Linux and CI.
- There is no authentication, so V1 must not be exposed on a network.
