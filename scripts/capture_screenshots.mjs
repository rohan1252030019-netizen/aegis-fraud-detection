/**
 * Capture UI screenshots of the running AEGIS web console (http://127.0.0.1:3000).
 *
 * Usage:
 *   $env:PW_PATH="$env:TEMP\pw-capture\node_modules\playwright"
 *   node scripts/capture_screenshots.mjs
 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const pwPath =
  process.env.PW_PATH ||
  path.join(process.env.TEMP || "/tmp", "pw-capture", "node_modules", "playwright");
const { chromium } = require(pwPath);

const BASE_URL = process.env.AEGIS_WEB_URL || "http://localhost:3000";
const EMAIL = process.env.AEGIS_DEV_EMAIL || "investigator@aegis.local";
const PASSWORD = process.env.AEGIS_DEV_PASSWORD || "AegisLocal#2026";
const OUT_DIR = path.resolve("docs/assets");

fs.mkdirSync(OUT_DIR, { recursive: true });

async function main() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();

  page.on("response", (res) => {
    if (res.url().includes("/auth/login")) {
      console.log("Auth login response:", res.status(), res.url());
    }
  });

  // 1. Login via the real login form
  await page.goto(`${BASE_URL}/login`, { waitUntil: "networkidle" });
  await page.waitForTimeout(1000); // ensure Next.js dev hydration attaches form onSubmit
  await page.locator('input[type="email"], input[name="email"]').fill(EMAIL);
  await page.locator('input[type="password"], input[name="password"]').fill(PASSWORD);
  await page.locator('button[type="submit"]').click();
  try {
    await page.getByText(/Security & Fraud Overview/i).first().waitFor({ state: "visible", timeout: 45000 });
  } catch (err) {
    const alertText = await page.locator('[role="alert"]').allInnerTexts();
    throw new Error(`Login failed or did not redirect. URL=${page.url()} alerts=${JSON.stringify(alertText)}`, { cause: err });
  }
  await page.waitForLoadState("networkidle");

  // 2. Live Scoring (IEEE-CIS replay FRAUD row)
  await page.goto(`${BASE_URL}/live-scoring`, { waitUntil: "networkidle" });
  await page.getByText("Card Payment (IEEE-CIS)").click();
  const txSelect = page.locator("#replay-tx-select");
  await txSelect.waitFor({ state: "visible", timeout: 15000 });
  await page.waitForFunction(() => {
    const sel = document.querySelector("#replay-tx-select");
    return sel && Array.from(sel.options).some((o) => o.text.includes("FRAUD"));
  });
  const fraudVal = await txSelect.evaluate((sel) => {
    const opt = Array.from(sel.options).find((o) => o.text.includes("FRAUD"));
    return opt ? opt.value : sel.options[0]?.value;
  });
  if (fraudVal) {
    await txSelect.selectOption(fraudVal);
  }
  await page.getByRole("button", { name: /Score Event/i }).click();
  await page.getByText(/Top Feature Attributions/i).waitFor({ state: "visible", timeout: 20000 });
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: path.join(OUT_DIR, "screenshot-live-scoring.png"), fullPage: true });

  // 3. Alerts page with Live ML Scored Alerts populated
  await page.goto(`${BASE_URL}/alerts`, { waitUntil: "networkidle" });
  const mlAlertsHeading = page.getByText(/Live ML Scored Alerts/i);
  await mlAlertsHeading.waitFor({ state: "visible", timeout: 15000 });
  await page.getByRole("button", { name: /Inspect/i }).first().waitFor({ state: "visible", timeout: 15000 });
  await mlAlertsHeading.scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(OUT_DIR, "screenshot-ml-alerts.png"), fullPage: false });

  // 4. Graph page with Mule Clusters panel showing a cluster
  await page.goto(`${BASE_URL}/graph`, { waitUntil: "networkidle" });
  const clustersHeading = page.getByText(/Flagged Mule & Shared-Attribute Clusters/i);
  await clustersHeading.waitFor({ state: "visible", timeout: 15000 });
  await page.locator('svg[aria-label^="Cluster graph for"] circle').first().waitFor({ state: "visible", timeout: 15000 });
  await clustersHeading.scrollIntoViewIfNeeded();
  await page.waitForTimeout(800); // allow D3 force layout to settle cleanly
  await page.screenshot({ path: path.join(OUT_DIR, "screenshot-mule-clusters.png"), fullPage: false });

  // 5. Models page with cross-dataset benchmarks, BAF disparity (5.16% vs 1.46%), and warning banner
  await page.goto(`${BASE_URL}/models`, { waitUntil: "networkidle" });
  const disparityTitle = page.getByText(/BAF Age-Group Fairness Disparity/i);
  await disparityTitle.waitFor({ state: "visible", timeout: 15000 });
  await page.getByText(/5\.16%/).waitFor({ state: "visible", timeout: 15000 });
  await page.getByText(/Benchmark Caveats/i).scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(OUT_DIR, "screenshot-model-benchmarks.png"), fullPage: false });

  // 6. Batch CSV Scoring with data/sample/baf_sample.csv
  await page.goto(`${BASE_URL}/batch-scoring`, { waitUntil: "networkidle" });
  await page.getByLabel(/Upload CSV file/i).setInputFiles(path.resolve("data/sample/baf_sample.csv"));
  await page.getByText(/Schema Ready/i).waitFor({ state: "visible", timeout: 10000 });
  await page.getByRole("button", { name: /Run Batch Scoring/i }).click();
  await page.getByRole("button", { name: /Download Scored CSV/i }).waitFor({ state: "visible", timeout: 30000 });
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: path.join(OUT_DIR, "screenshot-batch-scoring.png"), fullPage: true });

  await browser.close();
  console.log("Captured 5 screenshots to", OUT_DIR);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
