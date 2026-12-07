// Renders the SYNTHETIC OCR test images in backend/tests/fixtures/ocr/ (PR 2.5, AC-2.5.1).
// Text is set in the committed Noto fonts (data/fonts, OFL-1.1) by Playwright Chromium,
// so Indic shaping is correct on any OS. Run from the repo root:
//   node scripts/fixtures/ocr_fixtures.mjs
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const require = createRequire(resolve(root, "frontend/package.json"));
const { chromium } = require("@playwright/test");

const font = (name) => pathToFileURL(resolve(root, "data/fonts", `${name}-Regular.ttf`)).href;
export const SAMPLES = {
  en: { font: "NotoSansDevanagari", lines: ["Invoice INV-2026-001", "Total due 500 INR"] },
  hi: { font: "NotoSansDevanagari", lines: ["चालान संख्या 2026", "कुल राशि पाँच सौ रुपये"] },
  gu: { font: "NotoSansGujarati", lines: ["ભરતિયું નંબર 2026", "કુલ રકમ પાંચસો રૂપિયા"] },
};

const out = resolve(root, "backend/tests/fixtures/ocr");
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1000, height: 260 } });
for (const [lang, { font: name, lines }] of Object.entries(SAMPLES)) {
  await page.setContent(`<!doctype html><meta charset="utf-8"><style>
    @font-face { font-family: F; src: url("${font(name)}"); }
    body { margin: 40px; background: #fff; color: #000; font: 48px/1.6 F; }
  </style>${lines.map((l) => `<div>${l}</div>`).join("")}`);
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: `${out}/${lang}.png` });
  await page.screenshot({ path: `${out}/${lang}.jpg`, type: "jpeg", quality: 90 });
  writeFileSync(`${out}/${lang}.truth.txt`, lines.join("\n") + "\n");
}
await browser.close();
