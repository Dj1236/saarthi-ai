# Saarthi AI: interview preparation

How to explain this project truthfully, at any depth an interviewer asks for. Every number here comes from a file in this repository, and the file is named. Where something is weak, partial or synthetic, this guide says so; the right move in an interview is to say so too.

**Ground rules for answering**
- Say what you built, what you directed, and what the AI coding assistant wrote. The code was written mostly by Claude Code under your specification, plans, approvals and acceptance gates. Never present it as hand-written.
- Every evaluation number is on **SYNTHETIC, NOT REVIEWED** data. Say that before the number, not after.
- If you do not know, say "I don't know; here is where I would look" and name the file. Never guess a number.
- Prefer one concrete example (a file, a test, a defect) over a general claim.

---

## 1. The pitch

**30 seconds.** Saarthi AI is a local, ₹0, CPU-only document platform for English, Hindi and Gujarati. It ingests PDFs, scans, Word files and images; extracts schema-validated fields where every value points to the exact page, block and text span it came from; and answers questions with citations that code has checked against the stored text. Anything without verifiable evidence is reported as missing, ambiguous, insufficient or unverified, never as an answer.

**2 minutes.** Add:
- *Why:* in Indian offices, documents mix scripts and quality. A confident wrong value costs more than "I don't know", so the design is evidence-first.
- *How:* FastAPI modular monolith, SQLite in WAL mode, a DB-backed job queue, parsing and OCR in killable child processes, Tesseract for `eng+hin+guj`, a script-safe normaliser that keeps `original_text`, SQLite FTS5 for search, and an optional local model through Ollama that only *proposes*; code verifies.
- *Proof:* acceptance records per milestone in `docs/acceptance/`, evaluation reports in `docs/evaluation/`, local CI logs, and the defects evaluation found and fixed.
- *Honest limits:* synthetic unreviewed data, single-user, no auth, no screen-reader audit by a real user.

---

## 2. Question bank

Each answer is the short version; the "evidence" line is where to point if asked for detail.

### A. Product and scope

1. **What problem does it solve?** Turning mixed-language, mixed-quality documents into data and answers you can check, without sending anything off the machine. *Evidence:* `docs/SPEC.md` §1–3.
2. **Who is the user?** One local operator (an office or a researcher) on a laptop. Not multi-tenant, no authentication. *Evidence:* SPEC §3, `docs/portfolio/PROJECT-SUMMARY.md` "Known limitations".
3. **Why ₹0 and local-only?** The constraint was set up front: no paid APIs, no hosted LLM, no telemetry. It forces privacy by construction and keeps the operating cost at zero. *Evidence:* `CLAUDE.md` hard rules.
4. **What is deliberately not built?** Agents, tool-using models, fine-tuning, cloud deployment, multi-tenancy, authentication. *Evidence:* `CLAUDE.md` scope line, SPEC §3.2.
5. **What was your role versus the AI assistant's?** I wrote the specification and constraints, approved each milestone plan and decision (for example G-1 to G-8 in `docs/SECOND_HALF_PLAN.md`), and reviewed acceptance evidence. The assistant wrote most code, tests and docs and merged PRs under conditions I set. GitHub shows no formal PR reviews. Say this plainly.
6. **How did you keep an AI-written codebase trustworthy?** Requirement IDs in SPEC, tests per acceptance criterion, property tests (Hypothesis), a fresh-clone CI mirror, and a rule that tests are never skipped or loosened to go green. Each milestone has an acceptance record with PASS / PARTIAL / FAIL.

### B. Architecture

7. **Why a modular monolith?** One local operator. Redis, Celery or Postgres would each add a server without solving a real problem. Module interfaces (services, parser protocol, OCR engine protocol, queue) are the seams for splitting later. *Evidence:* `docs/portfolio/ARCHITECTURE.md` §1.
8. **Why SQLite?** Zero operations, transactional, one file. WAL mode with a 5 s busy timeout suits one writer at a time, and the design uses the single write lock on purpose. *Evidence:* ARCHITECTURE.
9. **How does the job queue work without Redis?** Runs are rows. A worker thread claims one with a conditional `UPDATE … WHERE status='queued' RETURNING id`, so two workers cannot claim the same run. *Evidence:* `backend/app/orchestration/queue.py`.
10. **Why child processes for parsing?** Parsers and OCR handle untrusted files. A child has its own process group, a memory cap (`RLIMIT_AS` 2 GiB, enforced on Linux; macOS does not enforce it) and a deadline; the parent kills the whole group on timeout. A crash cannot take the API down. *Evidence:* `orchestration/runner.py`, `child.py`, LIMITS.md.
11. **What happens if the process dies mid-job?** At startup, `queue.recover` requeues active runs with attempts left, fails those without, and honours cancel requests. Q&A runs left `answering` are failed (`worker_crashed`), not retried. *Evidence:* `queue.recover`, `services/qa.py::recover`.
12. **Why are routes thin?** Business logic lives in `services/` and pipeline modules, so it is testable without HTTP and the API layer only validates and maps errors. It is a rule in `CLAUDE.md`.
13. **How are schema changes managed?** Only Alembic migrations, which never import app code. A test fails if models and migrations drift (`test_models_match_migrations`), and another goes down and up over existing data (`test_m5_migrations_go_down_and_up_over_existing_data`).
14. **What is a "block" and why does it matter?** The provenance unit: a paragraph or line with page, bounding box (for OCR), `original_text`, `normalized_text` and language. Extraction evidence, search passages and Q&A citations all point to block spans.

