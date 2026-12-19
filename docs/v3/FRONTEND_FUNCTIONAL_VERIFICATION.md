# AEGIS v3 - Frontend Functional & Visual Verification

**Date:** 2026-12-19  
**Scope:** `apps/web` production build verified in a real browser against the running local AEGIS API, ML inference service and SQLite dataset (no demo mode, no mocked API responses), plus the repository's demo-mode Playwright suite.  
**Overall result:** **PASS** for the live browser verification (14/14 routes, theme switcher, 17/17 interaction groups, 0 overflow findings at 360-1920px, 0 page errors, 0 console errors, 0 HTTP 5xx). No formal WCAG 2.2 certification or external accessibility audit was performed.

## 1. Environment

| Component | Value |
| :--- | :--- |
| Host | Windows, local laptop |
| Frontend | Next.js 16.5.0 production build (`output: standalone`), served by `node server.js` at `http://localhost:3000` with `NEXT_PUBLIC_API_URL=http://localhost:8000` and `NEXT_PUBLIC_DEMO_MODE=false` |
| API | FastAPI `uvicorn app.main:app` at `http://127.0.0.1:8000` (`ENV=dev`, `LLM_PROVIDER=none`, `DATABASE_URL=sqlite+aiosqlite:///./aegis.db`) |
| ML inference | FastAPI `uvicorn src.api.app:app` at `http://127.0.0.1:8080` |
| Feature flags (local `.env`) | `SIMULATOR_ENABLED=true`, `UNIFIED_INGESTION_ENABLED=true`, `LIVE_MONITORING_ENABLED=true`, `MULE_MONITORING_ENABLED=true`, `LIVE_MONITORING_SSE_SECONDS=3`, `LIVE_MONITORING_POLL_SECONDS=1` |
| Dataset (disposable/local) | `apps/api/aegis.db`: 50,253 accounts, 1,357,245 transactions, 170 alerts, 20 cases, 251+ audit events; backup at `%TEMP%\opencode\aegis-local-backup\aegis.db.pre-0014.bak` |
| Login | `investigator@aegis.local` / `AegisLocal#2026` (role `ADMIN`, org `0cde8a63-6bf2-41eb-a823-9422956dc24e`) |
| Browser automation | Host Python 3.13 `playwright` + installed Chromium (for `scripts/verify_frontend_redesign.py`); Node Playwright 1.65.2 for the repository's `@playwright/test` suites |

## 2. Build and quality gates

| Gate | Command | Result | Evidence |
| :--- | :--- | :--- | :--- |
| TypeScript | `npx tsc --noEmit` (in `apps/web`) | Exit 0, no errors | re-run after final source edits |
| ESLint | `npx eslint .` (in `apps/web`) | Exit 0, 0 errors, 15 warnings (all pre-existing hooks/exhaustive-deps warnings, unchanged count) | `docs/v3/evidence/frontend-redesign/eslint.log` |
| Unit tests | `npx vitest run` (in `apps/web`) | 13 files / 69 tests passed | `docs/v3/evidence/frontend-redesign/unit-tests.log` |
| Production build | `npm run build` (in `apps/web`, real API URL, demo off) | Exit 0 | `docs/v3/evidence/frontend-redesign/next-build.log` |
| Demo Playwright suite | `npx playwright test` (in `apps/web`, dev server on port 3100 with `NEXT_PUBLIC_DEMO_MODE=true`) | See section 5 | `docs/v3/evidence/frontend-redesign/playwright-demo.log` |
| Live backend browser verification | `python scripts/verify_frontend_redesign.py` (host Python 3.13) | See section 3 | `docs/v3/evidence/frontend-redesign/verification.json`, `verification-run.log` |
| Live-stack Playwright spec | `npx playwright test -c playwright.live.config.ts` with live env vars | See section 6 | `docs/v3/evidence/frontend-redesign/playwright-live-stack.log` |

## 3. Live backend browser verification (`scripts/verify_frontend_redesign.py`)

The script drives real Chromium against the production build on `http://localhost:3000` and the live API. It:

