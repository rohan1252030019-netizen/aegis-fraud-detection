import { expect, test } from "@playwright/test";

/**
 * Route smoke tests in demo mode.
 *
 * Each route must render without an unhandled error, must expose its heading,
 * and must keep the persistent UNVALIDATED_RISK_INDEX disclosure visible so an
 * analyst is never shown a bare score without its caveat.
 */
const ROUTES: Array<{ path: string; heading: RegExp }> = [
  { path: "/dashboard", heading: /overview/i },
  { path: "/alerts", heading: /security alerts/i },
  { path: "/accounts", heading: /account/i },
  { path: "/transactions", heading: /transaction ledger/i },
  { path: "/cases", heading: /case management/i },
  { path: "/graph", heading: /graph network/i },
  { path: "/models", heading: /model intelligence/i },
  { path: "/audit", heading: /audit trail/i },
  { path: "/health", heading: /system health/i },
  { path: "/live-monitoring", heading: /live monitoring/i },
  { path: "/simulator", heading: /streaming simulator/i },
  { path: "/data-import", heading: /data ingestion/i },
];

for (const route of ROUTES) {
  test(`renders ${route.path} in demo mode`, async ({ page }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    const response = await page.goto(route.path, { waitUntil: "domcontentloaded" });
    expect(response?.status(), `HTTP status for ${route.path}`).toBeLessThan(400);

    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 }).first()).toHaveText(route.heading);

    // The disclosure chip is mounted once in the dashboard shell. In demo mode
    // the same caveat is carried by the demo banner instead, so accept either.
    const liveDisclosure = page.getByRole("note", { name: /risk index disclosure/i });
    const demoDisclosure = page.getByText(/scores are unvalidated risk indexes/i);
    await expect(liveDisclosure.or(demoDisclosure).first()).toBeVisible();

    expect(pageErrors, `uncaught page errors on ${route.path}`).toEqual([]);
  });
}

test("demo banner is visible so synthetic data is never mistaken for live", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page.getByText(/demo mode/i).first()).toBeVisible();
});

test("login page renders without trapping demo users", async ({ page }) => {
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();
  await expect(page.getByLabel("Email")).toBeVisible();
  await expect(page.getByLabel("Password")).toBeVisible();
});
