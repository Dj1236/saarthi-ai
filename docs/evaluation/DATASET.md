# OCR evaluation dataset (SYNTHETIC)

Location: `data/evaluation/ocr/`. Everything in it is synthetic: names, numbers, IDs, phone numbers (`00000 …`) and addresses are invented. Each document's first line is the label `SYNTHETIC TEST DOCUMENT`, or its Hindi or Gujarati translation. Evaluation inputs are never used as unit-test fixtures.

## Documents

There are 16 single-page documents, defined in `scripts/eval/documents.json`:

| Language | Documents |
|---|---|
| en | invoice, letter, form, report |
| hi | invoice, letter, form, report |
| gu | invoice, letter, form, report |
| en+hi | invoice, letter |
| en+gu | invoice, form |

The ground truth is exactly the `lines` inserted into the HTML, copied into `<id>.truth.json`.

## Inputs per document (5 × 16 = 80)

| File | How it is made |
|---|---|
| `<id>.native.pdf` | Playwright Chromium prints the HTML on A5, in 13 pt Noto Sans Devanagari, with Noto Sans Gujarati as fallback (committed fonts, `data/fonts/`, OFL-1.1). The PDF timestamps are overwritten with a fixed date of the same length. |
| `<id>.scan-clean.pdf` | The native PDF rasterised by pypdfium2 at 300 DPI in grayscale, wrapped by Pillow as an image-only PDF. Pillow stores grayscale images as JPEG (`DCTDecode`) streams, as many scanners do. |
| `<id>.scan-degraded.pdf` | Rasterised at 150 DPI, then rotated by a seeded angle in [−1.5°, 1.5°], blurred (Gaussian radius 0.8) and blended with 8% seeded uniform noise. Image-only PDF. |
| `<id>.png` | The 300 DPI raster, lossless. |
| `<id>.jpg` | The 300 DPI raster as JPEG quality 70. |

`MANIFEST.json` lists the SHA-256 of every file.

## Regeneration (AC-2.6.1)

```sh
node scripts/eval/gen_pdfs.mjs [dir]
uv run --project backend python scripts/eval/gen_dataset.py [dir]
```

- **Seed:** 20260307, combined with the document id (`random.Random("<seed>:<id>")`).
- **Verified byte-identical on the build machine** (macOS, Apple M5): two full regenerations into separate directories gave identical files under `diff -r`, and a third regeneration into `data/evaluation/ocr/` left the committed files unchanged.
- **Not guaranteed across machines:** the bytes depend on the Chromium build that Playwright installs, the pypdfium2/PDFium build and the Pillow version. A different version may produce different, equally valid files. Regenerate the dataset and re-run the evaluation together, and compare against `MANIFEST.json` to see whether the inputs changed.