1. Captures the Login screen in light/dark and desktop/mobile.
2. Logs in through the real `POST /api/v1/auth/login` form.
3. Exercises the three-way ThemeSwitcher (Light / Dark / System), persistence across reload, and System resolving via `prefers-color-scheme` dark and light.
4. Captures every dashboard route in **light**, **dark**, **desktop (1440x900)** and **mobile (390x844)** and asserts: expected H1 present, zero horizontal document overflow, meaningful rendered content, no page errors, no console errors, no HTTP 5xx responses.
5. Sweeps responsive widths **360, 390, 768, 1024, 1366, 1440, 1920 px** in both themes for `/dashboard`, `/accounts`, `/cases`, `/live-monitoring`, `/simulator`, `/graph` and records any horizontal overflow.
6. Executes the interactive functional checks listed below.

### 3.1 Final run result

| Check | Result |
| :--- | :--- |
| Status | **PASS** |
| Routes checked | 14 / 14, all checks passed in light/dark x desktop/mobile (56 route captures + 4 login captures) |
| Theme switcher | PASS — switcher visible, Dark selected and persisted after reload, Light selected, System selected and resolved to dark/light from `prefers-color-scheme` |
| Interaction groups | 17 / 17 passed |
| Overflow findings (360-1920 px, both themes) | 0 |
| Uncaught page errors | 0 |
| Console errors | 0 |
| Failed requests (HTTP >= 500) | 0 |
| Generated at | 2026-12-19T07:57:50Z |
| Duration | 528.11 s |
| Screenshots captured | 60 (15 views x 2 themes x 2 viewports): 4 login + 56 route captures |
| Verification JSON | `docs/v3/evidence/frontend-redesign/verification.json` (`status: PASS`) |

The final run was executed against the final production build after all source edits (including the mobile Graph overlay fix, Accounts URL deep-link sync and filter-aware Audit empty state), with the API and ML services running locally.

### 3.2 Routes and headings

| Route | Navigation label | H1 preserved |
| :--- | :--- | :--- |
| `/dashboard` | Dashboard | Security & Fraud Overview |
| `/live-monitoring` | Live Monitoring | Live Monitoring |
| `/accounts` | Accounts | Monitored Accounts |
| `/transactions` | Transactions | Transaction Ledger |
| `/alerts` | Alerts | Security Alerts |
| `/cases` | Cases | Case Management & Investigation |
| `/graph` | Graph | Graph Network Correlation |
| `/live-scoring` | Live Scoring | Live ML Scoring |
| `/batch-scoring` | Batch Scoring | Batch CSV Scoring |
| `/simulator` | Simulator | Streaming Simulator |
| `/models` | Models | Model Intelligence & Lifecycle |
| `/data-import` | Data Import | Data Ingestion |
| `/audit` | Audit | Cryptographic Audit Trail |
| `/health` | System Health | System Health |
| `/login` | (unauthenticated) | Sign in to AEGIS |

### 3.3 Interactive checks (all real API-backed, no mocks)

