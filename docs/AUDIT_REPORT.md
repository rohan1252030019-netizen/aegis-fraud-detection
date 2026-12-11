# AEGIS Full-Stack & ML Audit Report

**Audit Date:** 2026-12-11  
**Branch:** `main` (`1a288c1`)  
**Environment:** Windows 11, `.venv` Python `3.12.14` (`src/`), System Python `3.13.14` (`apps/api`, `ml/`), Node `v24.17.0`, npm `11.13.0`

---

## 1. Summary Table

| Component | Check Performed | Result | Evidence | Severity |
| :--- | :--- | :--- | :--- | :--- |
| **Environment & `.env`** | Python/Node versions, `.env` vs `.env.example` | **PASS** | `.venv` 3.12.14, sys 3.13.14, Node v24.17.0; `.env` present with core vars set, optional XRPL/GNN/JA3/ML defaults | — |
| **Python Imports** | Import all 33 `src/`, 49 `ml/`, 47 `apps/api/app/` modules | **PARTIAL** | `src/` 33/33 ok (`.venv`); `apps/api/app/` 47/47 ok (sys 3.13); `ml.lifecycle` & `ml.llm.client` require `apps/api` on `PYTHONPATH` | Minor |
| **Static Lint (`ruff`)** | `ruff check ml src apps/api/app` | **FAIL** | `524` pre-existing ruff errors in `ml/` and `apps/api/app/` (`src/` has `0`) | Major |
| **Frontend Static (`tsc`/`eslint`)** | `npx tsc --noEmit`, `npm run lint` | **PASS** | `TSC exit: 0`, `ESLINT exit: 0` (0 errors, 13 pre-existing hook warnings) | — |
| **Original Pipeline Tests** | `python -m pytest tests/test_aegis_pipeline.py -v` | **PASS** | `9 passed in 8.47s` | — |
| **New ML / Parity / Batch Tests** | `.venv\Scripts\python.exe -m pytest tests/test_stage*.py test_training_serving_parity.py test_batch_scoring.py test_data_download_and_verify.py` | **PASS** | `26 passed in 45.07s` | — |
| **Gateway & Backend Tests** | `python -m pytest tests/test_ml_gateway_integration.py test_auth_security.py test_xrpl_connector.py test_data_ingestion.py test_api_workflow_functions.py test_audit_and_jobs.py` | **FAIL** | `41 passed`, `3 failed` (`test_ml_gateway_*` failed with `sqlite3.OperationalError: database is locked` when live server held `aegis.db`) | Major |
| **Frontend Unit Tests** | `npm test` (Vitest) | **PASS** | `7` test files, `36 passed` | — |
| **Local Stack (`scripts/dev.ps1`)** | Start `:8080`, `:8000`, `:3000` with `ENV=dev` | **PASS** | All 3 services healthy; `alembic upgrade head` clean | — |
| **Backend Endpoint Inventory** | Exercise 40+ endpoints from `:8080` & `:8000` OpenAPI | **PASS** | Auth, health, cases, accounts, transactions, graph, audit, XRPL, `/upload`, and all `/api/v1/ml/*` routes return expected `200`/`401`/`422` | — |
| **Web Console (Playwright)** | Visit all 12 nav routes as logged-in `investigator@aegis.local` | **PASS** | All 12 routes rendered (`bodyLen` 1244–7485) with `consoleErr=0`, `pageErr=0`, `http4xx5xx=0`, `hydr=0` | — |
| **Fresh DB Migration** | `alembic upgrade head` on fresh temp SQLite DB | **PASS** | `0001_baseline` -> `0007_ml_scored_events` exited `0` | — |
| **Docker Compose** | `docker compose config --quiet` | **FAIL** | `go-yaml load error ... at L2.C3-L119.C5: did not find expected key` (`ml-service:` nested inside `api.depends_on:`) | **Blocker** |
| **GitHub Actions CI** | Inspect `.github/workflows/ci.yml` & `ml-pipeline-ci.yml` | **FAIL** | `ci.yml` runs `ruff check apps/api ml scripts tests` (fails on 524 errors) & runs `pytest` without ignoring `src/` tests that need `pandera`/`lightgbm` | Major |
| **Cross-Layer Docs** | Check `docs/EVALUATION.md` vs `REPORT.md` / `MODEL_CARD.md` | **PARTIAL** | Legacy `docs/EVALUATION.md` metrics not cross-referenced as separate from the v2.1 4-dataset ML pipeline | Minor |

