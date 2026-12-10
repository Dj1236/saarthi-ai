import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** NFR-10: axe finds no serious or critical violations. This is not a compliance claim. */
async function expectNoSeriousAxeViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  const serious = violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
}

async function upload(page: Page, name: string, body: string, mimeType = "text/plain") {
  await page.goto("/documents");
  await page.getByLabel("Choose files").setInputFiles({ name, mimeType, buffer: Buffer.from(body) });
}

test("library and detail pass axe, and a run's pages show language-tagged text", async ({ page }) => {
  await page.goto("/");
  await expectNoSeriousAxeViolations(page);
  await upload(page, "gujarati-note.txt", "આ એક ગુજરાતી ફકરો છે જેમાં પૂરતા અક્ષરો છે.\n\nThis is an English paragraph with enough letters.");
  await expect(page.locator(".upload-list .pill", { hasText: "completed" })).toBeVisible({ timeout: 60_000 });
  await expectNoSeriousAxeViolations(page);
  await page.getByRole("link", { name: "open" }).click();
  await expect(page.getByRole("heading", { name: "gujarati-note.txt" })).toBeVisible();
  await expect(page.locator('[lang="gu"]').first()).toBeVisible();
  await expectNoSeriousAxeViolations(page);
});

test("a refused upload and a failed run show their error states (e2e 3)", async ({ page }) => {
  await upload(page, "program.pdf", "MZ\x90\x00 this is not a pdf", "application/pdf");
  await expect(page.getByRole("alert")).toContainText("Upload refused");
  await expect(page.getByRole("alert")).toContainText(/unsupported_file_type|extension_mismatch/);

  await upload(page, "broken.pdf", "%PDF-1.4\nthis is not really a pdf\n", "application/pdf");
  await expect(page.locator(".upload-list .pill", { hasText: "failed" })).toBeVisible({ timeout: 60_000 });
  await page.getByRole("link", { name: "open" }).first().click();
  const run = page.getByRole("region", { name: "Latest run" });
  await expect(run.getByText("failed", { exact: true })).toBeVisible();
  await expect(run.locator(".warn")).toContainText("malformed_pdf");
  await expectNoSeriousAxeViolations(page);
});

test("reprocess adds a second run to the history (e2e 4)", async ({ page }) => {
  await upload(page, "reprocess-me.txt", "A short English text that is processed twice for the history.");
  await expect(page.locator(".upload-list .pill", { hasText: "completed" })).toBeVisible({ timeout: 60_000 });
  await page.getByRole("link", { name: "open" }).click();
  await page.getByRole("button", { name: "Reprocess" }).click();
  const history = page.getByRole("region", { name: "Run history" });
  await expect(history.getByText("#1")).toBeVisible();
  await expect(history.getByText("#2")).toBeVisible();
  await expect(history.getByText("completed")).toHaveCount(2, { timeout: 60_000 });
});
