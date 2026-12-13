import { resolve } from "node:path";
import { defineConfig, devices } from "@playwright/test";

// End-to-end tests run against the real backend (fresh, migrated, throwaway data dir).
const E2E_DATA_DIR = resolve(import.meta.dirname, "../var/e2e");

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: false,
  workers: 1, // specs share one backend DB and run in file order; dashboard.spec needs it empty, so it must sort first
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: "http://127.0.0.1:5173", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `rm -rf "${E2E_DATA_DIR}" && uv run alembic upgrade head && uv run python -m app`,
      cwd: "../backend",
      env: { SAARTHI_DATA_DIR: E2E_DATA_DIR, SAARTHI_PORT: "8000" },
      url: "http://127.0.0.1:8000/api/health",
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "npm run dev",
      url: "http://127.0.0.1:5173",
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
