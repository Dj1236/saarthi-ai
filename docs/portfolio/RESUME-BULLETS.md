# Saarthi AI: résumé bullets

Rules for using these:
- Every number comes from a committed file named in [PROJECT-SUMMARY.md](PROJECT-SUMMARY.md) or [M4-ACCEPTANCE.md](../acceptance/M4-ACCEPTANCE.md).
- The project is **not deployed** and has **no users**. All accuracy figures are from **synthetic, unreviewed** data.
- It was built with **AI coding assistance (Claude Code) under my specification, direction and review**. Say so. GitHub records no formal PR reviews, so claim none.
- Do not claim prompt-injection immunity, identity verification, production readiness or accessibility compliance.

## Version 1: concise (recommended)
- Directed the AI-assisted build of a local-first, ₹0 multilingual document-intelligence platform (FastAPI, SQLite/Alembic, Tesseract, React).
  - It turns English, Hindi and Gujarati PDFs, scans, Word files and images into schema-validated fields.
  - Every value is tied to its exact source span.
- Designed evidence-first extraction:
  - A value is accepted only with a verified page, block and span quote.
  - Anything weaker becomes `missing`, `ambiguous`, `invalid` or `needs_review`.
  - An optional local LLM (Ollama) passes the same grounding, schema and ambiguity gates.
- Built reproducible synthetic evaluations for OCR, language and extraction. They found 4 defects, all fixed with regression tests:
  - prompt-injection prose changing rule-based output;
  - values crossing reflowed line ends;
  - a misread OCR total accepted;
  - an LLM picking one of two conflicting values.

  Precision went from 288/300 to 299/309 and recall from 288/317 to 299/317, with 36/36 correct abstentions (synthetic, preliminary).
- Isolated parsing, OCR and extraction in killable child processes under a 2 GiB memory cap, with timeouts, retries, cancellation and crash recovery. Masked Aadhaar-like numbers, PAN and phone numbers by default across the API, UI, logs and evaluation reports.

## Version 2: one line
Directed the AI-assisted build of a local, ₹0 document-extraction platform for English, Hindi and Gujarati, with evidence-verified fields, an optional grounded local LLM and reproducible synthetic evaluations.
