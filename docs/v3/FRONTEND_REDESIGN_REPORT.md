# AEGIS v3 - Frontend Redesign Report

**Date:** 2026-12-18  
**Scope:** `apps/web` only; backend, API contracts, authentication, RBAC, tenant isolation and all existing routes/features preserved. No new runtime dependencies. Working tree remains uncommitted for approval.

## 1. Result summary

- Redesigned the complete AEGIS web console into a calm, minimal enterprise SaaS interface with an original AEGIS identity.
- Implemented **Light / Dark / System** appearance with pre-paint theme resolution, persistence and system-preference listening.
- Rebuilt the application shell (collapsible sidebar, grouped plain-language navigation, mobile drawer, breadcrumbs, functional search/Quick Find, compact status, profile menu).
- Replaced design tokens, typography scale, controls, tables, badges, drawers/dialogs, tabs, timeline, tooltips, toasts, loading/error/empty states and technical details with a consistent reusable component system.
- Redesigned all 14 operational routes plus login while retaining existing headings/labels required by tests and every existing feature/control:
  - Dashboard (Recharts alert-severity bar chart + account-risk donut, KPI cards, recent alerts, priority queue, system health)
  - Accounts (master table + filters/search + sticky risk drawer)
  - Transactions (ledger + detail drawer + flagged filter)
  - Alerts (triage workspace + status filter/search + detail drawer with Acknowledge/Resolve/Dismiss wired to existing `PATCH /alerts/{id}` + related transactions/cases + technical details)
  - Cases (case search + sticky case list + tabbed Overview / Investigation results / Timeline + existing investigation/decision/export controls)
  - Graph (theme-aware D3 canvas, risk legend/filter, zoom/pan/fit/reset, account inspector dialog, empty/error/loading states)
  - Live Monitoring (readable activity feed, friendly labels, event-type filter, expandable raw event payloads, entity timeline, all states preserved)
  - Simulator (guided workflow, progress bars, aligned inline controls, expandable advanced configuration, status/error/demo states preserved)
  - Live Scoring / Batch Scoring (guided scoring/upload workflows restyled with token-driven cards, warnings, SHAP result display; existing strings/tests preserved)
  - Data Import (guided 6-step stepper + extracted reusable `ImportDropzone`; all validation/upload/polling logic preserved)
  - Models (organization context, model cards, validation/drift/lifecycle/audit preserved)
  - Audit (search + outcome filter + event detail dialog with hash metadata; existing verify/seal/export/RBAC preserved)
  - System Health (plain-language status, status pills, degraded summary, technical health preserved)
  - Login (minimal split-screen authentication, branding, password visibility toggle, accessible errors, three-way theme switcher)
- Backend API contracts, auth/RBAC/tenant isolation and all routes are unchanged. One surgical backend defect fix was required so the Models page can load on the full local database: `ml/lifecycle.py` `sync_registry_records()` now awaits `db.refresh(rec)` before serialising a lifecycle record, because `updated_at` (server `onupdate`) is expired after flush and lazy loading it inside the async context raised `MissingGreenlet` (HTTP 500 on `GET /api/v1/models`). No contract, schema, query semantics or feature changed. This is disclosed here because the redesign scope otherwise excluded backend edits.

## 2. Themes

- `src/app/globals.css`: semantic CSS variables for light and dark designed independently (not inverted):
  - Light: background `#F8FAFC`, surface `#FFFFFF`, primary `#2563EB`, primary text `#0F172A`, secondary text `#64748B`, border `#E2E8F0`, hover `#F1F5F9`.
  - Dark: background `#0F172A`, surface `#172033`, elevated `#1E293B`, primary `#60A5FA`, primary text `#F1F5F9`, secondary text `#94A3B8`, border `#334155`, hover `#243247`.
  - Semantic success/warning/danger/info/risk/chart tokens with accessible contrast in both themes.
- `src/app/layout.tsx`: inline pre-paint script resolves `localStorage["aegis-theme"]` (`light|dark|system`, default `system`) and applies `.dark` + `color-scheme` before first paint to prevent flashing.
- `src/components/layout/ThemeSwitcher.tsx`: accessible Light / Dark / System menu (`menuitemradio`), persistence, system `matchMedia` listener, cross-component synchronization via DOM/store; `ThemeToggle.tsx` kept as a compatibility wrapper.
- Recharts axes/tooltips and D3 graph colours use theme-aware palettes (`hooks/useResolvedTheme.ts`); both themes render readable charts (verified visually).

