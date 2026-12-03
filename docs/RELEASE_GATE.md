# AEGIS `v2.0.0` — Final Release Gate, Verification Record & Evidence Ledger

**Release Version:** `2.0.0` (`VERSION`, `apps/api/pyproject.toml`, `apps/web/package.json`, `Settings.APP_VERSION`)  
**Git Commit Hash:** `2baa00f09c494e6750fd303bc20dc7d24195580f` (`HEAD` at validation time, plus verified `v2.0.0` working-tree changes)  
**Assessment Date:** December 4, 2026  

**Validation Environment:**
- **Host OS & GPU:** `Windows 11 (10.0.26300-SP0)` with `WSL2 Ubuntu 24.04`, `NVIDIA GeForce RTX 4050 Laptop GPU` (CUDA enabled)
- **Host Runtime:** `Python 3.13.14`, `PyTorch 2.11.0+cu128`, `Node v24.17.0`
- **Container Runtime:** `python:3.13-slim` (`Python 3.13.18`, Debian `13.8`, `PyTorch 2.11.0+cpu`), `node:22-alpine` (`Alpine 3.24.4`), `pgvector/pgvector:pg16` (`PostgreSQL 16.16`), `redis:7-alpine`

---

## 1. Release Readiness Verdict

- **Overall Verdict:** **`CONDITIONALLY RELEASE READY`** for software release (`v2.0.0`) and **`RELEASE READY` / `PASS`** for **INCURSION 2027 Hackathon Evaluation (Gate A)**; **`BLOCKED`** for **Financial Institution Pilot (Gate C)** and **General Banking Production GA (Gate D)**.
- **Condition Summary:** Software architecture, automated regression (`242/242`, `0` skipped), production application dependencies (`0` CVEs in `pip-audit` and `npm audit --omit=dev`), `11/11` Playwright Chromium E2E flows, 7-service Compose endurance + mid-load `SIGKILL` recovery, and clean PostgreSQL 16 DR (`13.11s` RTO) all **PASS**. Promotion to regulated financial production remains gated on external datasets (`IBM AML`, `PaySim`, `Elliptic`, `IEEE-CIS`), AWS S3 Object Lock (`object_lock_s3`), resolving/accepting remaining container base/image CVEs (`30` global-npm CLI HIGH/CRIT in `node:22-alpine`, `62` upstream-unfixed Debian `13.8` HIGH + `5` Python site-packages HIGH in `aegis-api`), and independent penetration testing + institutional calibration.

---

## 2. Automated Test Suite Results (Post-Final Edit, Live PostgreSQL 16)

| Suite / Command | Passed | Failed | Skipped | Duration | Scope |
|---|---:|---:|---:|---:|---|
| `pytest -q -rs` (with `AEGIS_TEST_POSTGRES_URL` active) | **242** | **0** | **0** | `130.76s` | Full backend, PostgreSQL 16 integration, PyJWT security, SSRF, RBAC, audit signing/revocation boundaries, distributed jobs, ML calibration/fidelity, backup/load (`tests/`) |
| `ruff check apps/api ml tests scripts` | — | **0** | — | `<2s` | Lint & static rules across Python codebase |
| `docker compose config -q` | — | **0** | — | `<1s` | Compose YAML & environment schema validation |
| `apps/web`: `npx tsc --noEmit` & `npm run build` | `14/14` routes | **0** | — | `~6.5s` | TypeScript strict check + Next.js `16.5.0` Turbopack production build |

---

## 3. Verified Security Scan & DAST Matrix

