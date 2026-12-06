import { expect, test } from "@playwright/test";

test("dashboard shows live data from the real API", async ({ page }) => {
  const statsResponse = page.waitForResponse((r) => r.url().endsWith("/api/stats"));
  await page.goto("/");
  expect((await statsResponse).status()).toBe(200);

  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  const activity = page.getByRole("region", { name: "Activity" });
  await expect(activity.getByText("Documents")).toBeVisible();
  await expect(page.getByText("No documents have been uploaded yet.")).toBeVisible();

  const system = page.getByRole("region", { name: "System" });
  await expect(system.getByText(/^ok \(schema [0-9a-f]+\)$/)).toBeVisible();
  // OCR line reflects whatever the machine really has; it must never be blank.
  await expect(system.getByText(/Tesseract|unavailable/)).toBeVisible();
});

test("unknown routes show the not-found page", async ({ page }) => {
  await page.goto("/does-not-exist");
  await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
});
