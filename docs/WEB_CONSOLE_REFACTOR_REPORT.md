# AEGIS Web Console Rework — PR Description & Self-Review

**Date:** 2026-12-09
**Scope:** `aegis/apps/web` (frontend only) plus documentation.
**Status:** complete, all gates green.

---

## 1. Why

The console was visually inconsistent with the backend's actual product identity. It leaned on dark slate/blue ad-hoc colours, hardcoded `PASSING`/`ONLINE`/`SCANNING` badges, and mock data that could be mistaken for live output. For an AML/mule-detection tool the failure mode is not ugliness — it is an analyst reading a number as certainty it does not have.

This rework makes the console *fail-closed*: absence is shown as absence, an abstention is a first-class state, and every score carries its caveat.

## 2. What changed

| Area | Change |
| :--- | :--- |
| Risk model | `src/lib/risk.ts` is the single source of truth for risk tiers, alert severities, abstention and evidence states. Unknown → `UNKNOWN`, never `LOW`. |
| Tokens | `--risk-*` / `--rail-*` CSS variables and Tailwind `risk.*` / `rail.*`; shared badges; reduced-motion guard. |
| Shell | Next.js 16 shell with metadata/viewport/OG, `next/font` Geist, loading/error/not-found routes, rewritten `Sidebar`/`Navbar`/`QuickFindDialog`, persistent `UNVALIDATED_RISK_INDEX` disclosure. |
| Data layer | TanStack Query with `org_id` in every key; identity from `GET /auth/me`; typed hooks for health, models, drift, audit and investigation jobs. |
| Pages | Dashboard, alerts, accounts, transactions, models, audit, health, graph and login restyled; `/cases` split into components with exports extracted to a pure, tested module. |
| Honesty fixes | Removed hardcoded pass/online/scanning states, fake "Execution Verified" badge, hardcoded `663_373` row count, and green-check "Automated Checks Triggered" list. |
| Accessibility | Accessible hand-built `Dialog`/sheet with focus trap, Escape and focus restore; table `scope`/`aria-sort`; `role="note"` disclosures; reduced-motion. |
| Tests | Vitest unit suite (32 tests) and Playwright demo/RBAC smoke suite (16 tests). |
| Types | Enabled `noImplicitAny` as the first step toward `strict: true`; `strictNullChecks` is the documented next step. |
| Docs | Claims register (U1-U10), known limitations (console section), project documentation (Next 16), changelog. |

## 3. Non-negotiable rules — self-review

| # | Rule | Verdict | Evidence |
| :--- | :--- | :--- | :--- |
| 1 | Only claims allowed by `CLAIMS_REGISTER.md` | **Pass** | Every user-visible assertion is now registered as U1-U10. No unregistered metric or capability text was added. |
| 2 | No hardcoded PASSING/ONLINE/SCANNING | **Pass** | `src/lib/status.ts` derives state from API payloads; absent → "not reported". `grep` for the old literals returns no UI status. |
| 3 | Static / not-live data is labelled | **Pass** | Demo banner, synthetic-fixture labels, "Demo response (synthetic)" on data import, "Reported by backend" otherwise. |
| 4 | Missing signals shown as "Signal missing", never 0/safe | **Pass** | `evidenceState()` + `EvidenceFusionPanel`; missing/threshold layers listed; graph `risk_score` shows "not reported". |
| 5 | `ABSTAIN_HUMAN_REVIEW` is a first-class visible state | **Pass** | Displayed as `ABSTAIN` with the human-review reason instead of a number; unit-tested. |
| 6 | Persistent `UNVALIDATED_RISK_INDEX` disclosure | **Pass** | `RiskIndexDisclosure` mounted in `(dashboard)/layout.tsx`, non-dismissable; asserted on every route in E2E. |
| 7 | RBAC-aware UI; server enforces | **Pass** | `PermissionButton`/`usePermissions`; VIEWER cannot mutate the registry or read audit (E2E). No client-side claim of enforcement. |
| 8 | Current org visible; no cross-org mixing; `org_id` in cache keys | **Pass** | Sidebar shows org from `/auth/me` or "org not reported"; every query key includes `orgId`. |
| 9 | Preserve demo mode (banner, mock fallback, exports blocked) | **Pass** | `NEXT_PUBLIC_DEMO_MODE` gating unchanged and extended to new endpoints; exports disabled with an explicit message. |
| 10 | Extend `getMockResponse()` for new endpoints | **Pass** | `/auth/me`, `/auth/logout`, `/system/pipeline-health`, `/models`, `/models/drift`, `/audit/*`, `/cases/investigations`. |
| 11 | No heavy UI-framework migration | **Pass** | Existing primitives evolved; accessible Dialog/Sheet hand-built. |
| 12 | Every phase passes tsc / lint / build | **Pass** | `npx tsc --noEmit` exit 0; `npm run lint` 0 errors (13 advisory warnings); `npm run build` success. |
| 13 | No regressions: case polling, 6 exports, import validation, audit verify | **Pass** | 300 ms polling preserved; 6 export formats preserved (PDF/CSV/HTML/MD/TXT/JSON) and unit-tested; import validation flow preserved; audit verify unchanged. |
| 14 | Backend gaps flagged as tickets, never faked | **Pass** | GNN/JA3 rendered "signal missing"; HttpOnly session hardening and window-scoped alert filters documented as follow-ups. |

## 4. Verification evidence

```text
npx tsc --noEmit    -> exit 0
npm run lint        -> 0 errors, 13 warnings (react-hooks set-state-in-effect advisories)
npm run build       -> 14 static routes + proxy, success
npm test            -> 5 files, 32 tests passed
npm run test:e2e    -> 16 tests passed (chromium, demo mode + RBAC)
```

Route coverage in E2E: `/dashboard`, `/alerts`, `/accounts`, `/transactions`, `/cases`, `/graph`, `/models`, `/audit`, `/health`, `/data-import`, `/login`, plus a demo banner check and VIEWER/ADMIN RBAC checks.

## 5. Known follow-ups (not faked)

1. **Backend:** issue the access token as an HttpOnly, SameSite cookie and verify it in `proxy.ts`. Currently the proxy is UX-only.
2. **Backend:** add `severity`/`search` query parameters to `/alerts` so filtering can be server-side.
3. **Backend:** emit GNN and JA3 fields from the pipeline (or a documented `excluded_layers` entry) so the console can stop rendering them as permanently missing.
4. **Types:** enable `strictNullChecks` incrementally; `noImplicitAny` is already on.

## 6. How to review

1. `cd apps/web && npm run dev` and walk the routes with `NEXT_PUBLIC_DEMO_MODE=true`.
2. Confirm the violet `UNVALIDATED_RISK_INDEX` chip persists on every dashboard route and cannot be dismissed.
3. Open `/cases`, run the demo investigation, and confirm `ABSTAIN_HUMAN_REVIEW` appears instead of a score and that exports are disabled in demo mode.
4. Sign in as a VIEWER (or intercept `/auth/me` as in `tests/e2e/rbac.spec.ts`) and confirm the registry and audit surfaces are read-only/blocked.
5. `npm test && npm run test:e2e` for the automated evidence.
