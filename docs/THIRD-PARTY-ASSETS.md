# Third-Party Assets and Licences

This covers what lockfiles do not: native engines, trained data, local models, browsers and CI actions. Each was verified individually on 2026-12-06. Package dependencies are listed in [DEPENDENCIES.md](DEPENDENCIES.md), which is generated and policy-checked in CI.

None of these assets is committed to the repository.

## OCR engine and trained data

| Asset | Version | Licence | Source | How verified |
|---|---|---|---|---|
| Tesseract OCR | 5.5.5 (macOS dev), Ubuntu 24.04 package (CI) | Apache-2.0 | Homebrew `tesseract`; `github.com/tesseract-ocr/tesseract` | Homebrew formula licence; GitHub licence API → `Apache-2.0` |
| Leptonica (Tesseract image library) | 1.87.0 | BSD-2-Clause | Homebrew `leptonica` | Homebrew formula licence |
| `eng.traineddata` | Tesseract 5.5.5 formula, 4 113 088 bytes | Apache-2.0 | Homebrew `tesseract` (tessdata_fast) | Bundled with the Apache-2.0 formula |
| `hin.traineddata` | tessdata_fast 4.1.0, 1 122 751 bytes | Apache-2.0 | Homebrew `tesseract-lang` → `github.com/tesseract-ocr/tessdata_fast` | Formula licence `Apache-2.0`; GitHub licence API on `tessdata_fast` → `Apache-2.0` |
| `guj.traineddata` | tessdata_fast 4.1.0, 1 418 394 bytes | Apache-2.0 | as above | as above |
| CI language packs | `tesseract-ocr-{eng,hin,guj}` (Ubuntu 24.04) | Apache-2.0 | Ubuntu archive | CI prints each package's `/usr/share/doc/*/copyright` header in the backend job log |

SHA-256 of the local trained data (Homebrew):

```
7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2  eng.traineddata
4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825  hin.traineddata
fa69658614b4946a9afae8853d67e0689838803dfa3d12c2e35ec53ee6f8df34  guj.traineddata
```

`tesseract-lang` installs all ~160 tessdata_fast languages (686 MB). Only `eng`, `hin` and `guj` are used.

**Installed is not the same as supported.** Hindi and Gujarati OCR quality is measured on representative documents in Milestones 2–3 (EVALUATION-PLAN). `/api/health` only reports that the data files are present.

## Fonts (fixture generation only; committed in PR 2.5, not used at runtime)

| Asset | Release | Licence | How verified |
|---|---|---|---|
| Noto Sans Devanagari | `NotoSansDevanagari-v2.007` (github.com/notofonts/devanagari) | OFL-1.1 | GitHub licence API → `OFL-1.1`; `OFL.txt`: "Copyright 2022 The Noto Project Authors" |
| Noto Sans Gujarati | `NotoSansGujarati-v2.106` (github.com/notofonts/gujarati) | OFL-1.1 | GitHub licence API → `OFL-1.1`; `OFL.txt`: "Copyright 2022 The Noto Project Authors" |

The font files and their licence texts are committed together under `data/fonts/` (`OFL-NotoSansDevanagari.txt`, `OFL-NotoSansGujarati.txt`), downloaded from `github.com/notofonts/notofonts.github.io` (hinted TTF). The version strings in the files say `Version 2.007` and `Version 2.106`. SHA-256:
- `NotoSansDevanagari-Regular.ttf`: `4e3c66638958c3e2ab5d37f47a8deb89fffeb7be9985c665a519bbc7ba762313`
- `NotoSansGujarati-Regular.ttf`: `9b5a7aaeeb649a2e75a49d8b006a1f87db1b61c0df3b001609f4e0725d88dbf6`

They render the SYNTHETIC OCR test images in `backend/tests/fixtures/ocr/` (`scripts/fixtures/ocr_fixtures.mjs`).

## Local language model (optional, disabled by default)

| Asset | Licence | Source | How verified |
|---|---|---|---|
| Ollama runtime 0.40.16 | MIT | Homebrew; `github.com/ollama/ollama` | GitHub licence API → `MIT` |
| `qwen3:4b-instruct-2507-q4_K_M` (ID `0edcdef34593`, 2.5 GB) | Apache-2.0 | Already pulled on the dev machine before this project; no download made | `ollama show <model> --license` → Apache License 2.0 |

The application never downloads models. The LLM provider is off unless `SAARTHI_LLM_*` settings enable it (Milestone 4). CI never uses it.

## Browsers (testing and fixture generation only)

| Asset | Licence | Notes |
|---|---|---|
| Playwright 1.65.2 + Chromium build | Apache-2.0 (Playwright); BSD-3-Clause with third-party notices (Chromium) | Installed with `npx playwright install chromium` (~150 MB); never shipped |

## Telemetry note

FastAPI 0.165 depends on `opentelemetry-api`. The project installs no OpenTelemetry SDK or exporter, so the API is a no-op and sends nothing anywhere. NFR-2 (offline operation) holds.

## CI actions (pinned by commit SHA)

| Action | Version | Licence |
|---|---|---|
| actions/checkout | v7.0.1 | MIT |
| actions/setup-node | v7.2.0 | MIT |
| actions/upload-artifact | v7.0.2 | MIT |
| astral-sh/setup-uv | v10.4.2 | MIT |
