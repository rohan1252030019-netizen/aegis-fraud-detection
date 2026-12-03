# AEGIS — Real Browser End-to-End Verification Report (Playwright)

**Version:** `2.0.0-rc.1` -> Gate B Verification  
**Result:** **PASS (`11/11` Playwright Chromium Checks)** | `0` console errors | `0` uncaught page errors | `0` unexpected `5xx` responses  
**Harness:** [run_playwright_e2e.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/scripts/run_playwright_e2e.py)  
**Machine-Readable Evidence:** [playwright_e2e_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/playwright_e2e_report.json)  
**Screenshots:** [docs/evaluation/e2e_screenshots/](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/e2e_screenshots)

---

## 1. Live Environment Tested

- **Database:** PostgreSQL 16 (isolated `aegis_e2e` database migrated from scratch via `alembic upgrade head`)
- **Backend:** FastAPI / Uvicorn (`http://127.0.0.1:8000`, `EXECUTION_BACKEND=local`, `AUDIT_ANCHOR_BACKEND=local_file`)
- **Frontend:** Built Next.js `16.5.0` production server (`npm run start`, `NEXT_PUBLIC_DEMO_MODE=false`)
- **Browser:** Headless Chromium (`Playwright 1.63.0`) at desktop (`1440x900`) and mobile (`390x844`) viewports

---

## 2. Check Matrix

| Check | Status | Verified Behavior |
|---|---|---|
| `live_stack_boot` | `PASS` | Backend `/health/live` (`200`) and built Next.js `/login` (`200`) booted cleanly |
| `unauth_redirect_and_bad_login` | `PASS` | Unauthenticated `/dashboard` redirected to `/login`; invalid credentials displayed `"Invalid email or password."` |
| `viewer_rbac_write_blocked` | `PASS` | Provisioned `VIEWER` role denied on `Seal Checkpoint` (`403`); UI surfaced denial without fabricating success |
| `admin_login_dashboard` | `PASS` | Provisioned `ADMIN` authenticated via `/api/v1/auth/login` -> rendered `/dashboard` |
| `data_import_csv_pipeline` | `PASS` | Uploaded `data/sample/transactions.csv` (`500` rows -> `29` alerts) and `e2e_critical_ring.csv` (`15` rows -> `CRITICAL` case) through UI |
| `operational_routes_navigation` | `PASS` | Verified `/transactions`, `/accounts`, `/alerts`, `/health` rendered persisted data cleanly |
| `cases_investigation_and_decision` | `PASS` | Ran full investigation for `ACC_E2E_HUB`, verified SHAP/evidence output, submitted `Confirm Mule` (`TRUE_POSITIVE`), confirmed reload persistence |
| `graph_subgraph_explorer` | `PASS` | Navigated to `/graph?account=ACC_E2E_HUB`, rendered live graph SVG topology (`22` SVG elements) |
| `models_registry_lifecycle` | `PASS` | Loaded `/models` (`PROMOTED` Champion verified), triggered `Approve` (`POST /api/v1/models/champion_supervised_v2/approve` -> `200 OK`) |
| `audit_chain_and_checkpoint` | `PASS` | Sealed signed checkpoint and verified tenant hash chain (`VERIFIED`) on `/audit` |
| `mobile_viewport_and_session_expiry` | `PASS` | Verified `390x844` layout (`0px` horizontal overflow); cleared local tokens -> protected route redirected to `/login` |

---

## 3. Production Defects Found & Fixed During Real Browser E2E

Running the real Next.js 16 + FastAPI + PostgreSQL 16 browser suite surfaced 4 real integration defects that unit/SQLite tests had not triggered:

1. **Global 5s Axios timeout (`apps/web/src/lib/api.ts`)**: `POST /upload` aborted multi-layer CSV ingestion at 5000ms and displayed `"Live AEGIS API is unreachable"` even while the API was healthy. **Fixed** (`30s` default timeout, `120s` upload timeout, explicit timeout message).
2. **Shadowed FastAPI route (`apps/api/app/api/v1/cases.py`)**: `@router.get("/cases/{case_id}")` was declared ahead of `@router.get("/cases/investigations")`, intercepting `/cases/investigations` as `case_id="investigations"` (`404`). **Fixed** route registration order.
3. **AsyncPG `MissingGreenlet` after `db.commit()` (`apps/api/app/api/v1/system_health.py`)**: `approve`, `activate`, and `rollback` serialized `rec.updated_at` in `lifecycle_to_dict(rec)` immediately after `await db.commit()` without `await db.refresh(rec)`. **Fixed** with `await db.refresh(rec)` in all three endpoints.
4. **`CORSMiddleware` registration order (`apps/api/app/main.py`)**: Registered before `@app.middleware("http")`, allowing inner middleware early responses to omit CORS headers. **Fixed** by registering `CORSMiddleware` last (outermost).
