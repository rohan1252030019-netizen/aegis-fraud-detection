import path from "node:path";
import { expect, test } from "@playwright/test";

/**
 * Real frontend-to-backend E2E (no demo mode, no mocked API).
 * Run with:
 *   AEGIS_LIVE_E2E=1 AEGIS_LIVE_ACCOUNT_ID=... ... npx playwright test -c playwright.live.config.ts
 */
const LIVE_MODE = process.env.AEGIS_LIVE_E2E === "1";
const ADMIN_EMAIL = process.env.AEGIS_LIVE_ADMIN_EMAIL || "live.admin@aegis.local";
const ADMIN_PASSWORD = process.env.AEGIS_LIVE_ADMIN_PASSWORD || "";
const ACCOUNT_ID = process.env.AEGIS_LIVE_ACCOUNT_ID || "";
const TX_ID = process.env.AEGIS_LIVE_TX_ID || "";
const SHOT_DIR =
  process.env.AEGIS_LIVE_SHOT_DIR ||
  path.resolve(__dirname, "../../../../docs/v3/evidence");

test.describe("Live stack E2E (real API, no demo mode)", () => {
  test.skip(
    !LIVE_MODE || !ADMIN_PASSWORD || !ACCOUNT_ID,
    "Set AEGIS_LIVE_E2E=1, AEGIS_LIVE_ADMIN_PASSWORD and AEGIS_LIVE_ACCOUNT_ID to run"
  );

  test("login, live monitoring, risk history, simulator and SSE are backed by real API data", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const text = msg.text();
        if (!text.includes("favicon")) consoleErrors.push(text);
      }
    });

    // 1. Real login (no demo redirect / synthetic auth).
    await page.goto("/login", { waitUntil: "domcontentloaded" });
    await page.fill("#email", ADMIN_EMAIL);
    await page.fill("#password", ADMIN_PASSWORD);
    await page.click("button[type='submit']");
    await page.waitForURL("**/dashboard", { timeout: 30_000 });
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
    await expect(page.getByText(/DEMO MODE/i)).toHaveCount(0);

    // 2. Live monitoring: tenant snapshot + entity timeline from real outbox/evidence.
    await page.goto("/live-monitoring", { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { level: 1 }).first()).toHaveText(
      /live monitoring/i
    );
    await expect(page.getByText(/Demo mode is enabled/i)).toHaveCount(0);
    await expect(page.getByText(/Recent tenant events/i)).toBeVisible();
    await expect(page.getByText(new RegExp(TX_ID || ACCOUNT_ID)).first()).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByText(/SSE connected/i)).toBeVisible({ timeout: 20_000 });
    await page.screenshot({
      path: path.join(SHOT_DIR, "2026-12-18-live-monitoring.png"),
      fullPage: true,
    });

    await page.getByLabel("Entity ID").fill(ACCOUNT_ID);
    await page.getByRole("button", { name: /Load timeline/i }).click();
    await expect(page.getByText(/Events \(/i).last()).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(/Evidence \(/i).last()).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(new RegExp(TX_ID || ACCOUNT_ID)).last()).toBeVisible();

    // 3. Accounts: real risk history assembled from persisted investigations/alerts/monitoring.
    await page.goto("/accounts", { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { level: 1 }).first()).toHaveText(
      /monitored accounts/i
    );
    await page.getByLabel("Search accounts").fill(ACCOUNT_ID);
    const row = page.getByRole("row", { name: new RegExp(ACCOUNT_ID) }).first();
    await expect(row).toBeVisible({ timeout: 20_000 });
    await row.getByRole("button", { name: /Risk/i }).click();
    await expect(page.getByText(/Account risk history/i).first()).toBeVisible({ timeout: 20_000 });
    await expect(page.getByText(new RegExp(ACCOUNT_ID)).first()).toBeVisible();
    await expect(page.getByText(/Risk timeline \(/i)).toBeVisible();
    await expect(page.getByText(/Continuous ML review/i).first()).toBeVisible();
    await expect(page.getByText(/Monitoring \(OPERATIONAL\)/i)).toBeVisible();
    await page.screenshot({
      path: path.join(SHOT_DIR, "2026-12-18-live-account-risk-history.png"),
      fullPage: true,
    });

    // 4. Simulator page: real create/pause/stop through the backend API.
    await page.goto("/simulator", { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { level: 1 }).first()).toHaveText(
      /streaming simulator/i
    );
    await expect(page.getByText(/Demo mode is enabled/i)).toHaveCount(0);
    await expect(page.getByText(/Simulator status/i)).toBeVisible();
    await expect(page.getByText(/OPERATIONAL/).first()).toBeVisible();
    const runName = `e2e-sim-${Date.now()}`;
    await page.getByLabel("Name").fill(runName);
    await page.getByLabel("Total events").fill("3");
    await page.getByLabel("Batch size").fill("1");
    await page.getByRole("button", { name: /Start run/i }).click();
    await expect(page.getByText(runName)).toBeVisible({ timeout: 20_000 });
    await page.getByRole("button", { name: /Pause/i }).first().click();
    await expect(page.getByText(/PAUSED/).first()).toBeVisible({ timeout: 20_000 });
    await page.getByRole("button", { name: /Stop/i }).first().click();
    await expect(page.getByText(/STOPPED/).first()).toBeVisible({ timeout: 20_000 });
    await page.screenshot({
      path: path.join(SHOT_DIR, "2026-12-18-live-simulator.png"),
      fullPage: true,
    });

    expect(pageErrors, "uncaught page errors").toEqual([]);
    expect(consoleErrors, "console errors on live pages").toEqual([]);
  });
});
