import { defineConfig, devices } from "@playwright/test";

/**
 * Live-stack E2E configuration (no demo mode, no mocked API).
 * Requires an already-running real API and production Next.js server.
 */
const BASE_URL = process.env.AEGIS_LIVE_BASE_URL || "http://localhost:3000";

export default defineConfig({
  testDir: "./tests/e2e",
  testMatch: "**/live-stack.spec.ts",
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["line"]],
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
