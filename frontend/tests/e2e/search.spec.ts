import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** NFR-10: no serious or critical axe violations. Not a compliance claim. */
async function expectNoSeriousAxeViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  const serious = violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
}

test("an uploaded document is searchable, then gone after delete (M5)", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto("/documents");
  await page.getByLabel("Choose files").setInputFiles({
    name: "ward-notice.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("वार्ड कार्यालय सूचना\n\nThe quarterly zebracrossing inspection is on 14 March."),
  });
  await expect(page.locator(".upload-list .pill", { hasText: "completed" })).toBeVisible({ timeout: 60_000 });

  await page.goto("/search");
  await expectNoSeriousAxeViolations(page);
  await page.getByLabel("Search text").fill("zebracrossing inspection");
  await page.getByRole("button", { name: "Search" }).click();
  const results = page.getByRole("region", { name: "Results" });
  await expect(results.getByRole("link", { name: "ward-notice.txt" })).toBeVisible();
  await expect(results.getByText(/14 March/)).toBeVisible();
  await expectNoSeriousAxeViolations(page);

  await results.getByRole("link", { name: "ward-notice.txt" }).click();
  await expect(page.getByRole("region", { name: "Search index" }).getByText("Indexed", { exact: true })).toBeVisible();
  await expectNoSeriousAxeViolations(page);
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete document" }).click();
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();

  await page.goto("/search?q=zebracrossing");
  await expect(page.getByText("No indexed passage contains these words.")).toBeVisible();
});
