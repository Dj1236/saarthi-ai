# OCR evaluation metrics

Defined before measuring (EVALUATION-PLAN), and implemented in `scripts/eval/metrics.py` (our own code, with unit tests in `backend/tests/test_eval_metrics.py`).

- **Normalisation, applied to both texts:** Unicode NFC, then every run of whitespace becomes one space, and ends are trimmed. Nothing else is changed: case, punctuation, digits, matras, nukta and ZWJ/ZWNJ all count.
- **CER** = Levenshtein distance over characters (code points) ÷ reference characters.
- **WER** = Levenshtein distance over whitespace-separated tokens ÷ reference tokens.
- **Aggregation:** micro-averaged within each group (language × source × OCR languages): the sum of edits ÷ the sum of reference lengths. An empty reference has no defined rate and is never reported as 0%.
- **What is compared:**
  - For `native_pdf`, only blocks with `extraction_method=native_pdf` (the PDF's text layer), even if the page was also sent to OCR.
  - For every other source, only `ocr_tesseract` blocks.
  - Blocks are joined in the parser's reading order.
- **Routed to OCR:** pages with `needs_ocr=true`, as decided by the parser's quality check.
- **Latency:** wall-clock time of the parser call for one page: PDF render, image encode and Tesseract. It is measured in-process, not through the API and worker. Medians and maxima are reported, never means.
- **Failures:** samples where the parser raised a `PipelineError`. They are counted per group and excluded from CER and WER.
- **Run identity:** the results file records the date, the git SHA and whether the tree was dirty, the machine, and the Tesseract, pdfplumber, pypdfium2 and Pillow versions.
