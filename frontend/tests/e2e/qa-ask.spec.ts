import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** NFR-10: no serious or critical axe violations. Not a compliance claim. */
async function expectNoSeriousAxeViolations(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  const serious = violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
}

test("without a model, a question returns the passages it found and no answer (M6)", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto("/documents");
  await page.getByLabel("Choose files").setInputFiles({
    name: "levy-notice.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Levy notice\n\nThe quarterly dumbledore levy is Rs. 75 per household."),
  });
  await expect(page.locator(".upload-list .pill", { hasText: "completed" })).toBeVisible({ timeout: 60_000 });

  await page.goto("/ask");
  await expectNoSeriousAxeViolations(page);
  await page.getByLabel("Question").fill("What is the dumbledore levy?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText(/answer model is unavailable/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/dumbledore levy is Rs\. 75/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Answer" })).toHaveCount(0);
  await expectNoSeriousAxeViolations(page);

  await page.getByLabel("Question").fill("qwxzyvplk");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("The documents do not contain enough evidence to answer this question.")).toBeVisible({
    timeout: 30_000,
  });
});