| Area | Verified behaviour | Result |
| :--- | :--- | :--- |
| Login | Real form login returns 200 and lands on `/dashboard` | PASS |
| Mobile navigation | `Open navigation` opens the drawer; `Close navigation` closes it | PASS |
| Dashboard | Two Recharts charts render from live data (alert severity bars, account risk donut), 50,253 KPI present, priority investigations present | PASS |
| Accounts | Search, risk tabs (High/All), then row action `Risk` opens the account drawer showing "Account risk history · ACC_UI_0010" with live risk-history data; close control collapses the drawer | PASS |
| Transactions | Row click opens "Transaction details" dialog; "Flagged anomalies only" toggles to `aria-pressed=true` ("Showing flagged only") | PASS |
| Alerts | Row click opens alert detail dialog with Acknowledge / Resolve / Dismiss controls; search with no match shows "No matching alerts" empty state | PASS |
| Cases | Overview / Investigation results / Timeline tabs switch; Timeline shows "Case timeline", Investigation results shows "No investigation results yet" for the selected case | PASS |
| Graph | Account subgraph renders SVG; Zoom in / Fit graph to view controls and Risk legend present; clicking a node opens the Account details inspector dialog | PASS |
| Live Monitoring | Snapshot events/stream health card renders; timeline form accepts an entity ID, submits, and replaces the placeholder with a timeline result/empty state | PASS |
| Simulator | Created a real run (name `ui-redesign-*`, 2 events, batch 1); scoped run card transitions RUNNING -> Paused -> Resume from checkpoint -> Tick now -> Stop (STOPPED) through the API | PASS |
| Live Scoring | Selects "Mobile Wallet (PaySim)" scenario and "Score Event" returns a scoring result (SHAP attributions) | PASS |
| Models | 9 model cards render with live registry/lifecycle data; organization context line visible | PASS |
| Audit | 50 audit events loaded; row opens "Audit event details" dialog; search with no match shows "No audit events" empty state | PASS |
| System Health | Pipeline services card and "Re-check" button present from live pipeline health | PASS |
| Data Import | Guided stepper (Upload -> Validate -> ... -> Results) and file input present | PASS |
| Batch Scoring | File input and "Generalization & Synthetic Data Warning" present | PASS |
| Logout / login / password toggle | Sign out redirects to `/login`; Show/Hide characters toggles password input `type` (`password` -> `text` -> `password`); re-login returns 200 | PASS |

### 3.4 Deep interactive-control verification (`scripts/verify_frontend_controls.py`)

A second Playwright script complements the route/interaction sweep by executing mutation and workflow controls end-to-end against the real API/ML stack. **Final run on the final production build: PASS ? 16/16 checks** (`controls-verification.json`, `controls-run.log`; 171.77 s; the only console error is the expected HTTP 401 logged by the deliberate wrong-password login test). Key-state screenshots are in `docs/v3/evidence/frontend-redesign/controls/`.

| # | Check | Verified behaviour | Result |
| :--- | :--- | :--- | :--- |
| 1 | Login error handling | Wrong password returns HTTP 401 and renders the accessible alert "Invalid email or password." while staying on `/login`; the subsequent correct login lands on `/dashboard` | PASS |
| 2 | Sidebar collapse persistence | Collapse sidebar 264 px ? 76 px, stores `aegis-sidebar-collapsed=1`, persists after reload, Expand restores 264 px and clears storage | PASS |
| 3 | Profile menu and Quick Find | Profile menu shows email, ADMIN role, System health and Sign out and closes on toggle; Quick Find filters pages ("alerts" ? Security Alerts), Escape closes; typed non-account query routes to `/accounts?search=UI_0010` and seeds the account filter; `ACC_*` query routes to `/graph?account=ACC_UI_0010` with Focus set | PASS |
| 4 | Accounts deep link, risk tabs, pagination | `/accounts?search=ACC_UI` seeds the search box and returns matching rows; Next/Previous page moves 1?20 ? 21?40 of 50,268 and back; Critical tab shows only critical rows | PASS |
| 5 | Graph zoom, center, account link | 110-node subgraph; Zoom in 100% ? 130%, Reset zoom ? 100%, Fit graph ? 52%; node inspector opens; Center on Node closes the dialog and refetches around the node; View account navigates to `/accounts?search=<node>` where the filter is applied and rows match | PASS |
| 6 | Transactions filters | Flagged-only toggles on (`aria-pressed=true`) and off (`false`); account filter `ACC_1001` triggers the server query and returns 15 matching rows (first `TXN_9004`, ACC_1001 ? ACC_2042) | PASS |
| 7 | Alert triage | Acknowledge and Resolve on a real alert update via `PATCH /alerts/{id}` with success toasts and dialog status transitions (Acknowledged ? Resolved) | PASS |
| 8 | Case note and save controls | "Add Note" saves an investigator note (confirmation message, note visible in list and in the Timeline tab); "Save Status / Assignee" confirms success through the API | PASS |
| 9 | Live monitoring filter, timeline, details | Event-type filter updates the selection and keeps the sanitized heading/count; timeline for `SIM-ACC-121` renders `Events (1)` and Evidence; technical `<details>` expand; Refresh snapshot works | PASS |
| 10 | Simulator validation, controls, lifecycle | Empty name shows "Run name is required."; creates a real run; Apply controls changes TPS to 12 (confirmation + card shows `TPS 12`); Pause ? Resume from checkpoint ? Tick now ? Stop | PASS |
| 11 | Live scoring reset, scenario, score | Reset Preset restores the scenario payload; switching to "Account Onboarding (BAF)" loads the BAF payload (`credit_risk_score`); Score Event returns a SHAP result (100.0% sample score) | PASS |
| 12 | Batch scoring upload, results, download | Uploads a 3-row BAF CSV; real ML scoring renders "Rows scored" and Download Scored CSV produces `baf_scored.csv` | PASS |
| 13 | Data import upload ? pipeline | Uploads a 2-transaction CSV, validates via the API, runs the detection pipeline and renders "Pipeline Result Summary" / "Successfully processed" with no error state | PASS |
| 14 | Audit filters, verify, export, dialogs | Search `AUTH_LOGIN` filters rows; adding outcome FAILED (no matches) shows the filter-aware "No recorded audit events match?" empty state with a Reset filters action (restores 50 rows); outcome SUCCESS shows only success rows; Re-verify chain stays VERIFIED; Seal checkpoint dialog opens/cancels; Export manifest downloads `aegis-audit-manifest-<org>.json`; row details dialog opens | PASS |
| 15 | Models, health, dashboard refresh | Models cards load (9, 10 after refresh) and Refresh plus expanded provenance details work; Health Re-check keeps pipeline services visible; Dashboard Refresh keeps both charts and heading | PASS |
| 16 | Profile menu sign out | Sign out from the profile menu redirects to `/login`; re-login returns to `/dashboard` | PASS |