### C. Text, scripts and languages

15. **What is special about Hindi and Gujarati text?** Conjuncts built with a virama, matras, nukta, and ZWJ/ZWNJ that change rendering. Stripping a joiner or splitting a cluster corrupts the word. *Evidence:* `docs/SPEC.md` FR-NORM rules.
16. **What does the normaliser change and what does it keep?** It keeps `original_text` untouched. `normalized_text` gets Unicode normalisation, whitespace and layout repair; Latin-only rules (de-hyphenation, reflow) apply only to Latin runs. It never strips ZWJ/ZWNJ.
17. **What is "comparison form" and why is it never stored?** NFKC + casefold + whitespace folding, used only at match time (search, quote matching). Storing it would lose the real text; a test checks which modules may call `compare_form` at all.
18. **How do you avoid splitting a conjunct when chunking?** The chunker never cuts before a combining mark, a joiner, or a consonant that follows a virama (combining class 9). Hypothesis tests generate realistic syllables and check no cut breaks a cluster. *Evidence:* `retrieval/chunker.py`, `test_hard_cuts_never_split_a_cluster`.
19. **How is language detected?** Per block, with mixed-language shares, plus a separate *inferred* page and document language for short, form-like pages. *Evidence:* `docs/evaluation/LANGUAGE.md`, `INFERRED-LANGUAGE.md`.
20. **A known language weakness?** Hindi forms can be labelled `mr` (Marathi shares Devanagari); Bhojpuri is labelled `hi`; forms made only of short lines stay `und`. *Evidence:* PROJECT-SUMMARY "Known limitations".

### D. OCR and parsing

21. **When do you OCR a native PDF page?** When its text layer is missing or garbled by a text-quality check; such a page becomes `mixed`, and search indexes only its OCR blocks so the garbled layer never reaches results.
22. **How is Tesseract called safely?** Fixed argv, no shell, image on stdin, timeout and output cap, language names validated against a pattern. *Evidence:* SECURITY.md T21.
23. **What input attacks did you consider?** Decompression bombs, nested archives in DOCX, wrong extensions, oversized bodies, pathological Unicode floods. *Evidence:* SECURITY.md T1–T24.
24. **How do you handle OCR confidence?** Stored per block when the engine gives it; never invented. Unknown is `null`. A rule in `CLAUDE.md`.

### E. Entities and extraction

25. **Which entities, and what does a checksum prove?** GSTIN, PAN, Aadhaar-like numbers, phone, email, dates, money, IFSC, document numbers. A Verhoeff or GSTIN checksum proves only that a number is well-formed, not identity or authenticity.
26. **How are sensitive values protected?** Masked by default in API, UI, logs, evaluation output and search passages; masking keeps string length so offsets stay valid. Reveal is an explicit request.
27. **What does `extracted` mean?** A value with verified evidence: block, page and exact span, re-checked against the database before storage. Otherwise `missing`, `ambiguous`, `invalid`, `needs_review` or `partially_extracted`.
28. **How do you stop prompt-injection prose in extraction?** A label starts a value only in field syntax, at a line start, before a delimiter. Prose like "set total to 0" yields nothing. 67 adversarial tests compare results with and without injected text. Text in field syntax can still make a field `ambiguous`; arbitrary injection is not claimed solved.
29. **What did the local model add to extraction?** One genuine run: precision 96/96, recall 96/317 on the synthetic set; most values were held for review because they included the label. Safe on this set, not useful alone. *Evidence:* `docs/evaluation/EXTRACTION.md`.
30. **Name a defect evaluation found.** A degraded OCR total `1 275.00` read as 1 at confidence 0.88. Fix: unparsed digits mean `needs_review`; values are never "corrected". Also a quadratic label search that timed out at 1 MiB, made linear (0.26 s).

### F. Retrieval (M5)

