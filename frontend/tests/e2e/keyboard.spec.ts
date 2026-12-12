import { expect, test } from "@playwright/test";

/** M7 accessibility: Search and Ask work with the keyboard alone (no mouse events). */
test("search and ask are usable with the keyboard only (M7)", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto("/documents");
  await page.getByLabel("Choose files").setInputFiles({
    name: "kb-notice.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Keyboard notice\n\nThe quarterly snarkhunt permit costs Rs. 90."),
  });
  await expect(page.locator(".upload-list .pill", { hasText: "completed" })).toBeVisible({ timeout: 60_000 });

  await page.goto("/search");
  await page.getByLabel("Search text").focus();
  await page.keyboard.type("snarkhunt permit");
  await page.keyboard.press("Enter");
  const link = page.getByRole("region", { name: "Results" }).getByRole("link", { name: "kb-notice.txt" });
  await expect(link).toBeVisible();
  await link.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "kb-notice.txt" })).toBeVisible();

  await page.goto("/ask");
  await page.getByLabel("Question").focus();
  await page.keyboard.type("What does the snarkhunt permit cost?");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Ask" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByText(/answer model is unavailable/)).toBeVisible({ timeout: 30_000 });
  const passages = page.getByText(/Passages searched/);
  await passages.focus();
  await expect(passages).toBeFocused();
});
