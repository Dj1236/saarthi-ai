import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const INVOICE_PDF = resolve(import.meta.dirname, "../../../data/evaluation/ocr/en-invoice.native.pdf");

/** NFR-10: no serious or critical axe violations. Not a compliance claim. */
async function expectNoSeriousAxeViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
}

// OCR + extraction on a real backend needs more than the 30 s default.
test.describe.configure({ timeout: 120_000 });

async function uploadAndOpen(page: Page, name: string, buffer: Buffer, mimeType: string) {
  await page.goto("/documents");
  await page.getByLabel("Choose files").setInputFiles({ name, mimeType, buffer });
  await expect(page.locator(".upload-list .pill", { hasText: "completed" })).toBeVisible({ timeout: 90_000 });
  await page.getByRole("link", { name: "open" }).first().click();
  await page.getByRole("link", { name: "Extract fields" }).click();
}

async function runSchema(page: Page, schema: RegExp) {
  await page.getByLabel("Schema").selectOption({ label: (await page.getByRole("option", { name: schema }).textContent()) ?? "" });
  await page.getByRole("button", { name: "Run extraction" }).click();
  await expect(page.getByText(/^Extraction completed/)).toBeVisible({ timeout: 60_000 });
}

test("invoice PDF: extract, select a field, see its block highlighted, accept it (e2e 1, AC-4.5)", async ({ page }) => {
  await uploadAndOpen(page, "invoice.pdf", readFileSync(INVOICE_PDF), "application/pdf");
  await runSchema(page, /^invoice v1/);
  const grounded = page.locator("tbody tr[tabindex]").filter({ has: page.locator("q") }).first();
  await expect(grounded).toBeVisible();
  const quote = (await grounded.locator("q").textContent()) ?? "";
  await grounded.focus();
  await page.keyboard.press("Enter");
  const highlighted = page.locator(".block--highlight");
  await expect(highlighted).toBeVisible();
  await expect(highlighted).toBeFocused();
  await expect(highlighted).toContainText(quote);
  await expectNoSeriousAxeViolations(page);
  await grounded.getByRole("button", { name: /^Accept / }).click();
  await expect(grounded.getByText("accepted")).toBeVisible();
});

test("missing and ambiguous fields show those statuses (e2e 2)", async ({ page }) => {
  const letter = "Date: 01/02/2026\nDate: 05/02/2026\nNothing else is written here.";
  await uploadAndOpen(page, "two-dates.txt", Buffer.from(letter), "text/plain");
  await runSchema(page, /^letter v1/);
  const row = (path: string) => page.locator("tbody tr[tabindex]").filter({ has: page.getByRole("rowheader", { name: path, exact: true }) });
  await expect(row("letter_date").getByText("ambiguous")).toBeVisible();
  await expect(row("subject").getByText("missing")).toBeVisible();
  await expect(row("subject").getByRole("button", { name: /^Accept / })).toBeDisabled();
  await expect(page.getByText(/Candidates:/)).toBeVisible();
});

test("create a schema; an invalid one shows inline errors (e2e 5)", async ({ page }) => {
  await page.goto("/schemas");
  await expect(page.getByRole("cell", { name: "invoice", exact: true }).first()).toBeVisible();
  await expectNoSeriousAxeViolations(page);
  const editor = page.getByLabel("Schema JSON");
  await editor.fill(JSON.stringify({ name: "e2e_bad", version: 1, document_type: "x", fields: [{ name: "mode", type: "enum", labels: ["Mode"] }] }));
  await page.getByRole("button", { name: "Save schema" }).click();
  await expect(page.getByRole("alert")).toContainText("invalid_schema");
  await expect(page.getByRole("alert").locator("li code").first()).toContainText("fields");
  await editor.fill(JSON.stringify({ name: "e2e_receipt", version: 1, document_type: "receipt", fields: [{ name: "amount", type: "number", required: true, labels: ["Amount"] }] }));
  await page.getByRole("button", { name: "Save schema" }).click();
  await expect(page.getByRole("cell", { name: "e2e_receipt" })).toBeVisible();
});
