/**
 * End-to-end Playwright verification for ML Alert / Cluster -> Case -> Briefing -> Audit journey.
 * Usage:
 *   $env:PW_PATH = Join-Path $env:TEMP "pw-capture\node_modules\playwright"
 *   node scripts/verify_cases_journey.mjs
 */
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
const pwPath = process.env.PW_PATH || path.join(process.env.TEMP || "/tmp", "pw-capture", "node_modules", "playwright");
const { chromium } = require(pwPath);

async function runJourney(baseUrl, tag) {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const pageErrors = [];
  page.on("pageerror", (e) => pageErrors.push(e.message));

  try {
    // 1. Login
    await page.goto(`${baseUrl}/login`, { waitUntil: "networkidle" });
    await page.fill('input[type="email"], input[name="email"]', "investigator@aegis.local");
    await page.fill('input[type="password"], input[name="password"]', "AegisLocal#2026");
    await page.click('button[type="submit"]');
    await page.waitForURL((u) => !u.pathname.includes("/login"), { timeout: 15000 });

    // 2. Score a FRAUD replay sample on Live ML Scoring (IEEE-CIS)
    await page.goto(`${baseUrl}/live-scoring`, { waitUntil: "networkidle" });
    await page.click('button:has-text("IEEE-CIS")');
    await page.waitForTimeout(800);
    // Select first FRAUD replay sample if present in select
    const fraudVal = await page.evaluate(() => {
      const sel = document.querySelector("select");
      if (!sel) return null;
      const opt = Array.from(sel.options).find((o) => /fraud/i.test(o.text));
      return opt ? opt.value : null;
    });
    if (fraudVal) {
      await page.selectOption("select", fraudVal);
    }
    await page.click('button:has-text("Score Event")');
    await page.waitForSelector('text=/Flagged Alert|Below Threshold/i', { timeout: 15000 });

    // Click Create case (or confirm Open case link if already created from an earlier run)
    const createBtn = page.locator('button:has-text("Create case")').first();
    if (await createBtn.count()) {
      await createBtn.click();
    }
    const openLink = page.locator('a:has-text("Open CASE-ML-")').first();
    await openLink.waitFor({ state: "visible", timeout: 10000 });
    const caseNumber = (await openLink.textContent())?.replace(/^Open\s+/i, "").trim();
    console.log(`[${tag}] Step 2.1 Live Scoring -> Case link: ${caseNumber}`);

    // Open the case in /cases
    await openLink.click();
    await page.waitForURL((u) => u.pathname.includes("/cases"), { timeout: 15000 });
    await page.waitForSelector(`text=${caseNumber}`, { timeout: 10000 });
    const caseBody = await page.textContent("body");
    if (!/ML Score/i.test(caseBody) || !/Replay \/ Demo Data/i.test(caseBody)) {
      throw new Error(`[${tag}] Missing ML Score or Replay badge on /cases`);
    }

    // 3. Update status, assign, add note, generate briefing
    await page.selectOption("#case-status-select", "INVESTIGATING");
    await page.fill("#case-assignee-input", "lead-analyst@aegis.local");
    await page.click('button:has-text("Save Status / Assignee")');
    await page.waitForSelector('text=/Case status and assignment saved/i', { timeout: 10000 });

    await page.fill('input[aria-label="Investigation note"]', `Verified ${caseNumber} in Playwright`);
    await page.click('button:has-text("Add Note")');
    await page.waitForSelector(`text=Verified ${caseNumber} in Playwright`, { timeout: 10000 });

    await page.click('button:has-text("Generate Briefing"), button:has-text("Regenerate Briefing")');
    await page.waitForSelector('text=/VERIFIED \\(/i', { timeout: 15000 });
    console.log(`[${tag}] Step 2.2 Case status/assignee/note + Briefing VERIFIED`);

    // 4. Graph -> Create case from cluster
    await page.goto(`${baseUrl}/graph`, { waitUntil: "networkidle" });
    const clBtn = page.locator('button:has-text("Create case from cluster")').first();
    if (await clBtn.count()) {
      await clBtn.click();
    }
    const clOpen = page.locator('a:has-text("Open CASE-CL-")').first();
    await clOpen.waitFor({ state: "visible", timeout: 10000 });
    console.log(`[${tag}] Step 2.3 Graph Cluster -> Case link: ${(await clOpen.textContent())?.trim()}`);

    // 5. Audit Trail verification
    await page.goto(`${baseUrl}/audit`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1000);
    const auditTxt = await page.textContent("body");
    for (const action of ["CASE_CREATED_FROM_ML_ALERT", "CASE_UPDATED", "CASE_BRIEFING_GENERATED", "CASE_CREATED_FROM_ML_CLUSTER"]) {
      if (!auditTxt.includes(action)) {
        throw new Error(`[${tag}] Missing audit action ${action} on /audit`);
      }
    }
    console.log(`[${tag}] Step 2.4 Audit Trail verified all 4 case actions | pageErrors=${pageErrors.length}`);
    if (pageErrors.length > 0) {
      throw new Error(`[${tag}] Page errors: ${pageErrors.join(" | ")}`);
    }
  } finally {
    await browser.close();
  }
}

(async () => {
  await runJourney("http://localhost:3000", "localhost");
  await runJourney("http://127.0.0.1:3000", "127.0.0.1");
  console.log("PLAYWRIGHT_CASES_JOURNEY_ALL_PASSED");
})();