| Scanner / Probe | Scope | Outcome | Unresolved / Mitigated Findings |
|---|---|---|---|
| `pip-audit -r apps/api/requirements.txt` | API Python requirements (`PyJWT==2.15.1`) | **`PASS` (`0` CVEs)** | None |
| `npm audit --omit=dev` | Production JS deps (`next@16.5.0`, `react@19.3.1`) | **`PASS` (`0` vulns)** | None in runtime tree |
| `npm audit` (full) | JS + `devDependencies` | **`9` dev-only** | `6` moderate, `3` high, `0` critical exclusively in `@electron/universal`, `electron`, `electron-builder`, `extract-zip`, `minimatch`, `tar` (desktop packaging only; excluded from web image) |
| `bandit -r apps/api/app ml -ll` | Python AST (`18,588 LOC`) | **`PASS` (`0` H/M)** | `0` High, `0` Medium (`22` Low, `0` `#nosec`) |
| `semgrep --config auto apps/api/app ml apps/web/src` | `455` rules, `212` files | **`PASS` (2 triaged)** | `weights_only=True` at `ml/temporal/transformer.py:327` (False Positive); `pin_memory` perf hint at `ml/temporal/models_v2.py:319` |
| `gitleaks detect --source .` | Full Git history (`42` commits, `12.48 MB`) | **`PASS` (`0` leaks)** | None |
| `trivy fs .` | `requirements.txt`, `package-lock.json` | **`PASS` (`0` CVEs)** | `0` vulnerabilities, `0` secrets |
| `trivy image aegis-web:latest` (post-hardening) | `node:22-alpine` + `apk upgrade` + `npm ci --omit=dev` | **`0` OS / `0` app** | **`0` Alpine OS CVEs**, **`0` `/app/node_modules` CVEs**; `30` HIGH/CRIT inside base image global `/usr/local/lib/node_modules/npm/...` CLI (not invoked at runtime) |
| `trivy image aegis-api:latest` (post-hardening) | `python:3.13-slim` (`debian 13.8`) + `apt upgrade` | **`0` Critical** | `62` HIGH Debian `13.8` packages (`fixable=0` upstream) + `5` HIGH container site-packages (`msgpack 1.1.2`, `setuptools 70.3.0`, `urllib3 2.7.0`) |
| Authorized HTTP DAST (`scripts/run_dast_baseline.py`) | Live `:8000` API | **`7/7 PASS`** | Security headers, `/api/*` CSP, untrusted CORS non-reflection, `TRACE` `405`, JWT `alg=none` `401`, traversal/SQLi safety, `422` & `413` + CORS |

---

## 4. Machine Learning Validation Summary (`release_metrics_summary.json`)

- **Real-World ULB Credit Card (`OpenML 1597`, `N_test=56,962`, `0.1317%` fraud, majority baseline `99.8683%`):** `sup_xgboost_reg` (`ROC-AUC=0.9788`, `PR-AUC=0.7699`, `Recall@P>=0.80=0.7733`, `FP/1k=10.97`, `ECE=0.0002`, `TP=65, FP=624, TN=56263, FN=10`). *Single card transactions only (`graph_and_sequence_applicable=false`).*
- **Synthetic V4 Champion (`champion_model.joblib` = `random_forest_d12` w/ OOD `feature_envelope`):** `ROC-AUC=0.9964`, `PR-AUC=0.9793`, `F1=0.8955`, `ECE=0.027` (`TP=30, FP=7, TN=113, FN=0`). *Synthetic cohort.*
- **GNN Validation Calibration (`3` seeds, `phase6_phase7_study_report.json`):** `V4` test ECE reduced `GCN 0.1570->0.0405`, `GraphSAGE 0.1312->0.0358`, `GAT 0.2510->0.0328`; `V3.1` reduced `GCN 0.1375->0.0604`, `GraphSAGE 0.1084->0.0475`, `GAT 0.1269->0.0544`.
- **Cross-Generator Transfer (`V4 -> V3.1`):** Dropping `14` scale-shortcut features lifts `ROC-AUC` `0.8003 -> 0.8537`; OOD envelope escalates `24.80%` of shifted accounts to `ABSTAIN_HUMAN_REVIEW`.
- **Held-Out Checkpoint:** `temporal_transformer.pt` remains **`NOT_PROMOTED`** (`pr_auc=0.429508 < 0.50`, excluded from composite fusion).

