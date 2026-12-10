// Step 1 of the OCR evaluation dataset (PR 2.6, D3): renders every SYNTHETIC document in
// scripts/eval/documents.json to a native PDF with Playwright Chromium and the committed
// Noto fonts. Timestamps are overwritten (same length) so reruns are byte-identical.
// Run from the repo root:  node scripts/eval/gen_pdfs.mjs [outDir] [spec.json]
// The M4 extraction set (gen_extract_dataset.py) passes its own spec file.
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../..");
const require = createRequire(resolve(root, "frontend/package.json"));
const { chromium } = require("@playwright/test");

const out = resolve(process.argv[2] ?? resolve(root, "data/evaluation/ocr"));
mkdirSync(out, { recursive: true });
const { documents } = JSON.parse(readFileSync(process.argv[3] ? resolve(process.argv[3]) : resolve(here, "documents.json"), "utf8"));
const font = (name) => pathToFileURL(resolve(root, "data/fonts", `${name}-Regular.ttf`)).href;
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const browser = await chromium.launch();
const page = await browser.newPage();
for (const doc of documents) {
  await page.setContent(`<!doctype html><html lang="${doc.language}"><meta charset="utf-8"><style>
    @font-face { font-family: Deva; src: url("${font("NotoSansDevanagari")}"); }
    @font-face { font-family: Guj; src: url("${font("NotoSansGujarati")}"); }
    body { margin: 0; font: 13pt/1.7 Deva, Guj; color: #000; }
    p { margin: 0 0 4pt; }
  </style><body>${doc.lines.map((l) => `<p>${esc(l)}</p>`).join("")}</body></html>`);
  await page.evaluate(() => document.fonts.ready);
  const pdf = await page.pdf({ format: "A5", margin: { top: "16mm", bottom: "16mm", left: "14mm", right: "14mm" } });
  // Latin-1 round trip keeps every byte; replace dates with a fixed one of equal length.
  const fixed = Buffer.from(
    pdf.toString("latin1").replace(/\(D:\d{14}/g, "(D:20260101000000"),
    "latin1",
  );
  writeFileSync(resolve(out, `${doc.id}.native.pdf`), fixed);
}
await browser.close();
console.log(`wrote ${documents.length} native PDFs to ${out}`);
