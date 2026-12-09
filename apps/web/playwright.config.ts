import { defineConfig, devices } from "@playwright/test";

/**
 * Browser smoke suite.
 *
 * Runs against a dev server with `NEXT_PUBLIC_DEMO_MODE=true` so every route is
 * reachable without a live FastAPI backend. This is deliberately separate from
 * `scripts/run_playwright_e2e.py`, which orchestrates the full live stack
 * (PostgreSQL + FastAPI + production build) and must keep working unchanged.
 */
const PORT = Number(process.env.AEGIS_E2E_PORT || 3100);
// Use `localhost` (not 127.0.0.1): Next 16 blocks cross-origin dev resources
// requested from a different host name, which would break hydration.
const BASE_URL = process.env.AEGIS_E2E_BASE_URL || `http://localhost:${PORT}`;

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  reporter: [["list"]],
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
  webServer: {
    command: `npm run dev -- --port ${PORT}`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
    env: {
      NEXT_PUBLIC_DEMO_MODE: "true",
    },
  },
});