## 3. Typography, spacing and tokens

- Geist Sans retained for UI; Geist Mono reserved for IDs/hashes/raw details.
- Typography: page titles `26–28px`, section/card titles `16px`, body `13–15px`, KPI values `32px`, secondary text minimum `12px` (existing arbitrary `10px`/`11px` classes replaced with `text-2xs`, which is now `12px`).
- Spacing uses the 8px system; cards `rounded-xl`, controls `rounded-lg`, pills rounded; subtle borders/shadows only.
- Removed/reduced tiny uppercase labels, excessive monospace and raw backend terminology from primary UI (technical values remain available in `TechnicalDetails` and copy affordances).

## 4. Navigation and shell

- Sidebar: original AEGIS mark + "Financial Crime Intelligence", collapsible on desktop (`264px` → `76px`, persisted), mobile drawer with backdrop/close/Escape, grouped navigation:
  - Overview: Dashboard, Live Monitoring
  - Investigation: Accounts, Transactions, Alerts, Cases, Graph
  - Detection: Live Scoring, Batch Scoring, Simulator, Models
  - Management: Data Import, Audit, System Health
- Active page: tinted primary surface + left accent bar + `aria-current="page"`.
- Sidebar compact system status in plain language linking to System Health; identity with name/role/sign-out.
- Topbar: breadcrumbs, functional Quick Find search (`Ctrl/⌘ K`), compact system readiness indicator, theme switcher, profile menu (name/email/role, System health, Sign out). Removed UTC clock, raw org UUIDs and duplicate system/demo badges from navigation chrome.
- Risk-index notice condensed into a slim non-dismissable bar with expandable "How to read scores" and Model governance link (retains `role="note"`, accessible label and demo-mode disclosure). Demo/API failure banner retained.
- Deep links work end-to-end: `/graph?account=<id>` loads the account graph, `/accounts?search=<term>` seeds and syncs the account filter (used by the Graph inspector, Alert detail links and Quick Find fallback), and `/cases?case_id=<id>` selects that case. Filtered lists use filter-aware empty states with reset actions (e.g., Audit).

## 5. Page highlights

| Page | Redesign highlights |
| :--- | :--- |
| Dashboard | Four 32px KPI cards; Recharts bar chart of real alert-severity counts from the latest alerts (honest empty/error state); donut + tier list for the real risk breakdown; recent alerts with severity/risk; priority open cases; compact system health; model/risk caveat + info hint. Charts render without entry animation so both themes and reduced-motion contexts show the full data immediately |
| Accounts | Search (seeded/synced from `/accounts?search=` deep links), server-side risk tabs, aligned risk bars, account avatars/status, row click + Risk button open right-hand drawer with persisted risk timeline, monitoring state/evidence, alerts, continuous ML review decisions (restored after the redesign found the panel was not rendering `continuous_ml`) and recent transactions; pagination; cleaned amounts note |
| Transactions | Clean ledger columns, date/time formatting, status pills, flagged-only filter, row click detail drawer with amount/risk/sender/receiver/hash, preserved precision |
| Alerts | Severity tabs + status select + search; severity/risk/status pills; row detail drawer with evidence details, related transactions, case association, Acknowledge/Resolve/Dismiss (admin/write roles) wired to existing PATCH endpoint, audit-recorded; viewer controls disabled with explanation; existing ML alerts panel preserved |
| Cases | Case search + sticky list; workspace tabs Overview / Investigation results / Timeline; case toolbar with account input, Run investigation, Cancel, Export; existing evidence fusion, SHAP, verification, threat memory, briefing, investigator decision and 6-format dossier export preserved; timeline uses real case/job/note/briefing data |
| Graph | One-hop bounded D3 graph on theme-aware palette; risk legend + risk-level filter; zoom in/out, fit-to-view, reset, zoom %; accessible nodes (keyboard/ARIA); node detail dialog with risk index, Center on Node, View account; loading/error/empty states; Mule Clusters panel preserved |
| Live Monitoring | Stream/processing health (plain labels + raw status for diagnostics), SSE state, event-type filter, readable event cards with summary grid and expandable raw payloads; evidence cards; account risk timeline with Events/Evidence sections; disabled/stale/reconnecting/error/empty/demo states all preserved |
| Simulator | Guided 1–5 workflow copy; status card with counts; start form with mode/rate/total + expandable advanced config; run cards with progress bars, emitted/total, cursor/TPS/speed/batch, aligned action buttons (Tick now, Pause, Resume, Stop) and inline TPS/Batch controls + Apply; error/disabled/demo states preserved |
| Live Scoring | Scenario picker, replay/realtime modes, JSON payload editor, result summary with score/threshold/completeness, SHAP bars and synthetic warnings preserved and restyled |
| Batch Scoring | Guided upload dropzone, schema preview/mapping, score distribution, drift, evaluation metrics, top flagged rows and downloaded CSV preserved/restyled |
| Data Import | Guided 6-step stepper (Upload → Validate → Map columns → Review → Process → Results), extracted reusable `ImportDropzone` with clear drag/browse and validation status; validation errors, pipeline results, summary, warnings and polling preserved |
| Models | Model cards with verification status/hash/metrics/calibration/notes, drift strip, lifecycle actions, provenance JSON `<details>`, organization context for admins, benchmarks preserved |
| Audit | Verification summary cards, search + outcome filter, event detail dialog with hash chain metadata, checkpoints, seal/export dialogs, unsigned warning and viewer RBAC preserved |
| System Health | Plain-language service list, degraded banner, optional GNN/JA3 layers, model registry/intelligence status, refresh button, missing-value honesty preserved |
| Login | Split brand/context panel with honest capability statements; minimal form with Email/Password labels, show/hide password, validation errors, theme switcher, no fictional logos/testimonials/certifications |