## 4. Themes, responsiveness and visual evidence

- **Light theme:** background `#F8FAFC`, surface `#FFFFFF`, primary `#2563EB`, primary text `#0F172A`, muted text `#64748B`, border `#E2E8F0`.
- **Dark theme:** background `#0F172A`, surface `#172033`, elevated `#1E293B`, primary `#60A5FA`, primary text `#F1F5F9`, muted text `#94A3B8`, border `#334155`.
- **System:** follows `prefers-color-scheme`; no theme flash on reload because the inline head script resolves the stored preference before paint.
- **Widths:** route sweeps captured at 1440x900 desktop and 390x844 mobile; overflow sweeps at 360, 390, 768, 1024, 1366, 1440, 1920 px found 0 horizontal page overflow. Tables scroll horizontally inside their own card when needed (e.g., dense audit transaction tables at mobile widths).
- **Visual review findings fixed during verification:**
  - Dashboard mobile overflow (107 px at 390 px; 137 px at 360 px) caused by long alert titles in a non-shrinking grid item -> added `min-w-0` to chart cards and alert rows plus `truncate`/`max-w-full` on titles; overflow now 0.
  - Accounts table clipped `Risk/Graph` actions at 1440 px -> reduced table cell padding to 12 px, removed row-height wrapping (`whitespace-nowrap`), rebalanced column widths; the table now fits the 1440 px content area with no internal scroll.
  - Select controls were stretching to full width because the wrapper was `w-full` -> added `containerClassName` sizing; Alerts toolbar and Audit/Live Monitoring/Graph selects are compact; mobile alert search and info hint sit on one row.
  - Recharts entry animations made screenshots/assistive snapshots show partial rings/bars -> charts now render with `isAnimationActive={false}`.
  - Accounts drawer showed two close icons -> removed the duplicate close button inside the embedded panel.
  - Graph initial blank canvas -> now shows an "Explore an account network" empty state; mobile Focus chip no longer collides with zoom controls (hidden counts on narrow screens, `max-w` constraint).
  - Audit KPI cards restyled to the 32 px KPI pattern; audit actor/entity/hash cells truncate with full-value tooltips to keep rows single-line.
  - Restored "Continuous ML review" decisions section in the Account risk history panel (the API returned `continuous_ml` but the panel was not rendering it; required by `live-stack.spec.ts`).
  - Accounts page ignored `/accounts?search=...` deep links, so Graph ? View account, Alert detail ? View account and the Quick Find fallback landed on an unfiltered list -> Accounts now reads the `search` query parameter (Suspense + `useSearchParams`) and keeps the filter in sync without an extra state effect.
  - Audit empty state claimed "The tenant chain is empty" even when filters matched nothing -> empty state is now filter-aware with a Reset filters action.

