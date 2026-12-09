import { expect, test } from "@playwright/test";

/**
 * RBAC reflection tests.
 *
 * The console only *reflects* permissions; FastAPI still enforces them. These
 * tests prove a VIEWER is never shown an enabled mutation control and never
 * sees administrator-only surfaces, and that an ADMIN does.
 *
 * `/auth/me` is intercepted so the identity is deterministic without a live
 * backend; everything else falls through to the demo fixtures.
 */
function viewer() {
  return {
    id: "viewer-user",
    email: "viewer@demo.aegis.local",
    full_name: "Viewer Analyst",
    role: "VIEWER",
    org_id: "demo-org-0001",
  };
}

function admin() {
  return {
    id: "admin-user",
    email: "admin@demo.aegis.local",
    full_name: "Admin Analyst",
    role: "ADMIN",
    org_id: "demo-org-0001",
  };
}

test.describe("VIEWER role", () => {
  test.beforeEach(async ({ page }) => {
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(viewer()) })
    );
  });

  test("cannot mutate the model registry", async ({ page }) => {
    await page.goto("/models");
    await expect(page.getByText(/administrator access required/i)).toBeVisible();
    const activations = page.getByRole("button", { name: /activate|approve|rollback/i });
    const count = await activations.count();
    for (let i = 0; i < count; i += 1) {
      await expect(activations.nth(i)).toBeDisabled();
    }
  });

  test("is excluded from the audit chain", async ({ page }) => {
    await page.goto("/audit");
    await expect(page.getByText(/viewers are intentionally excluded|permission|role/i).first()).toBeVisible();
    const seal = page.getByRole("button", { name: /checkpoint|export/i }).first();
    if (await seal.count()) {
      await expect(seal).toBeDisabled();
    }
  });

  test("is named as a viewer in the shell", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page.getByText(/viewer/i).first()).toBeVisible();
  });
});

test.describe("ADMIN role", () => {
  test.beforeEach(async ({ page }) => {
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(admin()) })
    );
  });

  test("sees the model registry and the current organisation", async ({ page }) => {
    await page.goto("/models");
    await expect(page.getByText(/administrator access required/i)).toHaveCount(0);
    await expect(page.getByText(/org demo-org|demo-org-0001/i).first()).toBeVisible();
  });
});