## 6. Reusable components added/upgraded

`PageHeader`, `Button`, `Input`, `Select`, `SearchBar`, `StatusBadge`, `RiskBadge`, `SeverityBadge`, `StatCard`/`StatGrid`, `Card` family, `DataTable`/`Table` family, `ChartContainer`, `Drawer`/`Dialog`, `Tabs`, `Tooltip`/`InfoHint`, `Toast`/`ToastProvider`, `Timeline`, `EmptyState`, `LoadingState`/`ErrorState`/`Skeleton`, `TechnicalDetails`, `ThemeSwitcher`/`ThemeToggle`, plus `ImportStepper` and `ImportDropzone`. Formatting centralized in `src/lib/format.ts`; icon/status/risk helpers remain centralized in `lib/risk.ts` and `lib/status.ts`.

## 7. Performance and maintainability

- Data Import page reduced by extracting `ImportStepper` and `ImportDropzone`; Dashboard chart logic and table columns are memoized; charts use responsive Recharts containers.
- React Query keys/caching/placeholder data preserved; SSE hook cleanup untouched; existing bundle framework retained.
- Replaced dozens of arbitrary tiny text classes; removed duplicate inline formatting in new components; no new libraries added (Recharts and D3 were already dependencies; Recharts now used).
- Next.js production build succeeds; route bundle output generated in `.next` (see verification log). `apps/web/next-env.d.ts` was restored to its baseline content after build; generated `.next` artifacts are not part of source changes.

## 8. Verification summary

See `FRONTEND_FUNCTIONAL_VERIFICATION.md` and `docs/v3/evidence/frontend-redesign/verification.json` for full route/interaction tables, screenshots and logs.