### 4.1 Screenshot index

All screenshots are full-page PNG captures of the final production build against live data:

- `docs/v3/evidence/frontend-redesign/light/desktop/{login,dashboard,accounts,transactions,alerts,cases,graph,live-scoring,batch-scoring,simulator,models,data-import,audit,health,live-monitoring}.png`
- `docs/v3/evidence/frontend-redesign/light/mobile/...` (same 15 files)
- `docs/v3/evidence/frontend-redesign/dark/desktop/...` (same 15 files)
- `docs/v3/evidence/frontend-redesign/dark/mobile/...` (same 15 files)
- Total: 60 route/login screenshots (15 views x 2 themes x 2 viewports).
- Deep-control evidence: `docs/v3/evidence/frontend-redesign/controls/` (11 screenshots: login error, Quick Find, alert triage, case note timeline, simulator controls, batch results, data-import validated/results, audit empty filter, audit seal dialog, models refreshed) plus `controls-verification.json` and `controls-run.log`.

## 5. Demo-mode Playwright suite (`npx playwright test`)

Runs the repository's `apps/web/tests/e2e` suite against a Next.js dev server on port 3100 with `NEXT_PUBLIC_DEMO_MODE=true` (`playwright.config.ts`):

- 12 route smoke tests (all dashboard routes including live-monitoring, simulator, data-import).
- Sanitised demo banner visibility test.
- Login page accessibility test.
- RBAC tests for VIEWER (model registry actions disabled, audit excluded, viewer named in shell) and ADMIN (sees registry and organisation).
- Validation-error rendering tests (CSV 422 and object-shaped 422 detail).
- Live monitoring demo test (explicit "Demo mode is enabled", never fabricates telemetry).
- `live-stack.spec.ts` is skipped in this configuration by design (it requires `AEGIS_LIVE_E2E=1` and live credentials).

**First run:** 20 passed, 1 failed, 1 skipped. The failure was `smoke.spec.ts: login page renders without trapping demo users`: `getByLabel("Password")` became a strict-mode violation because the redesigned login's show/hide toggle had `aria-label="Show password"`, which Playwright matches as a second "Password" label.

**Fix:** renamed the toggle's accessible labels to `Show characters` / `Hide characters` (the `<label htmlFor="password">Password</label>` remains the only "Password" label). No test was modified.

**Re-test:** the previously failing login test passed (`playwright-demo-login-retest.log`).

**Full re-run on the final tree:** **21 passed, 1 skipped, 0 failed** (exit 0, 1.5 min). The skipped test is the env-gated `live-stack.spec.ts`; every smoke route, the demo banner, login page, RBAC and validation-error test passes. Log: `playwright-demo.log`.

## 6. Live-stack Playwright spec (`playwright.live.config.ts`)

`apps/web/tests/e2e/live-stack.spec.ts` was also executed against the production build on `http://localhost:3000` with `AEGIS_LIVE_E2E=1`, real local admin credentials (`investigator@aegis.local`), and the locally ingested simulator account/transaction (`SIM-ACC-121` / `SIM-20bb6054-00000000`) that appear in the live outbox snapshot.

**Result:** **1 passed (22.8 s), 0 failed** (exit 0). The test logs in against the real API, confirms no demo banner, verifies live monitoring tenant events + `SSE connected` + entity timeline with Events/Evidence, checks the Accounts risk-history drawer (including `Continuous ML review`, `Monitoring (OPERATIONAL)` and `Risk timeline (?)`), and creates/pauses/stops a real simulator run. Log: `playwright-live-stack.log`; screenshots written by the spec are in `docs/v3/evidence/frontend-redesign/2026-12-18-live-*.png`.

