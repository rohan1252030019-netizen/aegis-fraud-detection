import { expect, test } from "@playwright/test";

/**
 * Live monitoring smoke coverage.
 *
 * The Playwright dev server runs with NEXT_PUBLIC_DEMO_MODE=true, so this route
 * must be explicit that live telemetry requires a backend connection and must
 * never substitute synthetic events, outbox counters or evidence rows.
 */
test.describe("Live monitoring", () => {
  test("renders the heading and never fabricates live telemetry in demo mode", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    const response = await page.goto("/live-monitoring", {
      waitUntil: "domcontentloaded",
    });
    expect(response?.status(), "HTTP status for /live-monitoring").toBeLessThan(400);

    await expect(page.getByRole("heading", { level: 1 }).first()).toHaveText(
      /live monitoring/i
    );
    await expect(page.getByText(/Demo mode is enabled/i)).toBeVisible();
    await expect(
      page.getByText(/no synthetic live telemetry is shown/i)
    ).toBeVisible();
    await expect(page.getByText(/Recent tenant events/i)).toHaveCount(0);
    await expect(page.getByText(/Snapshot is stale/i)).toHaveCount(0);

    expect(pageErrors, "uncaught page errors on /live-monitoring").toEqual([]);
  });
});