---

## 5. Runtime, Browser E2E, Endurance & Crash Recovery Results

- **Docker Compose Runtime (`verify_compose_stack.py`):** `7/7` services verified (`migrate` `Exited 0`; `postgres`, `redis`, `api`, `worker`, `beat`, `web` all `healthy`); **Host/Container parity diff = `0.0`** across Champion, SHAP, Behavioral, Transformer (`inconsistent_version_warnings = []`); outbox dispatch, duplicate delivery idempotency, lease fencing, cancellation race protection, worker `SIGKILL`, Redis restart, and full restart persistence all **`PASS`**.
- **Phase 11 Endurance Suite (`verify_endurance_reliability.py`, `150.56s`):** `3x60` CSV uploads (`0` errors, `p95=1321.57 ms`); `30` concurrent reads at `8` concurrency (`0.0%` errors, `p95=772.93 ms`); **`8/8` Celery investigations completed across mid-load `worker SIGKILL`**; post-load audit chain **`VERIFIED`**; container RAM `aegis_web=53.33 MiB`, `aegis_api=340.9 MiB`, `aegis_worker=529.5 MiB`, `aegis_postgres=84.65 MiB` (`active:1, idle:8` PG connections).
- **Playwright Chromium E2E (`run_playwright_e2e.py`):** **`11/11` PASS**, `0` console errors, `0` uncaught page errors, `0` unexpected `5xx` across desktop (`1440x900`) and mobile (`390x844`, `0px` overflow).
- **PostgreSQL 16 Disaster Recovery (`verify_disaster_recovery.py`):** Backup (`0.466s`, `23` SHA-256 verified files) -> isolated clean DB `aegis_dr_test` restore + API verification (`13.11s` RTO, Alembic `0003_threat_memory_table`, row parity, tenant isolation `404`, audit `VERIFIED`).

---

## 6. Reproduction Commands & Artifact Locations

```powershell
# 1. Lint & Full PostgreSQL-enabled regression suite (requires running PG16 service)
ruff check apps/api ml tests scripts
$env:AEGIS_TEST_POSTGRES_URL="postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/aegis_test"
python -m pytest -q -rs

# 2. Frontend build & prod audit
cd apps/web; npx tsc --noEmit; npm run build; npm audit --omit=dev

# 3. Docker Compose parity, DAST & endurance (after setting DB_PASSWORD & SECRET_KEY)
docker compose up -d --no-build
python scripts/verify_compose_stack.py
python scripts/run_dast_baseline.py
python scripts/verify_endurance_reliability.py

# 4. Playwright E2E & PostgreSQL DR drill
python scripts/run_playwright_e2e.py
python scripts/verify_disaster_recovery.py
```

**Primary Artifact Paths:**
- Compose & Parity: [docs/evaluation/compose_runtime_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/compose_runtime_report.json)
- Endurance & Crash Recovery: [docs/evaluation/reliability_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/reliability_report.json)
- Browser E2E & Screenshots: [docs/evaluation/playwright_e2e_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/playwright_e2e_report.json), [docs/evaluation/e2e_screenshots/](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/e2e_screenshots)
- DAST Baseline: [docs/evaluation/dast_baseline_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/dast_baseline_report.json)
- Disaster Recovery: [docs/evaluation/dr_recovery_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/dr_recovery_report.json)
- ML Summary & Calibration: [docs/evaluation/release_metrics_summary.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/release_metrics_summary.json), [ml/models/phase6_phase7_study_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/phase6_phase7_study_report.json)
- Supply-Chain SBOMs: [docs/evaluation/sbom_python.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_python.cdx.json), [docs/evaluation/sbom_web.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_web.cdx.json)
- INCURSION 2027 Evidence Package: [deliverables/incursion-2027/evidence/](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/deliverables/incursion-2027/evidence)