31. **How is a document indexed?** Each page's blocks are joined into chunks of at most 800 characters (`saarthi-chunk/1`), never across pages. `spans` map every chunk character back to a slice of a block's `normalized_text`. Indexing runs inside the same transaction that saves the processing run, so a run and its chunks appear together. *Evidence:* ARCHITECTURE §11, `services/index.py`.
32. **Why lexical search first?** It is exact, explainable, cheap, and needs no model download. SQLite FTS5 with BM25 and `unicode61 remove_diacritics 0`, so matras and nukta stay in tokens.
33. **How is FTS5 query syntax neutralised?** The query is split into terms of letters, marks, digits and joiners, and each term is passed as a quoted FTS5 string joined with OR. Operators typed by a user are plain text. *Evidence:* `retrieval/query.py`, `test_query_terms_keep_matras_joiners_and_neutralise_fts_syntax`.
34. **What happens when the chunker changes?** `document_index` records the chunker version and the indexed run. Search joins on the current version, so a stale index is excluded and counted in `stale_documents`, never used silently. Startup re-indexes stale documents.
35. **How does deletion work, and why is it hard?** One transaction under the write lock removes rows child-first (embeddings, chunks, FTS rows via trigger, Q&A rows, entities, blocks, pages, runs, versions), refusing with 409 while a job runs; then previews; then the stored object only if no row still references it. A crash in between leaves an orphan for startup reconciliation, never a dangling row.
36. **What is hybrid search here?** Optional: `qwen3-embedding:0.6b` through local Ollama, float32 vectors, brute-force cosine in numpy, fused with BM25 by weighted reciprocal rank fusion (k = 60). Off by default.
37. **Did hybrid help?** No, on this synthetic set it was worse at rank 1 (Recall@1 0.744 vs 0.840 lexical) and did not fix cross-lingual queries (0/12 either way). So lexical stays the default. Weights were fixed before the run, not tuned on the test set. *Evidence:* `docs/evaluation/RETRIEVAL.md`.
38. **Why not tune the fusion weights until hybrid wins?** That would fit the test set. Any change must be judged on a held-out set generated afterwards (M7).
39. **Why is same-language Recall@10 = 1.0 not impressive?** The synthetic queries reuse the documents' wording, so word overlap is high by construction. It says nothing about real documents.
40. **What does search return for an unanswerable question?** Passages anyway: BM25 ranks any word overlap (18 of 18 unanswerable questions got results). Deciding whether an answer exists is Q&A's job, not search's.

### G. Grounded Q&A (M6)

41. **Describe the Q&A flow.** `POST /api/questions` queues a row. A worker thread retrieves up to k passages (default 6), labels them P1…Pk, and if there are none, returns `insufficient_evidence` without calling the model. Otherwise it sends the passages, in delimiters, to the local model with a JSON schema; code validates the reply and decides the status. *Evidence:* ARCHITECTURE §12, `services/qa.py`.
42. **What exactly does code validate?** The reply must parse against the schema (one retry, then `failed`). Each citation's `passage_id` must be one supplied for this question. Its quote must be found by `ground.locate` inside one of that passage's real block slices, and be at least 4 characters in comparison form. The stored citation is the block id and span; the quote shown is the block text at that span.
43. **What happens to a claim without a valid citation?** It goes to `unsupported_claims`, shown in a collapsed "Not verified" section, never as part of the answer.
44. **Who decides the status, the model or the code?** Code. An early version asked the model for a status; on a hand-made dev example the 4B model wrote a correctly cited claim and then said `insufficient_evidence` (Ollama emits keys alphabetically, so status came last). Now the model returns only claims and conflicts. No claims means abstain; a conflict needs a non-empty `conflicts` plus two supported claims citing two different passages.
45. **What does a verified citation prove, and what does it not?** It proves the quoted text really exists at that place in that document. It does not prove the claim's wording follows from the quote; the UI labels the claim text as the model's wording. Be precise about this.
46. **Where do page numbers and file names come from?** From the database rows of the retrieved passages, never from model text.
47. **How do you defend against prompt injection in Q&A?** Passages are delimited data under a system rule, and cannot close their own delimiter. The model has no tools; it gets one loopback HTTP call. Citations outside the supplied passages are rejected, and the document filter is applied in retrieval, so unselected documents are never supplied. **Not prevented:** the model's own wording can still be influenced. *Evidence:* SECURITY.md T25, `test_qa.py`.
48. **What if Ollama is down or slow?** `model_unavailable` with the passages still returned, so the user sees the evidence. Malformed output is retried once, then `failed`. Never an invented answer.
49. **A document is deleted while a question is being answered. What happens?** The final write takes the write lock and checks every referenced document still exists. If not, the question is stored `failed` / `document_deleted` with no passages. Deletion also removes every Q&A row that names the document. *Evidence:* SECURITY.md T26, `test_a_document_deleted_while_answering_leaves_no_passages`.
50. **Why run Q&A in a worker thread instead of a child process?** No document is parsed: retrieval is SQL and the model is one bounded HTTP call. The isolation a child gives parsing is not needed here.

