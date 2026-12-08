# Saarthi AI: interview guide

These questions and answers are about **this** implementation, at commit `1c5e1ec`. Claims point to code (`backend/app/...`) or to committed evidence. Each answer is the honest one, including where the design falls short.

**AI assistance.** This project was built with AI coding assistance (Claude Code), under my specification, direction and review. Be ready to say so plainly. I defined the requirements, specification and constraints. The assistant proposed the M2 plan and its architecture decisions (D1–D6), and I approved them. I authorised it to merge M2 PRs on its own once CI was green and the change stayed in scope; GitHub shows no formal PR reviews, so do not claim any. The "Review log" comments on PRs #7–#13 were written and posted by the assistant under my account; they are not reviews by me. I reviewed the acceptance evidence and the outcomes, and required evidence for every claim. I should not claim to have typed every line or to have originated every design. What I can defend is why each decision fits, and each answer below.

---

## Architecture

**Q: Why a modular monolith rather than microservices or Celery?**

There is one local operator and the budget is ₹0. A broker (Redis or RabbitMQ), Celery or separate services would add processes to run and failure modes to handle, and would solve no problem I actually have.
- The job queue is SQLite rows with an atomic claim: `UPDATE … SET status='validating' WHERE id=? AND status='queued'`, plus a row-count check.
- Each boundary is a Python interface (services, `DocumentParser`, `OcrEngine`, the queue module), so a piece can be split out later if load ever justifies it.

*Follow-up: "What would make you split it?"*
Running several machines, or several API processes on one data dir. The startup sweeps assume a single instance per `var/`. A real queue becomes justified at that point.

**Q: Why SQLite? Isn't it a toy?**

For a single-user, local tool it is the right call:
- transactional, zero operations, one file
- WAL mode with `busy_timeout` 5000 ms
- Alembic migrations, and a test that fails if models and migrations drift

I also rely on its **single write lock** for correctness:
- An upload holds the lock from its INSERT until commit, so the queue-capacity check and the object move are serialised.
- Orphan reconciliation takes the same lock first.

*Follow-up: "What breaks at scale?"*
Write throughput, and holding the lock while an object is moved. With Postgres I would use `SELECT … FOR UPDATE` or advisory locks, and a separate reconciliation design. `docs/ARCHITECTURE.md` §3 lists Postgres as a revisit for the second half.

## Isolation, timeouts, cancellation

**Q: Why run parsing in a child process?**

PDF and image libraries are native code fed with untrusted input. A hostile file can hang, crash or eat memory. Running each job in a `multiprocessing` **spawn** child (`orchestration/runner.py`, `child.py`) gives:
- a fresh interpreter, with no inherited DB handles or threads
- a wall-clock deadline
- a kill that cannot corrupt the API process

The child never touches the database. It sends progress and a JSON result over a one-way pipe, and the parent **re-validates** that JSON with Pydantic before storing anything.

**Q: How do timeouts and cancellation actually work?**

- **Deadline:** 120 s base, plus 15 s for each OCR page the child reports, capped at 1 800 s.
- **Polling:** the parent polls the pipe every 0.1 s and checks for cancellation every 0.5 s.
- **Process group:** the child calls `setpgid(0, 0)`. The parent always kills the **whole group** (SIGTERM, then SIGKILL after 2 s, then it reaps). So Tesseract, a grandchild, dies too.
- **Retries:** a timeout or crash is retried while attempts remain (2 by default). After that the run is `failed` with `processing_timeout` or `worker_crashed`. Deterministic errors such as `encrypted_pdf` are never retried.
- **Parent death:** if the API itself dies, a watchdog thread in the child notices the parent PID change within 1 s and kills its own group.

All of this was verified in the acceptance gate: cancel during OCR, a 3 s timeout, and SIGKILL of the API during OCR.

