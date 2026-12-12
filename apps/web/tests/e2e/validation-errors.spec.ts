import { expect, test } from "@playwright/test";

/**
 * Regression: a FastAPI 422 (validation error) must render as readable text.
 *
 * FastAPI's default `detail` for request validation is an *array* of error
 * objects. React throws "Objects are not valid as a React child" if that array
 * is rendered directly, which unmounts the page. This test serves a real
 * wrong-schema CSV response through the same route the console calls and
 * asserts the message is shown and the page stays interactive.
 */
test("wrong-schema CSV 422 renders as text without crashing", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await page.route("**/api/v1/upload/validate", (route) =>
    route.fulfill({
      status: 422,
      contentType: "application/json",
      body: JSON.stringify({
        detail: [
          {
            type: "value_error",
            loc: ["body", "file"],
            msg: "CSV is missing required columns: amount, timestamp",
            input: null,
          },
        ],
      }),
    })
  );

  await page.goto("/data-import");
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();

  await page.locator('input[type="file"]').setInputFiles({
    name: "wrong-schema.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("foo,bar\n1,2\n", "utf-8"),
  });

  // The array detail is flattened into readable text, not rendered as an object.
  await expect(page.getByText(/CSV is missing required columns/i)).toBeVisible();

  // The route is still mounted and interactive after the rejected upload.
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  expect(pageErrors, "uncaught page errors after a 422").toEqual([]);
});

test("object-shaped 422 detail (ML batch) also renders safely", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await page.route("**/api/v1/upload/validate", (route) =>
    route.fulfill({
      status: 422,
      contentType: "application/json",
      body: JSON.stringify({
        detail: {
          message: "CSV is missing required columns.",
          missing_columns: ["amount", "timestamp"],
          unknown_columns: ["foo"],
          expected_schema: ["transaction_id", "amount", "timestamp"],
        },
      }),
    })
  );

  await page.goto("/data-import");
  await page.locator('input[type="file"]').setInputFiles({
    name: "wrong-schema.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("foo,bar\n1,2\n", "utf-8"),
  });

  await expect(page.getByText(/missing required columns/i)).toBeVisible();
  expect(pageErrors, "uncaught page errors after an object-shaped 422").toEqual([]);
});