- **TypeScript:** `npx tsc --noEmit` exit 0 (final source).
- **ESLint:** exit 0, 0 errors, 15 pre-existing warnings (baseline unchanged after fixes); `eslint.log`.
- **Vitest:** 13 files / 69 tests passed; `unit-tests.log`.
- **Next.js production build:** exit 0 (`next-build.log`).
- **Playwright demo suite (`npx playwright test`):** **21 passed, 1 skipped (env-gated live-stack spec), 0 failed** (exit 0, 1.5 min). Covers 12 route smoke tests, demo banner, login page, viewer/admin RBAC, validation errors and live-monitoring demo; `playwright-demo.log`. The single initial login failure (strict-mode `getByLabel("Password")` matching the new show-password toggle's aria-label) was fixed by renaming the toggle to `Show characters` / `Hide characters`; retest passed (`playwright-demo-login-retest.log`).
- **Live-stack Playwright spec (`playwright.live.config.ts`):** **1 passed (22.8 s), 0 failed** against the production build and real API using the ingested simulator account `SIM-ACC-121` / transaction `SIM-20bb6054-00000000`; `playwright-live-stack.log`.
- **Live backend-connected browser verification (`scripts/verify_frontend_redesign.py`):** **PASS** ? `verification.json` (`status: PASS`, generated 2026-12-19T07:57:50Z, 528.11 s): 14/14 routes in light/dark x desktop/mobile, theme switcher (dark/light/system persistence + system resolution) PASS, **17/17 interaction groups passed**, **0 overflow findings** at 360/390/768/1024/1366/1440/1920 px, 0 page errors, 0 console errors, 0 HTTP 5xx.
- **Deep interactive-control verification (`scripts/verify_frontend_controls.py`):** **PASS ? 16/16 checks, 171.77 s** against the real API/ML stack (`controls-verification.json`, `controls-run.log`, 11 state screenshots under `controls/`): login error handling, sidebar collapse persistence, profile menu, Quick Find and deep links, Accounts pagination/risk tabs, Graph zoom/reset/fit/center/View-account link, Transactions filters, alert Ack/Resolve, case note/save, live-monitoring filter/timeline/details, simulator validation/Apply-controls/lifecycle, live scoring reset/scenario/score, batch-scoring CSV upload/results/download, data-import CSV ? pipeline, audit search/outcome/empty-state/verify/export/dialogs, models/health/dashboard refresh, and profile-menu sign-out.
- **Screenshots:** `docs/v3/evidence/frontend-redesign/{light,dark}/{desktop,mobile}/*.png` ? 15 views (14 routes + login) x 2 themes x 2 viewports = **60 full-page PNGs** from the final production build, plus 3 screenshots written by the live-stack spec.

## 9. Remaining limitations

- No formal WCAG 2.2 certification or external accessibility audit was performed; accessibility was engineered and checked via semantic controls, keyboard/focus handling, contrast tokens and automated/manual review only.
- Automated visual regression is screenshot-based at selected viewports; cross-browser (Firefox/Safari/Edge), high-contrast/forced-colors modes and screen-reader manual testing remain for staging.
- Local environment specifics: the simulator scheduler is off (`scheduler_enabled=false`), so runs only advance via Tick now or a configured scheduler; the local API was started with live monitoring SSE set to 3 s / poll 1 s and the feature flags enabled so live monitoring and simulator controls could be exercised end-to-end. The local SQLite `/api/v1/transactions` endpoint takes ~6?13 s on 1.36M rows, which is why the Dashboard charts alerts and account risk (fast endpoints) rather than fetching ledger transactions on load; the Transactions workspace keeps its loading state and returns complete data.
- Verification created disposable local records (imported CSV transactions/accounts, an alert acknowledged/resolved, a case note/status save, extra simulator runs, batch-score/audit events); the local DB backup remains available.
- Keyboard/AT follow-up: Electron desktop wrapper, forced-colors/high-contrast mode and real screen-reader passes were not run as part of this verification.
- Live Scoring and Batch Scoring retain their existing interactive structure and logic with new design-system surfaces; deeper page-specific layout refactors (e.g., splitting Batch Scoring/Data Import into smaller subcomponents beyond the extracted import pieces) remain maintainability follow-ups.
- Data Import's backend-driven automatic column mapping is represented as a workflow step; manual column remapping for ingestion is not a backend feature and was not invented.
- No mock data or fabricated charts were added. Charts show genuine backend data only (alerts by severity, accounts by risk tier); when data is absent, charts render honest empty states. Transaction history was intentionally not used for the dashboard chart because the local SQLite ledger (1.36M rows) makes the paginated `/transactions` query take ~6?13s; the dashboard now uses only fast endpoints (overview, alerts window, cases, health).
- In the local environment the simulator scheduler (`scheduler_enabled=false`, Celery beat/worker not started) does not auto-advance runs; the API was intentionally started with `SIMULATOR_ENABLED=true`, `UNIFIED_INGESTION_ENABLED=true`, `LIVE_MONITORING_ENABLED=true`, `MULE_MONITORING_ENABLED=true`, `LIVE_MONITORING_SSE_SECONDS=3` and `LIVE_MONITORING_POLL_SECONDS=1` so live monitoring and simulator controls can be exercised end-to-end. The simulator page and API honestly disclose when the scheduler is off.
- Verification ran on the local 16 GB laptop with SQLite and host API/ML services; staging/production Docker/HTTPS/real data remain governed by the staging release gate. No commit/push/merge was performed.