*Follow-up: "Any bugs here?"*
Yes, the final gate on a fresh clone found one.
- With 2 workers, `_finish` requeued a timed-out run and woke the other worker. That worker claimed the run before the first one had deleted `job-<run id>`, so the retry's `mkdir` failed and the run became `internal_error`.
- **Fix:** delete the scratch dir **before** the requeue is committed (PR #15).
- **Regression test:** two workers plus a deliberately slowed `rmtree`. It fails without the fix.
- **Why it slipped through:** the original retry tests used one worker. That was a gap in the test design.

**Q: Memory limits?**

`RLIMIT_AS` is 2 GiB in the child, **on Linux only**. macOS does not enforce it, so the timeout and the page and pixel limits are the backstop there.
- **Measured** with kernel `ru_maxrss` high-water marks inside the real spawn child: the job child + Tesseract peaked at 442 MiB for an image at the 40 MP limit, and 239 MiB for a 50-page 300 DPI scan.
- These are 5 runs per input on one Apple M5 (`docs/LIMITS.md`). The sum of the two peaks is an upper bound, not a measured simultaneous value.

## Parsing, OCR, multilingual

**Q: Why call the Tesseract CLI directly instead of pytesseract?**

pytesseract writes temp files and shells out to the same CLI anyway. Calling it directly (`ocr/tesseract.py`) gives:
- a fixed argv and no shell: `tesseract stdin stdout -l <langs> --psm 3 [--dpi N] tsv`
- the image as PNG on stdin and TSV on stdout, so **no temp files**
- a hard per-page timer that kills the process
- stdout capped at 16 MiB, stderr discarded
- `OMP_THREAD_LIMIT` set per process
- language names validated against `[A-Za-z0-9_]{1,32}`
- one dependency fewer

**Q: How is parsing structured?**

- Each format has a parser (`parsers/txt.py`, `docx.py`, `pdf.py`, `image.py`) implementing `supports()` and `parse()`.
- Each returns a format-independent `ParsedDocument` → pages → blocks (`domain.py`).
- Each block carries `original_text`, `extraction_method`, `bbox`, `confidence` and `source_location`. `source_location` is format-specific: line range, DOCX body index, PDF page, or OCR line with word boxes.
- The parser is chosen from the type detected **from the content at upload**, never from the file name.

**Q: Scanned versus native-text PDFs?**

- PDFs are processed page by page. pdfplumber extracts words and tables, and pypdfium2 renders.
- `parsers/quality.py` sends a page to OCR if it has fewer than 20 native characters and an image, or if its quality is below 0.8. Quality is the share of characters that are not `(cid:N)`, private-use, U+FFFD or control characters.
- Any control character routes the page on its own.
- Native blocks are always kept, and OCR blocks are added. The page's `text_source` is `native`, `ocr`, `mixed` or `none`.

*Follow-up: "Where did the control-character rule come from?"*
From the project's OCR evaluation.
- Chromium-made Hindi and Gujarati PDFs map some glyphs to U+0000. Their native text had a CER of about 30%, yet scored 1.0 on the original quality check, so 0 of 16 pages were routed to OCR.
- After the fix, all 12 Indic and mixed pages are routed. OCR CER on those pages is 0.3–3.0%, compared with 29.6–45.1% for their native text.
- Both runs are committed: `docs/evaluation/results/2026-12-07-5439fc9.json` before and `2ef22a1` after.

**Q: How is multilingual content detected?**

Honest answer: **it is not detected yet.** Script and language detection is M3.
- **What M2 does:** OCR runs with `eng+hin+guj` by default. Indic text is stored unchanged, including ZWJ and ZWNJ, and tests check the code points round-trip. U+0000 corruption is detected.
- **What M2 does not do:** block `language` and `script` are `null`.
- **M3 design:** a deterministic Unicode-block script profiler first, then a language identifier limited to the candidates plausible for that script.

*Follow-up: "Does loading all three OCR languages hurt?"*
Not measurably on this data. Combined and true-language CER are within 3 percentage points in every group. With 2–4 documents per cell, the differences are noise.

## Evaluation

**Q: How are OCR results evaluated? What are CER and WER?**

- **CER** = character-level Levenshtein edits (insertions + deletions + substitutions) ÷ reference characters.
- **WER** = the same over whitespace-separated words.
- Both sides are NFC-normalised and whitespace-folded. Case, punctuation, matras and ZWJ all count.
- The scores are **micro-averaged**: total edits ÷ total reference length, so long pages weigh more.
- The implementation is our own (`scripts/eval/metrics.py`), with no added dependency, and has unit tests.

**The dataset:**
- 16 synthetic documents (EN, HI, GU, EN+HI, EN+GU), each in 5 variants: native PDF, clean scan, degraded scan, PNG and JPEG q70. Scans are run with combined and true languages, giving 144 samples.
- Generated with a fixed seed, so regeneration is byte-identical. That was verified again in the final gate.

*Follow-up: "So your OCR is 99% accurate?"*
No. Those are clean, single-font synthetic pages with mild simulated degradation. The README calls them preliminary and says they make no claim about real documents. Their value is in catching regressions and finding the native-PDF problem, not in proving accuracy.

## Provenance, data integrity, partial results

**Q: How is provenance maintained?**

The chain is: block → page → run → document version (SHA-256) → stored bytes.
- **Block:** `id`, `sequence`, `extraction_method`, `bbox`, `source_location`, word boxes for OCR.
- **Run:** parser name and versions, `normalizer=identity@m2`, warnings, timings, attempts.
- **Never overwritten:** reprocessing creates run #2, `original_text` is kept, and `normalized_text` is a copy in M2. The copy is recorded as `normalization_applied: false`, so nothing implies normalisation happened.

**Q: How are partial results handled?**

- Each page records its OCR status: `not_needed`, `done`, `unavailable`, `failed` or `skipped_limit`.
- OCR problems while some text exists → the run is `partially_completed`, and the text is kept.
- No text at all → `failed`, with `ocr_unavailable` or `ocr_failed`.
- A Tesseract timeout on one page fails only that page.
- Pages, blocks and the final status are stored in **one transaction**, so a crash never leaves half a run.

## Security, uploads, concurrency

**Q: How are uploads secured?**

The flow is: stream to `var/tmp/<hex>.part` (0600, `O_EXCL | O_NOFOLLOW`) → enforce the size cap while streaming → compute SHA-256 → detect the type from magic bytes and ZIP structure.
- **Rejected at upload, with nothing stored:**
  - spoofed extensions
  - macro-enabled Office files
  - ZIP bombs: ZIP64, entry count, total uncompressed size and compression ratio are checked from the archive metadata before any entry is decompressed. The nested-archive check then reads the first 4 bytes of each entry, so no entry is ever fully decompressed during the check (`ingestion/sniff.py`)
  - image bombs: pixel counts are checked from the header
- **Other protections:**
  - stored by hash only, so no path traversal
  - cross-origin writes rejected before the body is read
  - error messages that never echo paths or document text
- SECURITY.md threats T1–T8 and T16 each have an end-to-end test.

*Follow-up: "No authentication?"*
By design for V1: one local user, and the server binds to `127.0.0.1` and warns otherwise. Exposing it on a network would need authentication first.

**Q: How does orphan cleanup avoid deleting files of uploads still in progress?**

An object is a candidate only if no `document_versions.storage_key` references it **and** it is older than `orphan_grace_seconds` (1 h).
- The reconciler first takes SQLite's write lock with a no-op `UPDATE`.
- An upload holds that lock from its INSERT, through the object move, to its commit. So the reconciler can never see an object that is between its move and its commit.
- It skips symlinks, directories and unexpected names, and never leaves `objects/`.
- Tested, including an upload paused between the move and the commit.

**Q: How do the concurrency limits work?**

- **Simultaneous uploads:** a counter in the ASGI middleware, guarded by a lock, answers `429` before reading any body. Default 4, which bounds temporary disk use to about 200 MB. A `finally` releases the slot on success, error, disconnect and cancellation.
- **Queue:** `max_queued_jobs` gives `503 queue_full`.
  - **Bug found:** a soak test found 12 runs accepted against a cap of 10. The capacity check ran outside the write lock, so concurrent requests all passed it.
  - **Fix:** check after the flush, under the write lock, for both upload and reprocess.
- **Workers:** `worker_concurrency` children at most (2 on the reference machine). A test checks this.

## Trade-offs and limitations

**Trade-offs accepted (proposed by the assistant, approved by me):**
- Every file is written to disk twice: Starlette's spool, then our staging file. A custom multipart parser was not worth it.
- DOCX files with embedded ZIP objects are rejected outright, which is safer than partial support.
- Garbled native text is kept next to the OCR text. Nothing is thrown away, at the cost of the consumer having to choose.
- No memory cap on macOS. This is documented, and other limits serve as the backstop.

**Remaining limitations:**
- No language detection or normalisation yet (M3).
- No extraction, entities or product UI (M4).
- In native PDF text, mixed-script lines come back as two lines.
- The OCR evaluation is synthetic only.
- Memory was measured on one machine, for the job child and Tesseract only; the API process was not measured.
- Single instance, localhost only.

*Follow-up: "What would you do next?"*
- **M3:** script and language detection, and normalisation that keeps the original text.
- **The native-vs-OCR choice:** pick the better source per page, using `native_text_quality` and OCR confidence.
- **Real-world evaluation:** a small, consented set of real scans before making any accuracy claim.