## 7. Results summary and notes

| Verification area | Final result |
| :--- | :--- |
| Live backend browser verification (`verify_frontend_redesign.py`) | **PASS** ? 14/14 routes, 17/17 interaction groups, theme switcher PASS, 0 overflow findings at 360/390/768/1024/1366/1440/1920 px in both themes, 0 page errors, 0 console errors, 0 HTTP 5xx; 528.11 s; 60 screenshots |
| TypeScript (`tsc --noEmit`) | PASS (exit 0) |
| ESLint | PASS (exit 0; 0 errors, 15 pre-existing warnings) |
| Vitest | PASS ? 13 files / 69 tests |
| Production build | PASS (exit 0) |
| Demo Playwright suite | PASS ? 21 passed, 1 skipped (live-stack gated by design), 0 failed |
| Deep interactive-control verification (`verify_frontend_controls.py`) | **PASS** ? 16/16 checks against the real API/ML stack (see section 3.4) |
| Live-stack Playwright spec | PASS ? 1 passed (22.8 s) |

**Conclusion:** The redesigned frontend is functionally and visually verified in both themes across desktop and mobile against the real local backend, and all repository test suites pass. The remaining items are staging-level follow-ups (formal accessibility certification, cross-browser/AT testing, production Postgres/Kafka/ClickHouse deployment), not frontend defects.

### Notes / known limitations

- **No formal WCAG 2.2 AA certification** was performed; accessibility was engineered (semantic roles, labels, focus-visible rings, focus-trapped dialogs, Escape close, reduced-motion CSS, text+dot/icon status) and checked via automated tests and manual keyboard/browser review.
- **Local SQLite performance:** `/api/v1/transactions` takes roughly 6–13 s on the 1.36M-row local SQLite dataset (pre-existing backend/query characteristic; no backend rewrite was performed). The redesigned Dashboard therefore charts alert severity and account risk (fast endpoints) instead of issuing a slow transaction fetch on the landing page; the Transactions page keeps its explicit loading skeleton and complete data when the response arrives. The account drawer's risk history loads independently and remains responsive.
- **Simulator scheduler:** the local API was started with `SIMULATOR_ENABLED=true` and `UNIFIED_INGESTION_ENABLED=true`, but `scheduler_enabled=false` (no Celery beat/worker in this local run). Runs advance when ticked or when a configured scheduler is active; the UI and API expose the scheduler flag honestly. Pause/Resume/Tick/Stop transitions were verified end-to-end.
- **Live SSE/polling:** the local API ran with `LIVE_MONITORING_SSE_SECONDS=3` and `LIVE_MONITORING_POLL_SECONDS=1` so stream/polling behaviour could be exercised quickly without the SSE endpoint holding a SQLite connection for the default 15 s per stream; the frontend itself is unchanged by this environment setting.
- **Backend defect fixed outside frontend scope:** `ml/lifecycle.py` `sync_registry_records()` now awaits `db.refresh(rec)` before serialising a lifecycle record. Without it, `GET /api/v1/models` returned HTTP 500 `MissingGreenlet` after a flush expired server/onupdate columns (`updated_at`), which blocked the Models page. The change is three lines (comment + refresh), no contract/schema/feature change, and is disclosed in the redesign report.
- **Test-created data:** the local disposable dataset accumulated verification records: simulator runs (created/stopped), extra audit events, two imported CSV transactions/accounts from the deep-controls data-import check (`ACC_CTRL_UI_*`), one imported case note/status save, one alert acknowledged then resolved via the triage control, and batch-scoring audit events. The route-level interaction sweep only checks that alert triage controls render; the mutation behaviour was exercised by `verify_frontend_controls.py`. The local DB backup remains available before this session's 0014 stamp.
- **Cross-browser/AT:** automated checks ran on Chromium only; Firefox/Safari/Edge, forced-colors/high-contrast modes and manual screen-reader passes remain for staging verification.
- **Demo suite live-stack skip:** `live-stack.spec.ts` is intentionally skipped by the demo Playwright config (`test.skip`) and is covered separately by the live run in section 6.