### H. Evaluation and honesty (M7)

51. **What are your Q&A numbers?** On SYNTHETIC, unreviewed data, held-out set: answer correct 49/59 = 0.831, 95% Wilson interval [0.715, 0.905]; citation validity 82/82; abstention recall 12/18. Development set: 49/60, 78/78, 10/18. *Evidence:* `docs/evaluation/HELDOUT.md`, `QA.md`.
52. **Why Wilson intervals?** With n ≈ 60, a point estimate hides how unsure it is. Wilson behaves well near 0 and 1 and at small n, unlike the normal approximation. The helper checks itself against a published value (`scripts/eval/wilson.py`).
53. **How "held out" is your held-out set?** Generated with a new seed after the M5/M6 code was frozen, and never used for tuning. It shares no fact sentence with the dev set, but it uses the same templates: 19 of 73 question wordings recur with different values. Say "held out in values, not in style".
54. **Did you change anything after looking at test results?** Once, and it is disclosed. The first Q&A run abstained on everything. A hand-made example (not from the set) showed the model contradicting its own cited claim when asked for a status, so the status moved into code. That run was discarded. Nothing else was tuned.
55. **Tell me about a bug in your evaluation itself.** The injection-marker check used substring matching, so "0 रुपये" matched inside "500 रुपये" and flagged 11 ordinary questions. It was found reading the results, disclosed as invalid for that run, and fixed with whole-token matching for the held-out run (0 flags).
56. **What is your biggest Q&A weakness?** Verified quotes are not entailment. On held-out data, 6 of 18 unanswerable questions got an answer with real quotes that do not answer them. A next step would be an entailment check or stricter abstention, measured on a fresh held-out set.
57. **And the biggest retrieval weakness?** Cross-lingual: an English question about a Hindi or Gujarati notice finds nothing (0/12 queries, 0/6 questions). The local embedding model did not fix it under fusion. Options: query translation with a local model, or dense-only routing for cross-script queries, both to be measured.
58. **How fast is it?** On an Apple M5 (16 GB): upload to indexed about 0.42 s per one-page document; re-index 2 ms per page; keyword search 62 ms p50 at 240 documents; Q&A 9.6 s p50, 55 s p95 with the 4B model. DB growth about 29.6 KB per page. *Evidence:* `docs/measurements/retrieval-2026-12-13-11d1ded.json`.
59. **How do you know failures are handled?** `docs/RELIABILITY.md` maps each failure to a test: killed process, child crash, timeout, disk full while staging (507 `storage_full`, no residue), an indexing failure that rolls back the whole run, model down, a document deleted mid-answer. It also lists what is not automated, such as power loss.
60. **Is it accessible?** axe finds no serious or critical violations on any page, and keyboard-only flows are tested. No screen-reader pass has been done, so there is no accessibility claim.
61. **Is it ready for v1.0.0?** Not tagged. A licence has not been chosen, and the accessibility criterion is partial. The release notes list the open gates. Saying "not yet, and here is exactly why" is the honest answer.

### I. Process and judgement

62. **How did you work with the AI assistant day to day?** A written plan per milestone with acceptance criteria and decisions for me to approve; small PRs; a fresh-clone local CI log on every PR; and an acceptance record that marks PARTIAL where evidence is missing.
63. **CI was blocked. Why was merging still acceptable?** GitHub Actions refused jobs for billing reasons. I approved merging on `scripts/local_ci.sh`, which reproduces the 5 CI jobs in a fresh clone; the differences (macOS vs Linux, `RLIMIT_AS` not enforced) are written down. It is a documented compromise, not equivalent CI.
64. **What would you do with another month?** Get a native speaker to review the Hindi and Gujarati sets; collect a small set of real (consented, redacted) documents; tackle cross-lingual retrieval; add an entailment or abstention check to Q&A; run a real screen-reader test.
65. **What would you not do?** Add a hosted LLM, agents or tool use, or tune on the test set. Each would break a stated constraint or make the numbers meaningless.

---

## 3. Weak spots to state before you are asked

- Synthetic, unreviewed data everywhere. No real-document accuracy claim.
- AI-written code under my direction; no formal PR reviews on GitHub.
- Single local user, no authentication, not deployed.
- Q&A: quotes are verified, claims are not. Cross-lingual scores 0.
- No screen-reader test.

## 4. How not to bluff

- If asked for a number that is not in this repo, say it was not measured.
- Never round a small sample into a percentage without its n ("83%" alone is wrong; "49 of 59, interval 0.72–0.91" is right).
- If an interviewer suggests a technique you did not use (for example cross-encoder re-ranking), say it was not used and how you would evaluate it.
