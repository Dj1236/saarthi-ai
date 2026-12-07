# SYNTHETIC OCR fixtures

Every file here is synthetic. `<lang>.png` and `<lang>.jpg` (en, hi, gu) are Chromium renders of the exact text in `<lang>.truth.txt`, set in the committed Noto fonts (`data/fonts`, OFL-1.1). Regenerate them from the repo root with `node scripts/fixtures/ocr_fixtures.mjs`.

They are clean, single-font renders. Use them to check that OCR runs; they say nothing about real-world accuracy. Accuracy is measured in `docs/evaluation/`.