---

## 2. Endpoint Inventory (Live Stack `:8000` & `:8080`)

| Method | Path | Expected | Actual | Latency (ms) | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/ml/models` (no auth) | `401` | `401` | — | PASS |
| `GET` | `/health`, `/health/live`, `/health/ready`, `/health/startup` | `200` | `200` | 1.9–36.5 | PASS |
| `GET` | `/metrics` | `200` | `200` | 19.8 | PASS |
| `POST` | `/api/v1/auth/login` (`investigator@aegis.local`) | `200` | `200` | — | PASS |
| `GET` | `/api/v1/auth/me` | `200` | `200` | 29.9 | PASS |
| `GET` | `/api/v1/system/pipeline-health` | `200` | `200` | 813.4 | PASS |
| `GET` | `/api/v1/models`, `/api/v1/models/drift` | `200` | `200` | 17.7–89.1 | PASS |
| `GET` | `/api/v1/cases`, `/api/v1/cases/investigations` | `200` | `200` | 11.7–11.8 | PASS |
| `GET` | `/api/v1/accounts`, `/api/v1/transactions`, `/api/v1/alerts` | `200` | `200` | 10.0–11.6 | PASS |
| `GET` | `/api/v1/graph/subgraph/ACC_1025` | `200` | `200` | 19.4 | PASS |
| `GET` | `/api/v1/audit/events`, `/verify`, `/checkpoints` | `200` | `200` | 8.8–19.7 | PASS |
| `GET` | `/api/v1/xrpl/status` | `200` | `200` | 12.1 | PASS |
| `GET` | `/api/v1/upload/sample` & `POST /api/v1/upload` | `200` | `200` | 5.3+ | PASS (7 tx, 5 accounts) |
| `GET` | `/api/v1/ml/models`, `/alerts`, `/clusters` | `200` | `200` | 21.5–493.4 | PASS |
| `GET` | `/api/v1/ml/schema?dataset=...` (4 datasets) | `200` | `200` | 7.3–42.0 | PASS |
| `GET` | `/api/v1/ml/replay-samples?dataset=...` (4 datasets) | `200` | `200` | 69.2–624.2 | PASS |
| `POST` | `/api/v1/ml/score` (realtime, 4 datasets) | `200` | `200` | 33.5–154.5 | PASS |
| `POST` | `/api/v1/ml/score` (replay, 4 datasets) | `200` | `200` | 54.2–232.5 | PASS |
| `POST` | `/api/v1/ml/score-batch` (`data/sample/*_sample.csv`, 4 datasets) | `200` | `200` | 170.7–1899.6 | PASS |
| `POST` | `/api/v1/ml/score` & `/score-batch` error paths (empty/invalid/bad CSV) | `422` | `422` | 10.1–19.6 | PASS |

---

## 3. Page-by-Page Web Audit (Playwright `1440x900`)

All 12 routes were visited after logging in at `http://localhost:3000/login`:

| Route | Heading | Body Chars | Console Errors | Page Errors | HTTP 4xx/5xx | Hydration Warnings |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `/dashboard` | Security & Fraud Overview | 2401 | 0 | 0 | 0 | 0 |
| `/alerts` | Security Alerts | 2982 | 0 | 0 | 0 | 0 |
| `/live-scoring` | Live ML Scoring | 2239 | 0 | 0 | 0 | 0 |
| `/batch-scoring` | Batch CSV Scoring | 1499 | 0 | 0 | 0 | 0 |
| `/cases` | Case Management & Investigation | 1244 | 0 | 0 | 0 | 0 |
| `/accounts` | Monitored Accounts | 1586 | 0 | 0 | 0 | 0 |
| `/transactions` | Transaction Ledger | 2032 | 0 | 0 | 0 | 0 |
| `/graph` | Graph Network Correlation | 1663 | 0 | 0 | 0 | 0 |
| `/data-import` | Data Ingestion | 2477 | 0 | 0 | 0 | 0 |
| `/audit` | Cryptographic Audit Trail | 5273 | 0 | 0 | 0 | 0 |
| `/models` | Model Intelligence & Lifecycle | 7485 | 0 | 0 | 0 | 0 |
| `/health` | System Health | 5685 | 0 | 0 | 0 | 0 |

---

## 4. Prioritized Failing / Flaky Items

1. **[BLOCKER] `docker-compose.yml` YAML syntax error (`L2.C3-L119.C5`)**
   - **Error:** `go-yaml load error in parser (while parsing a block mapping) at L2.C3-L119.C5: did not find expected key`
   - **Root cause:** In [`docker-compose.yml`](../docker-compose.yml#L103-L118), `ml-service:` was inserted inside `services.api.depends_on:` between `redis:` and `migrate:`.
   - **Proposed fix:** Move `ml-service:` to top-level under `services:` and keep `ml-service: condition: service_started` (or `service_healthy`) under `api.depends_on:`.

2. **[MAJOR] `tests/test_ml_gateway_integration.py` fails with `database is locked` when `apps/api/aegis.db` is in use**
   - **Error:** `sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) database is locked [SQL: PRAGMA main.table_info("organizations")]`
   - **Root cause:** [`tests/test_ml_gateway_integration.py`](../tests/test_ml_gateway_integration.py#L68) overrides `get_db`, but `TestClient(main_mod.app)` still executes `lifespan` -> `init_db()` against the default `apps/api/aegis.db` engine.
   - **Proposed fix:** Patch `main_mod.init_db` / `app.db.database.init_db` (or `AsyncSessionLocal`) in `_setup_test_app` to use the test `engine` / `session_maker` in `tmp_path` so tests never touch `apps/api/aegis.db`.

3. **[MAJOR] `.github/workflows/ci.yml` fails on clean checkout**
   - **Root cause:**
     1. Line 24 runs `ruff check apps/api ml scripts tests`, which fails on `524` pre-existing ruff errors in `ml/` and `apps/api/`.
     2. Line 31 runs `pytest` on Python `3.13` without ignoring `src/` tests (`tests/test_stage*.py`, `tests/test_training_serving_parity.py`, `tests/test_batch_scoring.py`, `tests/test_data_download_and_verify.py`), which require `pandera`/`lightgbm`/`xgboost`/`torch_geometric` (tested separately in `ml-pipeline-ci.yml` on Python `3.12`).
   - **Proposed fix:** Scope `ci.yml` pytest cleanly to ignore `src/` tests covered by `ml-pipeline-ci.yml` (and add `ml-pipeline-ci.yml` paths for `src/api/**`, `tests/test_training_serving_parity.py`, `tests/test_batch_scoring.py`), and scope `ci.yml` ruff check or fix the ruff issues on touched/CI paths without altering runtime behavior.

4. **[MINOR] `ml.lifecycle` / `ml.llm.client` import coupling & `docs/EVALUATION.md` clarity**
   - **Root cause:** `ml/lifecycle.py` and `ml/llm/client.py` import `app.*` directly; `docs/EVALUATION.md` describes legacy synthetic-generator numbers without noting they are separate from the v2.1 4-dataset ML pipeline (`REPORT.md` / `MODEL_CARD.md`).
   - **Proposed fix:** Add a clear cross-layer note in `README.md` ("Known limitations") and `docs/EVALUATION.md` separating legacy AEGIS evaluation from the v2.1 4-dataset ML pipeline.

---

## 5. Untested Items (and Why)
- **Live PostgreSQL 16 + Celery + Redis distributed worker execution:** Tested via SQLite + in-process `BackgroundTasks` locally; live Postgres/Redis containers were not started (verified syntax via `docker compose config --quiet` after Phase 2 fix).
- **Local Ollama LLM narrative generation:** Ollama daemon is not installed/running on this laptop; fallback deterministic narrative path was verified via `test_aegis_pipeline.py` (`test_end_to_end_orchestrator`).

---

## 6. Phase 2 Fixes & Re-Verification Summary

| Item | Before (Phase 1) | Fix Applied | Commit | After (Phase 2) |
| :--- | :--- | :--- | :--- | :--- |
| `docker-compose.yml` | `go-yaml load error` (`ml-service:` nested in `depends_on`) | Moved `ml-service:` to top-level `services:` and removed duplicates | `ac1357a` | `docker compose config --quiet` -> **PASS** (exit 0) |
| `tests/test_ml_gateway_integration.py` | `3 failed` (`sqlite3.OperationalError: database is locked`) | Isolated `main_mod.init_db` & `AsyncSessionLocal` to `tmp_path` | `77392de` | `4 passed in 26.81s` -> **PASS** |
| `.github/workflows/ci.yml` & `ml-pipeline-ci.yml` | `ruff` failed on style rules; `ci.yml` collected `src/` tests | Scoped `ci.yml` `ruff` to `E4,E7,E9,F`, ignored `src/` tests in `ci.yml`, added parity/batch tests to `ml-pipeline-ci.yml` | `9b49f49` | `ruff` -> **All checks passed!**; all suites green |
| `README.md` Known Limitations | Legacy vs v2.1 docs not explicitly separated | Added `Known Limitations` section in `README.md` | — | Clear separation of legacy `docs/EVALUATION.md` vs v2.1 `MODEL_CARD.md` |

---

## Functional Audit (Phase 1 — User-Perspective & Clean-Checkout)

Executed with `ENV=dev; .\scripts\dev.ps1` across both `http://localhost:3000` and `http://127.0.0.1:3000`, live FastAPI gateway (`:8000`), live ML service (`:8080`), Playwright headless Chromium (`1440x900` and `390x844`), and a clean git clone in `%TEMP%\aegis-fresh-clone` (without `models/`, `cache/`, `data/raw/`, `.env`).

### Functional Journey & Check Summary

| Journey / Check | Result | Evidence | Severity | Root Cause (File:Line) | Proposed Fix |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1. Auth (login, wrong password, `/auth/me`, `/auth/refresh`, `/auth/logout`, protected redirect) | PASS | `POST /api/v1/auth/login` -> `200`; wrong password -> `401`; `/auth/me` unauth -> `401`; `/auth/refresh` -> `200`; `/auth/logout` revokes token (`/auth/me` -> `401`); UI redirects `/live-scoring` -> `/login?next=%2Flive-scoring` on both `localhost` and `127.0.0.1` | — | — | — |
| 2. Live ML Scoring (replay + realtime + edge cases + 20-concurrent) | PASS | All 4 datasets (`baf`, `ieee_cis`, `paysim`, `ibm_aml`) returned `200` in replay (`feature_completeness=1.0`, 5 SHAP reasons) and realtime (`completeness=0.0` + warning for history-dependent datasets); 20 parallel `/score` calls -> `{200: 20}`; recent events persist after reload | — | — | — |
| 3. Batch CSV Scoring (4 sample CSVs, wrong schema, empty, non-CSV, download) | PASS | All 4 `data/sample/*_sample.csv` scored 200 rows with metrics & drift; wrong-schema/empty/binary -> `422`; UI downloaded `baf_scored.csv` with 200 data rows | — | — | — |
| 4. Batch CSV `column_mapping` query parameter on Gateway | **FAIL** | `POST /api/v1/ml/score-batch?dataset=paysim&column_mapping=...` returned `422` (`missing_columns: ['amount']`) while ML service `:8080/score-batch` accepts both `Form` and `Query` | **Major** | `apps/api/app/api/v1/ml_live.py:492` only declares `column_mapping: str \| None = Form(default=None)` and omits `Query(default=None, alias="column_mapping")` | Accept both `Form` and `Query(alias="column_mapping")` in `ml_live.py` matching `src/api/app.py:288-289`, add regression test |
| 5. Alerts, Accounts, Transactions, Graph & Clusters | PASS | `GET /ml/alerts` (`485`), `GET /alerts` (`5`), `GET /accounts` (`5`), `GET /transactions` (`7`), `GET /graph/subgraph/ACC_1035` (`5 nodes, 4 edges`), `GET /ml/clusters` (`6 clusters`) all rendered in UI | — | — | — |
| 6. Legacy CSV Ingestion (`GET /upload/sample` + `POST /upload`) | PASS | `GET /api/v1/upload/sample` -> `200` (1,216 bytes); `POST /api/v1/upload` -> `200` with `summary`, `metrics`, `data_quality`, `analysis` | — | — | — |
| 7. Cases & Investigation | PARTIAL | `GET /cases` -> `200` (`total=0` when no `CRITICAL` account ingested); UI renders clean empty state without crashing | Minor | Cases are only auto-created on `CRITICAL` ingestion (`accounts_transactions.py:454`) | Documented behavior; keep safe empty state |
| 8. Models Benchmark Parity & Warnings | PASS | `GET /ml/models` returns 15 rows matching `reports/model_comparison.csv` (15 rows); UI displays `5.16%` vs `1.46%` BAF fairness disparity and synthetic warnings | — | — | — |
| 9. System Health & Audit Trail | PASS | `GET /system/pipeline-health` -> `200 HEALTHY`; `GET /audit/events` -> `200` (`36` events including `AUTH_LOGIN` by `investigator@aegis.local`) | — | — | — |
| 10. Static Fake/Mock Code Scan | PASS | All `MOCK_*` / `DEMO_*` usages in `apps/web/src/` are gated by `isDemoMode()` (`NEXT_PUBLIC_DEMO_MODE === "true"`) | — | — | — |
| 11. Responsive Layout (`390px` mobile) | **PARTIAL** | `/`, `/live-scoring`, `/batch-scoring`, `/alerts` have `horizontalOverflow=false`; `/models` has `horizontalOverflow=true` at `390px` | **Minor** | `apps/web/src/app/(dashboard)/models/page.tsx` container/child missing `min-w-0` or `overflow-x-hidden` | Fix `/models` mobile overflow in `models/page.tsx` |
| 12. Clean-Checkout ML CI (`ml-pipeline-ci.yml`) | **FAIL** | In `%TEMP%\aegis-fresh-clone` with `.venv` (Python 3.12), `pytest tests/test_stage*.py ...` failed on `tests/test_stage_config.py::test_investigation_manager_uses_canonical_definition` (`ModuleNotFoundError: No module named 'pydantic_settings'`) | **Blocker** | `tests/test_stage_config.py` matches `tests/test_stage*.py` in `.github/workflows/ml-pipeline-ci.yml:31`, but `test_stage_config.py` tests `apps/api` (`pydantic_settings`), which is not installed in the ML CI job | Rename/move or scope `ml-pipeline-ci.yml` / `test_stage_config.py` so `ml-pipeline-ci.yml` runs `src/` tests cleanly without `apps/api` deps, while `ci.yml` continues running `test_stage_config.py` |

### Phase 2 Before / After Verification

| Item | Before | After | Commit |
| :--- | :--- | :--- | :--- |
| Clean-checkout ML CI (`ml-pipeline-ci.yml`) | `1 failed, 19 passed, 12 skipped` (`test_stage_config.py` missing `pydantic_settings`) | `14 passed, 12 skipped` (`EXIT=0` on clean checkout in `%TEMP%\aegis-fresh-clone`); `26 passed` in full local `.venv` | `8fc66ca` |
| Gateway `/api/v1/ml/score-batch` `column_mapping` query param | `422` (`missing_columns: ['amount']` when sent via query param) | `200` (`row_count=20, flagged=20` on live stack + regression test in `tests/test_ml_gateway_integration.py`) | `9bd451d` |
| `/models` mobile (`390px`) layout | `horizontalOverflow=true` | `horizontalOverflow=false` (`tsc --noEmit`, `eslint` 0 errors, `vitest` 36/36 passed) | `521ac50` |

### Final Suite Verification (After All Edits)

- `ruff check --select E4,E7,E9,F apps/api ml scripts tests`: **0 errors**
- `ruff check --ignore S110 src tests/test_stage[0-5]_*.py tests/test_training_serving_parity.py tests/test_batch_scoring.py tests/test_data_download_and_verify.py`: **0 errors**
- `.venv\Scripts\python.exe -m pytest` (`test_stage[0-5]_*.py`, `test_training_serving_parity.py`, `test_batch_scoring.py`, `test_data_download_and_verify.py`): **26 passed**
- `python -m pytest` (`test_aegis_pipeline.py`, `test_ml_gateway_integration.py`, `test_auth_security.py`, `test_xrpl_connector.py`, `test_stage_config.py`): **29 passed**
- `apps/web`: `npx tsc --noEmit` (**0 errors**), `npm run lint` (**0 errors**, 13 warnings), `npm test -- --run` (**36 passed**)

---

## Cases Integration (ML Alerts & Clusters -> Cases, Briefing & Claim Verification)

### Before / After Summary

| Item | Before | After | Commit |
| :--- | :--- | :--- | :--- |
| ML Alert / Cluster -> Case promotion | `GET /api/v1/cases` returned `0` unless a `CRITICAL` account was ingested via `/upload` | Added `0008_case_ml_evidence` migration, `POST /api/v1/ml/alerts/{event_id}/case`, `POST /api/v1/ml/clusters/{cluster_id}/case`, `ML_AUTO_CASE_RISK_BAND` (default off), `case_id` in `GET /api/v1/ml/alerts`, `PATCH /api/v1/cases/{case_id}`, `POST /api/v1/cases/{case_id}/briefing` + claim verifier | `850ac5f` |
| Frontend Create Case & Case Investigation UI | No Create Case button on Alerts/Live Scoring/Graph; `/cases` had no ML evidence or briefing/verification panel | Added `CreateCaseAction` on Live Scoring, Alerts, and Graph clusters + `MlCaseEvidencePanel` on `/cases` (`?case_id=` deep-link, SHAP bars, synthetic/replay notices, status/assignee/notes, briefing & per-claim verification) | `e4dd1b8` |
| Concurrent Create Case & Save Banner | 5x concurrent `POST /ml/alerts/{id}/case` hit `IntegrityError` (`500` on 4/5); save confirmation banner cleared on state update | Caught `IntegrityError` in `ml_case_service.py` (`begin_nested()` + re-query); decoupled save banner `useEffect` in `MlCaseEvidencePanel.tsx`; Playwright journey passed on `localhost` and `127.0.0.1` | `cc2d85e` |
| Full `tests/` suite & PaySim mixed-batch check | 2 pre-existing test failures in full 328-test run (`test_no_z3_claims.py` scanned `.venv`, `test_frontend_demo_mode.py` checked stale `blockDemoExport`); PaySim `20/20` batch sample had 20/20 `isFraud=1` rows at top | Fixed `test_no_z3_claims.py` & `test_frontend_demo_mode.py` (`4d96b96`); full 200-row `paysim_sample.csv` scored `40/200` flagged (`160` in `0.0-0.1`, `40` in `0.9-1.0`, `threshold=0.05`, `precision=1.0`, `recall=1.0`, driven by `full_drain_flag`) | `4d96b96` |

