<p align="left">
  <img src="docs/assets/aegis-logo.png" alt="AEGIS Logo" width="280" />
</p>

# AEGIS (`v2.0.0`): Enterprise Multi-Layer Financial Fraud & Anti-Mule Intelligence Platform

> **AEGIS (`v2.0.0`)**: *An Enterprise Multi-Layer Framework for Explainable Mule-Account and Coordinated Financial Fraud Detection Using Distributed Asynchronous Execution, Graph Correlation, Cryptographically Verifiable Audit Chains, and Scientifically Grounded Multi-Model Baselines.*

---

## 🌟 Overview & Enterprise Production Architecture

AEGIS is an enterprise financial fraud detection and anti-money laundering (AML) intelligence platform built to surface complex coordinated money-mule networks, multi-hop structuring rings, and rapid pass-through conduits that evade traditional static rules.

The platform provides dual-mode flexibility:
1. **Lightweight Local Mode:** Zero-config SQLite database, in-process leased worker threadpool, and local audit verification for analyst laptops.
2. **Distributed Enterprise Mode:** Celery worker fleet, Redis broker & distributed rate limiting, PostgreSQL 16 primary state store with Alembic migrations, and Ed25519-signed audit chains with external WORM / S3 anchoring.

Every public claim, detector capability, and operational limitation is tracked with mathematical evidence in [`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md) and [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md).

> **Research Prototype Disclaimer:** The live ML models (`baf`, `ieee_cis`, `paysim`, `ibm_aml`) are trained on public and synthetic benchmark datasets and have **not** been validated on real production customer or UPI/NEFT rails. PaySim and IBM AML are synthetic benchmarks; PaySim scores are inflated by a simulator artifact (`full_drain_flag`) and must not be interpreted as real-world accuracy.

---

## ⚡ Live ML Scoring Integration (`src/api` + `apps/api` + `apps/web`)

```mermaid
flowchart LR
  Web["Next.js Console<br/>apps/web :3000"] -->|HTTP + JWT| Gateway["FastAPI Gateway<br/>apps/api :8000<br/>/api/v1/ml/*"]
  Gateway -->|httpx + retries + rate limit| ML["Standalone ML Service<br/>src/api :8080<br/>/score, /clusters, /health"]
  Gateway -->|Persist MlScoredEvent| DB[(SQLite / Postgres)]
  Gateway -->|Read metrics| CSV["reports/model_comparison.csv"]
  ML -->|SHAP + Champion Models| Models["models/"]
  ML -->|Cached Graphs| Cache["cache/"]
```

### Quick Start (Windows PowerShell)

One-command launcher (starts ML service `:8080`, FastAPI gateway `:8000`, and Next.js `:3000`):

```powershell
.\scripts\dev.ps1
```

Or start each service manually in separate terminals:

```powershell
# Terminal 1 — Standalone ML Inference Service (port 8080)
.\.venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080

# Terminal 2 — Gateway API (port 8000; set ENV=dev to seed local dev user)
cd apps\api
$env:ENV = "dev"
python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 3 — Web Console (port 3000; open http://127.0.0.1:3000 or http://localhost:3000)
cd apps\web
npm run dev -- --port 3000
```

### Key Environment Variables (`.env.example`)

- `ML_SERVICE_URL=http://127.0.0.1:8080`
- `ML_SERVICE_TIMEOUT_SECONDS=10.0`
- `ML_SCORE_RATE_LIMIT_PER_MINUTE=60`
- `ENV=dev` *(dev-only: seeds local test user `investigator@aegis.local` / `AegisLocal#2026` on startup; never created unless `ENV=dev`)*

### Replay Mode & Single-Record Feature Completeness

`POST /api/v1/ml/score` supports two scoring modes:
- **`mode="replay"` (with `transaction_id`):** Looks up the precomputed point-in-time test-split feature row (including `*_prior_*`, rolling velocity, and `graph_*` features) from `cache/<dataset>/replay_test.parquet`. Across 200 stratified test rows per dataset (`baf`, `ieee_cis`, `paysim`, `ibm_aml`), replay mode achieves `max_abs_diff = 0.000000` (`feature_completeness = 1.00`). Sample IDs can be fetched via `GET /api/v1/ml/replay-samples?dataset=ieee_cis`.
- **`mode="realtime"` (single raw `record`):** Stateless 1-row scoring. Exact parity holds for `baf` (`feature_completeness = 1.00`). For `ieee_cis`, `ibm_aml`, and `paysim`, history/graph features default to `0` or training medians unless supplied in `record`, and the response sets `feature_completeness < 1.0` with a `warning`. See [`MODEL_CARD.md`](MODEL_CARD.md).

### Batch CSV Scoring (`POST /api/v1/ml/score-batch` & `/batch-scoring`)

Upload a CSV file (max **50 MB**, max **500,000 rows**, processed in 50k-row chunks) for point-in-time feature computation inside the uploaded file, PSI/KS drift checks, optional evaluation metrics (when ground-truth labels are present), and downloadable scored CSV output:

| Dataset | Required CSV Columns | Optional Label Column |
| :--- | :--- | :--- |
| `baf` | `income`, `customer_age`, `credit_risk_score`, `velocity_6h`, `month` | `fraud_bool` |
| `ieee_cis` | `TransactionDT`, `TransactionAmt` | `isFraud` |
| `paysim` | `step`, `type`, `amount`, `nameOrig`, `oldbalanceOrg`, `nameDest`, `oldbalanceDest` | `isFraud` |
| `ibm_aml` | `timestamp_sec` (or `Timestamp`), `from_account`, `to_account`, `amount_paid`, `amount_received` | `is_laundering` / `Is Laundering` |

Sample 200-row raw-schema test-split CSVs (containing zero precomputed history/graph columns) are provided under `data/sample/` (`baf_sample.csv`, `ieee_cis_sample.csv`, `paysim_sample.csv`, `ibm_aml_sample.csv`).

**Parity & History Caveat:** Batch scoring reproduces offline scores **only** when the uploaded file contains enough historical context (or for row-level `baf`); otherwise scores are approximate and `feature_completeness` will be below `1.0`. On a contiguous 20,000-row test-split slice (without the preceding 85% train/val history):
- `baf`: `max_abs_diff = 0.000001`, `mean_abs_diff = 0.000000`, `mean_completeness = 1.0000`
- `ieee_cis`: `max_abs_diff = 0.790540`, `mean_abs_diff = 0.015957` (differs on `card_prior_*`, `device_prior_*`, and `graph_*` trained-graph degrees)
- `paysim`: `max_abs_diff = 1.000000`, `mean_abs_diff = 0.000300`, `mean_completeness = 0.5046` (differs on `orig_prior_*`, `dest_prior_*`, `rapid_passthrough_flag`)
- `ibm_aml`: `max_abs_diff = 0.913038`, `mean_abs_diff = 0.026538`, `mean_completeness = 0.7561` (differs on `from_prior_*`, `to_prior_*`, `from_hours_since_last_tx`)

### Console Views & Screenshots

- **Live ML Scoring (`/live-scoring`)**: Scenario presets (`baf`, `ieee_cis`, `paysim`, `ibm_aml`), replay mode (`mode="replay"`), score/risk-band card, ranked relative SHAP feature drivers, and completeness/offline banners.
- **Batch CSV Scoring (`/batch-scoring`)**: Drag-and-drop CSV upload, client-side schema check & column-mapping editor, score histogram, PSI/KS drift check, and downloadable scored CSV.
- **Security Alerts (`/alerts`)**: Persisted ML scored alerts table with dataset/band/date filters, sorting, pagination, and SHAP inspection modal.
- **Graph Network (`/graph`)**: D3 force-directed visualization of flagged mule/shared-attribute clusters from `/api/v1/ml/clusters`.
- **Model Intelligence (`/models`)**: Cross-dataset benchmark table (`reports/model_comparison.csv`), BAF age-group FPR disparity (`5.16%` vs `1.46%`), and PaySim `full_drain_flag` limitation banner.

![Live ML Scoring](docs/assets/screenshot-live-scoring.png)
*Live ML Scoring (`/live-scoring`) in IEEE-CIS replay mode showing risk score, threshold decision, and normalized SHAP attributions.*

![Batch CSV Scoring](docs/assets/screenshot-batch-scoring.png)
*Batch CSV Scoring (`/batch-scoring`) after uploading `data/sample/baf_sample.csv` with schema check, metrics, histogram, and top flagged rows.*

![Live ML Alerts](docs/assets/screenshot-ml-alerts.png)
*Security Alerts (`/alerts`) showing persisted Live ML Scored Alerts & History.*

![Mule Clusters](docs/assets/screenshot-mule-clusters.png)
*Graph Network (`/graph`) displaying Flagged Mule & Shared-Attribute Clusters.*

![Model Benchmarks](docs/assets/screenshot-model-benchmarks.png)
*Model Intelligence (`/models`) showing benchmark caveats, BAF age-group FPR disparity (`5.16%` vs `1.46%`), and cross-dataset metrics.*

To regenerate these screenshots locally while the dev servers are running:

```powershell
$env:PW_PATH = "$env:TEMP\pw-capture\node_modules\playwright"
node scripts/capture_screenshots.mjs
```

### ML Alert & Cluster -> Case Investigation Workflow

Flagged ML scoring events and cached mule clusters connect directly into the AEGIS Cases & Investigation workflow:

1. **Score & Flag:** Score a transaction on `/live-scoring` (`POST /api/v1/ml/score`) or `/batch-scoring` (`POST /api/v1/ml/score-batch`), or inspect flagged alerts on `/alerts` (`GET /api/v1/ml/alerts`).
2. **Create Case (Idempotent, Org-Scoped):** Click **Create case** (`POST /api/v1/ml/alerts/{event_id}/case`) or **Create case from cluster** on `/graph` (`POST /api/v1/ml/clusters/{cluster_id}/case`). Calling again returns the existing case (`created: false`). Optional env flag `ML_AUTO_CASE_RISK_BAND=CRITICAL` (default off) auto-creates a case on `CRITICAL` live scores.
3. **Investigate, Assign & Note:** Open `/cases?case_id=...` to inspect the structured ML evidence (`score`, `threshold`, SHAP bars, `dataset`, `model_version`, replay/synthetic notices), update status/assignee, and append notes (`PATCH /api/v1/cases/{case_id}`).
4. **Briefing & Claim Verification:** Click **Generate Briefing** (`POST /api/v1/cases/{case_id}/briefing`) to generate an Ollama or deterministic-fallback summary and verify every cited score, threshold, dataset, model version, SHAP feature, and entity against stored evidence. All actions are recorded in `/audit`.

To verify the end-to-end Playwright Cases journey locally (`ENV=dev; .\scripts\dev.ps1` running):

```powershell
$env:PW_PATH = "$env:TEMP\pw-capture\node_modules\playwright"
node scripts/verify_cases_journey.mjs
```

### Known Limitations

- **Public/Synthetic Training Data:** The v2.1 `src/` ML models (`baf`, `ieee_cis`, `paysim`, `ibm_aml`) are trained on public/synthetic benchmarks (not live customer or UPI/NEFT bank rails). Legacy evaluation numbers in `docs/EVALUATION.md` apply to the original `ml/` synthetic generator only and are separate from `REPORT.md` / `MODEL_CARD.md`.
- **Single-Record & Batch History:** `POST /api/v1/ml/score` in `realtime` mode defaults history/graph features on `ieee_cis`, `ibm_aml`, and `paysim` (`feature_completeness < 1.0`); use `mode="replay"` or `POST /api/v1/ml/score-batch` with sufficient entity history.
- **Two Python Environments on Windows:** `src/` (`src/api`) requires Python 3.12 (`.venv/`) for PyTorch/PyG/LightGBM/XGBoost; `apps/api` and `ml/` run on system Python 3.13 with `apps/api` on `PYTHONPATH`.
- **Optional Local Services:** When Ollama is not installed/running, the 12-stage investigation pipeline uses deterministic narrative fallback. Live PostgreSQL 16 + Celery/Redis workers require Docker (`docker compose up`) or local Postgres/Redis instances.

---

## 🏛️ System Architecture

AEGIS executes twelve end-to-end investigation pipeline stages orchestrated asynchronously via distributed workers:

| # | Stage | Label | Description & Engine |
| :--- | :--- | :--- | :--- |
| 1 | `DATA_INGESTION` | Data Ingestion | High-throughput bounded transaction ingestion (`apps/api/app/services/ingestion.py`) |
| 2 | `PREPROCESSING` | Preprocessing & Data Quality | Schema validation, duplicate filtering, ISO-8601 normalization (`ml/preprocessing/`) |
| 3 | `TEMPORAL_ANALYSIS` | Temporal Velocity & Structuring Rules | Sliding-window burst, structuring, and velocity rules (`ml/temporal/engine.py`) |
| 4 | `TRANSFORMER_INFERENCE` | Transformer Sequence Inference | 2-layer sequence Transformer (refused in serving if metadata unverified) |
| 5 | `BEHAVIORAL_ANALYSIS` | Behavioral Outlier Detection (Isolation Forest) | Unsupervised `IsolationForest` across 8 behavioral dimensions (`ml/behavioral/`) |
| 6 | `GRAPH_CORRELATION` | Graph Correlation & Cycle Analysis | Directed `NetworkX` graph heuristics: fan-in, fan-out, conduits, cycles |
| 7 | `SHAP_EXPLANATION` | SHAP Feature Attribution (TreeExplainer) | `shap.TreeExplainer` attribution with strictly verified additivity ($\le 10^{-5}$) |
| 8 | `FORMAL_VERIFICATION` | Rule-Based Evidence Verification | Rule-based ledger assertions grounding evidence and claims |
| 9 | `THREAT_MEMORY` | Threat Memory Retrieval & Vector Search | Historical pattern similarity matching via cosine vector search |
| 10 | `EVIDENCE_FUSION` | Multi-Layer Evidence Fusion | Evidence-weighted composite risk synthesis explicitly labeled `UNVALIDATED_RISK_INDEX` |
| 11 | `OLLAMA_INVESTIGATION` | Local Investigation Intelligence (Ollama) | Local LLM investigative narrative or deterministic fallback |
| 12 | `FINAL_DOSSIER` | Final Compliance Dossier Compilation | Auditable investigation dossier artifact with stage traces |

```
[1] DATA_INGESTION ──────► Bounded 1-hop / 2-hop Subgraph Loader + Optional Trusted-Proxy JA3 (`ENABLE_JA3_SIGNAL`)
      │
      ▼
[2] PREPROCESSING ────────► Schema normalization, deduplication, quality profiling, JA3 regex check
      │
      ▼
[3] TEMPORAL_ANALYSIS ────► Velocity bursts, pass-through, structuring, P0 + Weak/Moderate JA3 Signals
      │
      ▼
[4] TRANSFORMER_INFERENCE ► Gated / Refused on missing provenance metadata
      │
      ▼
[5] BEHAVIORAL_ANALYSIS ──► Isolation Forest anomaly detector on behavioral features
      │
      ▼
[6] GRAPH_CORRELATION ────► GraphIntelligenceV2 (NetworkX) + Additive Live SAGE->GAT->SAGE GNN (`ENABLE_LIVE_GNN`)
      │
      ▼
[7] SHAP_EXPLANATION ─────► TreeExplainer + Top GAT Neighbor Attention Drivers
      │
      ▼
[8] FORMAL_VERIFICATION ──► Ledger grounding assertions on all claims
      │
      ▼
[9] THREAT_MEMORY ────────► Pattern similarity against known synthetic typologies
      │
      ▼
[10] EVIDENCE_FUSION ─────► EvidenceFusionV2 (RF + Learned/Config GNN Stacker, Uncertainty & Abstention Gate)
      │
      ▼
[11] OLLAMA_INVESTIGATION ► Local narrative synthesis (or deterministic fallback)
      │
      ▼
[12] FINAL_DOSSIER ───────► Immutable Ed25519-signed investigation dossier & audit chain
```

### Hybrid ML Upgrades (Feature-Flagged & Honest Validation)
- **Public AML Retraining (`ml/training/train_champion_ibm_aml.py`):** Chronological + entity-disjoint IBM AML (`HI-Small` / `HI-Medium`) trainer reusing exact serving `FeatureExtractorV2` 52 causal features, validation isotonic calibration, 3-seed baselines, cross-dataset generalization (`IBM AML <-> Synthetic V4`), and 1-step champion rollback (`--rollback`). Fails closed (`NOT_RUN_MISSING_LOCAL_DATASET`) when local IBM AML CSVs are absent.
- **Live Hybrid GNN (`ENABLE_LIVE_GNN=false` default):** Pure-PyTorch `HybridGraphSAGEGATNet` (`SAGEConv -> GATConv -> SAGEConv` with residual skip & GAT attention explainability) served via `ml/graph/gnn_service.py` with SHA-256 `ModelRegistry` verification, bounded K-hop per-org subgraphs, and a `300 ms` timeout gate failing closed (`gnn_unavailable` -> `EvidenceFusionV2` uncertainty / `ABSTAIN_HUMAN_REVIEW`). **Note:** Shipped `gnn_sage_gat.pt` checkpoint is validated on `synthetic_v4_chronological` only (`UNVALIDATED` on real banking/UPI traffic).
- **Trusted Reverse-Proxy JA3 (`ENABLE_JA3_SIGNAL=false` default):** Accepts `X-JA3-Hash` strictly from allowlisted proxies / shared secret ([docs/NGINX_JA3_SETUP.md](docs/NGINX_JA3_SETUP.md), [docker/nginx/ja3-proxy.conf](docker/nginx/ja3-proxy.conf)), enforces lowercase 32-hex validation, masks PII logs, persists in `transactions.ja3_hash` (reversible Alembic `0006`), and emits `SHARED_JA3_ACCOUNTS` / `JA3_KNOWN_AUTOMATION` / `JA3_ROTATION` strictly as capped weak-to-moderate corroborating signals.

---

## 🔒 Enterprise Security & Reliability Engineering

- **PostgreSQL 16 Enterprise Database:** Complete schema parity, asyncpg connection pooling, driver timeouts, transaction boundaries, and versioned Alembic migrations (`0001_baseline_schema`, `0002_production_hardening`).
- **Distributed Investigation Engine:** Celery + Redis task execution backed by a PostgreSQL-authoritative transactional outbox (`job_outbox`), worker leases with conditional atomic updates, worker heartbeats, exponential backoff retries, and cooperative cancellation.
- **Cryptographic Audit Trail (Ed25519):** Canonical JSON schema v2 serialization, `pg_advisory_xact_lock` append concurrency, Ed25519 asymmetric signatures, key rotation, signed periodic checkpoints (`audit_checkpoints`), local & S3 Object Lock external anchoring, and an offline auditor verification tool (`scripts/verify_audit_manifest.py`).
- **Scientific ML Rigor:**
  - Multi-seed baselines (LogisticRegression, RandomForest, XGBoost, IsolationForest) across layer ablations.
  - Probability calibration benchmark (Platt scaling & Isotonic regression reducing test ECE from `0.252` to `0.019`).
  - Serving contract: Live fraud score is strictly output as `score_type="UNVALIDATED_RISK_INDEX"` with `calibration_status="UNAVAILABLE"`.
  - Explainability fidelity suite verifying SHAP additivity error (`0.0`), progressive deletion safety gain, insertion risk gain, and perturbation stability.
  - Drift monitoring: Population Stability Index (PSI) and 2-sample Kolmogorov-Smirnov (KS) test.
- **Security Hardening:** Distributed Redis rate limiting on `/auth/login` (5/min) and `/auth/refresh` (30/min), RBAC user management (`/auth/users`), upload path traversal validation (`validate_upload_filename`), CSV formula injection prevention, and global 403 `AUTHZ_DENIED` security auditing.
- **Observability:** Prometheus `/metrics` endpoint, structured JSON logging with correlation IDs, and standard `/health/live`, `/health/ready`, and `/health/startup` probes.

---

## 🚀 Quickstart & Deployment

### 1. Local Development (Lightweight / Zero-Config)

AEGIS deliberately uses **two Python environments**. Do not merge them: the ML pins (`requirements.txt`, Python 3.12) and the gateway pins (`apps/api/requirements.txt`, Python 3.13) resolve to different FastAPI, SQLAlchemy, pandas, and numpy versions.

| Component | Interpreter | Dependencies |
| :--- | :--- | :--- |
| ML pipeline + `src/api` (:8080) | `.venv` Python 3.12 | `requirements.txt` |
| Gateway `apps/api` (:8000) | system Python 3.13 | `apps/api/requirements.txt` |
| Web console (:3000) | Node.js 20+ | `apps/web/package.json` |

```powershell
# 0. One-time: create the ML venv with uv (.venv has NO pip; `uv pip` is the installer)
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 1. One-time: gateway dependencies in the system Python 3.13 environment
python -m pip install -r apps\api\requirements.txt
# NEVER install apps/api/requirements.txt into .venv: it downgrades the ML stack.

# 2. One-time: web env file (gitignored, never commit it)
Copy-Item apps\web\.env.example apps\web\.env.local
# Next.js reads apps/web/.env.local, NOT the repository-root .env.
# If the API is not on http://<current-host>:8000, set NEXT_PUBLIC_API_URL there.

# 3. Initialize database and provision an administrator (gateway interpreter)
python scripts\migrate_database.py
python scripts\create_user.py --email admin@aegis.local --full-name "Lead Investigator" --org "Financial Intelligence Unit" --role ADMIN

# 4. Recommended: start ML (:8080), gateway (:8000), and web (:3000) together
.\scripts\dev.ps1
```

`.\scripts\run_local.ps1` also starts all three services in separate windows. Running only the gateway makes every `/api/v1/ml/*` route return `503` because the ML service is offline.

Manual start (same split):

```powershell
# ML service — .venv Python 3.12
.\.venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080

# Gateway — system Python 3.13, NOT .venv
cd apps\api
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Web console
cd apps\web
npm install
npm run dev
```

### Backend & ML test suites (two-interpreter setup)

```powershell
# 1. ML Pipeline suite (.venv Python 3.12)
.\.venv\Scripts\python.exe -m pytest tests/test_stage0_utils.py tests/test_stage1_baf.py tests/test_stage2_paysim.py tests/test_stage3_ieee_cis.py tests/test_stage4_ibm_aml.py tests/test_stage5_api.py tests/test_training_serving_parity.py tests/test_batch_scoring.py tests/test_data_download_and_verify.py -q

# 2. Core AEGIS, Security, Ingestion & Gateway suite (system Python 3.13, matching CI)
python -m pytest -q --tb=short --ignore=tests/test_postgresql_integration.py --ignore=tests/test_stage0_utils.py --ignore=tests/test_stage1_baf.py --ignore=tests/test_stage2_paysim.py --ignore=tests/test_stage3_ieee_cis.py --ignore=tests/test_stage4_ibm_aml.py --ignore=tests/test_stage5_api.py --ignore=tests/test_training_serving_parity.py --ignore=tests/test_batch_scoring.py --ignore=tests/test_data_download_and_verify.py
```

Large CSV imports run as background jobs. The gateway validates and writes transactions in chunks, screens account activity across the file, and builds a bounded detection context around the shortlisted accounts. The result reports how many accounts received detailed analysis and warns when the context was limited. `INGESTION_CSV_CHUNK_ROWS` and `INGESTION_DETECTION_CONTEXT_ROWS` default to 10,000 rows each.

### Frontend checks (console)

```bash
cd apps/web
npx tsc --noEmit   # types
npm run lint       # eslint (flat config, Next 16 ruleset)
npm run build      # production build
npm test           # Vitest unit tests (risk model, status, exports, primitives)
npm run test:e2e   # Playwright route/RBAC smoke suite (demo mode)
```

`scripts/run_playwright_e2e.py` remains the end-to-end suite for the full live
stack (PostgreSQL + FastAPI + production build). `npm run test:e2e` is a
lighter, demo-mode browser smoke suite and does not replace it.

---

## 📦 Data setup (Kaggle Raw Datasets)

AEGIS expects the four public fraud/AML benchmark datasets under `data/raw/` (gitignored; configured in `configs/datasets.yaml` within a **< 6 GB** raw budget, requiring **>= 15 GB** free disk space before download):

1. **Kaggle API Token Setup (never commit `kaggle.json` or `.env`):**
   - Sign in to Kaggle → **Settings** → **API** → **Create New Token** (downloads `kaggle.json`).
   - **Linux / WSL:** place at `~/.kaggle/kaggle.json` and run `chmod 600 ~/.kaggle/kaggle.json`
   - **Windows:** place at `%USERPROFILE%\.kaggle\kaggle.json`
   - Or set `KAGGLE_USERNAME` + `KAGGLE_KEY` (or `KAGGLE_API_TOKEN`) in your environment / `.env`.
   - **WSL2 Tip:** If your repo lives under `/mnt/c/...`, disk extraction and scanning will be slow; move it to the Linux filesystem (`~/aegis-fraud-detection`) for best performance.

2. **Competition Rules Acceptance (`ieee_cis`):**
   - Before downloading IEEE-CIS (`ieee-fraud-detection`), visit <https://www.kaggle.com/competitions/ieee-fraud-detection/rules> with the same Kaggle account and click **I Understand and Accept**; otherwise Kaggle returns `403 Forbidden`.
   - Only `train_transaction.csv` and `train_identity.csv` are downloaded (`test_*` files are skipped).

3. **Download & Verify Commands:**
   ```bash
   # Verify configured slugs, download datasets into data/raw/<name>/, unzip, prune IBM AML Medium/Large, and verify
   make verify-slugs
   make download-data
   make verify-data

   # Single dataset or force re-download
   python scripts/download_data.py --dataset ibm_aml
   python scripts/download_data.py --dataset paysim --force
   python scripts/verify_data.py
   ```

4. **Expected Folder Layout (`data/raw/`):**
   ```text
   data/raw/
   ├── baf/        # Feedzai NeurIPS 2022 Bank Account Fraud CSVs (~1M rows/variant, label: fraud_bool)
   ├── ieee_cis/   # train_transaction.csv (~590k rows, label: isFraud) & train_identity.csv
   ├── ibm_aml/    # HI-Small_Trans.csv, LI-Small_Trans.csv (label: Is Laundering), *_Patterns.txt only
   └── paysim/     # PS_*_log.csv (~6.36M rows, label: isFraud)
   ```

5. **Manual Fallback:**
   If behind a firewall or corporate proxy, download the archives manually from the Kaggle dataset/competition pages (`configs/datasets.yaml` lists each slug), extract each dataset into `data/raw/<dataset_name>/` (remove any `*Medium*`/`*Large*` IBM AML files and delete `.zip`s), then run:
   ```bash
   python scripts/verify_data.py
   ```

---

## 🧠 Reproducible ML Pipeline (`src/`) & Inference Service

### 1. Python 3.12 CUDA Environment Setup
```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe --index-url https://download.pytorch.org/whl/cu126 torch
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```
*(WSL2 fallback: only needed if native Windows PyG installation fails; keep the repo on native Linux ext4 `~/` rather than `/mnt/c/` if using WSL2.)*

### 2. Running Stages on Windows Without `make`
Use `scripts/run_all.ps1` or invoke `python -m src.train` directly from `.venv`:
```powershell
# Run individual stages
.venv\Scripts\python.exe -m src.train --dataset baf --model all --config configs\baf.yaml
.venv\Scripts\python.exe -m src.train --dataset paysim --model all --config configs\paysim.yaml
.venv\Scripts\python.exe -m src.train --dataset ieee_cis --model all --config configs\ieee_cis.yaml
.venv\Scripts\python.exe -m src.train --dataset ibm_aml --model all --config configs\ibm_aml.yaml

# Or via PowerShell / Makefile targets (setup, download-data, verify-data, train-all, evaluate, test, serve)
.\scripts\run_all.ps1 -Task test
.\scripts\run_all.ps1 -Task train-all
.\scripts\run_all.ps1 -Task serve
```

### 3. Inference API (`src/api/app.py`)
```powershell
.venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080
```
Sample request & observed response (`models/baf/xgboost.joblib`):
```json
POST /score
{
  "record": {
    "income": 0.8,
    "name_email_similarity": 0.12,
    "customer_age": 55,
    "proposed_credit_limit": 1500.0,
    "velocity_6h": 8000.0,
    "velocity_24h": 12000.0,
    "velocity_4w": 15000.0,
    "payment_type": "AC",
    "employment_status": "CA",
    "housing_status": "BA",
    "source": "INTERNET",
    "device_os": "windows"
  },
  "top_k": 3
}
```
```json
{
  "dataset": "baf",
  "model_name": "xgboost",
  "fraud_score": 0.158559,
  "threshold": 0.112523,
  "flagged": true,
  "risk_band": "HIGH",
  "top_reasons": [
    {"feature": "housing_status__te", "value": 170.5435, "shap_impact": 0.58867},
    {"feature": "name_email_similarity", "value": -0.7093, "shap_impact": 0.35813},
    {"feature": "velocity_24h", "value": 3.7341, "shap_impact": -0.28571}
  ]
}
```

### 4. Benchmark Summary (`reports/model_comparison.csv`)
*(Note: `PR-AUC` depends directly on `eval_prevalence` and is not comparable across datasets with different fraud rates.)*

| Dataset | Best Model | Device | Eval Prevalence | PR-AUC | ROC-AUC | Recall @ 1% FPR | Precision@1000 | F1 | ECE |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baf` | `xgboost` | `cuda` | `0.014746` | `0.1984` | `0.8954` | `0.2507` | `0.3070` | `0.2838` | `0.0032` |
| `paysim` (`realtime`) | `lightgbm` | `cpu` | `0.004196` | `0.9980` | `0.9991` | `0.9983` | `1.0000` | `0.9989` | `0.0000` |
| `ieee_cis` | `lightgbm` | `cpu` | `0.034804` | `0.5163` | `0.8977` | `0.4450` | `0.8630` | `0.4270` | `0.0039` |
| `ibm_aml` | `lightgbm` | `cpu` | `0.002044` | `0.3836` | `0.9747` | `0.7159` | `0.5700` | `0.4425` | `0.0005` |
| `ibm_aml` | `stacked_ensemble` | `cpu` | `0.002044` | `0.3504` | `0.9823` | `0.7306` | `0.4740` | `0.3939` | `0.0005` |

See [`REPORT.md`](REPORT.md), [`MODEL_CARD.md`](MODEL_CARD.md), and [`LEAKAGE_NOTES.md`](LEAKAGE_NOTES.md) for full metrics, fairness slicing, pattern-level AML results, and leakage controls.

### 2. Distributed Enterprise Production (PostgreSQL + Redis + Celery)

```bash
# 1. Configure production environment
cp .env.example .env
# Set DATABASE_URL=postgresql+asyncpg://aegis:PASSWORD@host:5432/aegis
# Set CELERY_BROKER_URL=redis://host:6379/0
# Set REDIS_URL=redis://host:6379/1
# Set AUDIT_SIGNING_KEY_PATH=C:/Users/<you>/.aegis/audit_ed25519.pem (see "Audit signing key" below)

# 2. Apply database migrations
python scripts/migrate_database.py

# 3. Start Celery worker fleet
cd apps/api
celery -A app.worker.celery_app.celery worker --loglevel=info --concurrency=4

# 4. Start FastAPI gateway
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4

# 5. Build and launch Next.js web application
cd apps/web
npm run build
npm run start -- -p 3000
```

### Audit signing key (Ed25519)

The audit chain is always SHA-256 hash-linked, but Ed25519 signatures are only added when a signing key is configured. Without a key, `GET /api/v1/audit/verify` reports `signing.signing_configured: false`, `signed_events: 0`, and checkpoints are anchored but **unsigned** (`"signed": false`). The console labels them "unsigned" rather than claiming a signed seal.

Generate the private key **outside the repository** and keep it out of git and the database:

```powershell
# Windows PowerShell — writes only to your profile, never to the repo.
New-Item -ItemType Directory -Force "$env:USERPROFILE\.aegis" | Out-Null
python -c "from cryptography.hazmat.primitives import serialization as s; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K; open(r'%USERPROFILE%\.aegis\audit_ed25519.pem','wb').write(K.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()))"
```

Then configure the gateway via gitignored `.env` / environment variables:

```bash
AUDIT_SIGNING_KEY_PATH=C:/Users/<you>/.aegis/audit_ed25519.pem
AUDIT_SIGNING_KEY_ID=aegis-local-2026-01        # optional but recommended
# For key rotation only: map of historical key_id -> public key PEM/b64 (JSON).
AUDIT_PUBLIC_KEYS_PATH=C:/Users/<you>/.aegis/audit_public_keys.json
```

Restart the gateway and confirm `GET /api/v1/audit/verify` now reports `signing_configured: true`, new entries increment `signed_events`, and `POST /api/v1/audit/checkpoints` returns `"signed": true`. To rotate: stop signing with the old key, add its public key to `AUDIT_PUBLIC_KEYS_PATH`, then set a new `AUDIT_SIGNING_KEY_ID`/key. Never commit the private key, and never paste it into logs or the database.

### 3. Docker Compose Stack (`8` Services + Optional Prometheus Profile = `9`)

```powershell
# Configure non-default production secrets (never use .env dev defaults in production)
$env:ENVIRONMENT="production"; $env:DEBUG="false"
$env:DB_USER="aegis"; $env:DB_PASSWORD="<strong-pg-password>"; $env:DB_NAME="aegis"
$env:SECRET_KEY="<unique-48-char-secret>"
$env:AEGIS_PII_MASK_SALT="<unique-pii-mask-salt>"

# Validate config, build images (python:3.13-slim + node:22-alpine), and start stack
docker compose config --quiet
docker compose up -d --build

# Verify migrate (Exited 0) and postgres, redis, api, worker, beat, web all report (healthy)
docker compose ps -a
```

**Optional TimescaleDB shadow store (Phase 2, off by default).** The base
Compose stack keeps `pgvector/pgvector:pg16`. To run against the TimescaleDB HA
image (which also ships pgvector) with its own `timescale_data` volume, add the
override and migrate:

```powershell
docker compose -f docker-compose.yml -f docker-compose.timescale.yml up -d postgres
python scripts/migrate_database.py --target head   # creates the guarded shadow hypertable at 0010
python scripts/timescale_backfill.py --org-id <tenant-uuid>   # chunked/resumable backfill + parity summary
```

`transactions` remains the source of truth; `TIMESCALE_ENABLED` and
`TIMESCALE_READS_ENABLED` default to `false`, and API reads are not cut over to
the hypertable. See `docs/v3/evidence/2026-12-17-timescale-phase2.md` for the
verified scope and `docs/v3/MIGRATION_PLAN.md` for rollback.

**Optional Redis online feature store (Phase 3, off by default).** With Redis
running and the outbox consumer active, set `EVENT_OUTBOX_ENABLED=true`,
`EVENT_OUTBOX_TRANSACTION_ENABLED=true` and `REDIS_FEATURES_ENABLED=true` to
project `transaction.ingested` events into versioned per-entity hashes under
`aegis:feat:{org}:{entity}:v1` (1 h/24 h velocity, pass-through, device and geo
state, TTL). `REDIS_FEATURES_READS_ENABLED=true` only marks fresh reads
`usable_for_scoring`; **scoring still uses the batch pipeline** and is not cut
over to Redis. Inspect freshness/lag via `/api/v1/system/pipeline-health`
(`services.feature_store`) or:

```powershell
python scripts/redis_features.py status
python scripts/redis_features.py read --org-id <tenant-uuid> --entity-id <account-id>
python scripts/redis_features.py clear --org-id <tenant-uuid> --yes   # bounded SCAN
```

Stale/missing/schema-mismatch/unavailable states are explicit and never
reported as fresh. See `docs/v3/evidence/2026-12-17-redis-features-phase3.md`
for the verified scope and `docs/v3/MIGRATION_PLAN.md` §3 for rollback.

---

## 🧭 Detection Threshold Configuration

Detection thresholds live in `config/detection_thresholds.yaml` (single source of truth). Resolution precedence is:

1. **Explicit environment / `Settings` override** (e.g. `GEO_MAX_SPEED_KMH`, `SHARED_IP_ALLOWLIST`) — wins when set.
2. **`config/detection_thresholds.yaml`** — used by `P0Config`, `TemporalAnalysisEngine`, `GraphIntelligenceV2`, and P1/P2 signals.
3. **Code fallback** — only for a missing YAML key, so a partial config still boots.

Point `AEGIS_DETECTION_CONFIG` at an alternate YAML file to test or deploy a different policy bundle.

---

## 🌐 XRP Ledger (XRPL) International Payment Connector

AEGIS includes a cross-border payment connector (`ml/ingestion/xrpl_adapter.py` + `apps/api/app/services/xrpl_ingestor.py`) powered by pinned `xrpl-py==5.2.1` to ingest validated `Payment` transactions (`tesSUCCESS`, partial-payment-safe via `meta.delivered_amount`) into the standard preprocessing pipeline.

- **Network & Transport:** Defaults to XRPL **Testnet** (`XRPL_NETWORK=testnet`); switch to **Mainnet** via `.env` (`XRPL_NETWORK=mainnet`, or custom `XRPL_RPC_URL` / `XRPL_WS_URL`). Supports `poll` (JSON-RPC `account_tx` with per-account DB cursor resumption in `xrpl_account_cursors` and transaction-hash deduplication) and `subscribe` (WebSocket stream with exponential reconnect/rate-limit backoff).
- **Currency & Precision:** Avoids mixing incompatible currencies in `amount` (`XRPL_CURRENCY_MODE=xrp_only` drops IOUs cleanly; `convert` converts issued-token `Decimal` amounts to `XRPL_REFERENCE_CURRENCY` using `XRPL_CONVERSION_RATES_JSON`).
- **Country Metadata:** Optional `source_country` and `destination_country` fields (configured via `XRPL_ACCOUNT_COUNTRY_MAP_JSON` or custom mappings) are sanitized and persisted in `Transaction.metadata_json`, **but are stored for audit/display only and are not yet used in risk scoring**.
- **Domain-Aware Scoring & Thresholds:** Existing ML engines remain untouched. For XRPL accounts, **Temporal and Graph signals act as the primary scoring anchor**, while the non-XRPL supervised `ChampionDetector` score is flagged separately as an advisory signal (`xrpl_domain_scoring.supervised_advisory_score`). In `poll` mode, `Alert` and `Case` records are created only when scores meet `XRPL_ALERT_RISK_THRESHOLD` (default `60.0`) and `XRPL_CASE_RISK_THRESHOLD` (default `80.0`); `subscribe` mode currently persists validated payments without running scoring or threshold alerting.
- **Control Endpoints:** `POST /api/v1/xrpl/start`, `POST /api/v1/xrpl/stop`, and `GET /api/v1/xrpl/status` (mounted under `/api/v1/xrpl`).

---

## 🧪 Testing & Verification

Run the full automated test suite:

```bash
python -m pytest -v --tb=short
```

The comprehensive test suite covers:
- PostgreSQL 16 schema parity, async migrations, and concurrent audit writers (`tests/test_postgresql_integration.py`).
- Distributed worker leases, transactional outbox recovery, cancellation, and bounded loading (`tests/test_distributed_jobs.py`).
- Ed25519 audit signatures, key rotation, tampering detection, and offline manifest verification (`tests/test_signed_audit_trail.py`).
- Scientific ML rigor, multi-seed baselines, calibration, XAI fidelity, and drift monitoring (`tests/test_ml_rigor.py`).
- Security hardening, rate limiting, RBAC user provisioning, path traversal defenses, and Prometheus metrics (`tests/test_security_and_observability.py`).
- Automated backup/restore snapshot verification and concurrency load testing (`tests/test_backup_and_load.py`).

Execute the offline cryptographic audit manifest verifier:

```bash
python scripts/verify_audit_manifest.py --manifest /path/to/audit_manifest.json
```

Execute the scientific validation benchmark across 3 seeds:

```bash
python scripts/run_scientific_validation.py --seeds 42 123 999
```

Compare `V2.0` (52 features) vs `V2.1` (76 P0 features) with validation-calibrated thresholds:

```bash
python scripts/evaluate_v21_comparison.py --seed 42 --target-fpr 0.01
```

---

## 🛡️ Fraud Coverage & Roadmap

See [`docs/FRAUD_COVERAGE.md`](docs/FRAUD_COVERAGE.md) for full standalone specification, [`docs/ROADMAP.md`](docs/ROADMAP.md) for milestone ordering (`v2.1`–`v2.3`), [`docs/issues/`](docs/issues/) for backlog issues, and [`docs/PRIVACY_NOTES.md`](docs/PRIVACY_NOTES.md) for telemetry PII masking rules.

AEGIS combines deterministic temporal/graph rules, calibrated tabular ML (`ml/supervised/champion.py`), topology intelligence (`ml/graph/intelligence_v2.py`), and missing-evidence-aware abstention (`ml/fusion/engine_v2.py`).

### Coverage Progression (`v2.0.0` Baseline vs `v2.1.0` P0 vs Planned)

| Fraud Typology | `v2.0.0` Coverage | `v2.1.0` (P0) Status | Engine / Signal Source |
| :--- | :--- | :--- | :--- |
| Classic rapid passthrough mule | Covered (lifetime ratio `[0.85, 1.15]`) | Hardened (exact float `[0.850, 1.150]`) | `TemporalAnalysisEngine.analyze_rules` |
| Aged dormant-turned-mule (diluted lifetime history) | Gap | **Implemented (`F5`)** (`WINDOWED_PASSTHROUGH`, `24h`/`7d` + baseline Z-score) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Account Takeover (ATO) balance sweep | Gap | **Implemented (`F1`)** (`balance_drain_ratio_max`, explicit `PRE_TX`/`POST_TX` semantics, new device / channel switch) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Geo-impossible travel / ATO sweep | Gap | **Implemented (`F2`)** (`GEO_IMPOSSIBLE_TRAVEL`, `ATO_GEO_SWEEP`, Haversine km/h >= 900 + normalized city lookup) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Micro-probe -> large cashout spike | Gap | **Implemented (`F3`)** (`MICRO_PROBE_SPIKE`, `np.searchsorted` + monotonic deque $O(N \log N)$) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Shared IP botnet / emulator farm | Gap (device-only) | **Implemented (`F16`)** (`SHARED_IP_FARM`, 1h sliding window, RFC1918/CGNAT/allowlist exclusion) | `ml/graph/engine.py`, `ml/graph/intelligence_v2.py` |
| Multi-hop laundering loops (>= 3 hops) | Covered | Covered (`cycles_3plus`, excludes 2-node `A <-> B` pairs) | `ml/graph/intelligence_v2.py` |
| Missing telemetry & cold-start accounts | Partial (`graph` only, `temporal >= 2`) | **Implemented (`P0`)** (`tx_count < 3` marks `temporal` & `graph` `informative=False`, `has_*_telemetry` flags) | `ml/features/p0_signals.py`, `pipeline_orchestrator.py` |
| Multi-session threshold smurfing / co-beneficiary / peel chains | Gap | **Implemented (`F4`, `F6`–`F15`)** (V2.2 `P1`/`P2` causal signals + rules) | `ml/features/p1_p2_signals.py`, `ml/temporal/engine.py`, `ml/graph/engine.py` |

### Feature & Typology Catalogue (`F1`–`F16`)

| ID | Signal / Typology | Priority | Implementation / Scope |
| :--- | :--- | :--- | :--- |
| `F1` | **Account Takeover (ATO) -> Full Balance Sweep** (`balance_drain_ratio_max`) | **P0 (Done)** | `PRE_TX` default semantics (`amount / account_balance`); configurable `POST_TX`; pairs with new device or 1h channel switch (`ATO_BALANCE_DRAIN`). |
| `F2` | **Geo-Impossible Travel** (`geo_max_implied_kmh`) | **P0 (Done)** | Canonical city lookup + `lat,lon` parser; spherical Haversine velocity (`>= 900 km/h`); sets `geo_unresolved_location_flag=1.0` instead of false alarms on unknown towns. |
| `F3` | **Micro-Probing / Card Testing -> Big Hit** (`probe_then_spike_ratio`) | **P0 (Done)** | Outbound `<= 25` followed within 1h by `>= 20x` spike (`>= 500`); vectorized `np.searchsorted` + deque ($O(N \log N)$). |
| `F4` | **SIM-Swap / Credential Reset -> Night Cash-Out** | **P0 (Done)** | Device change + first-time `beneficiary_id` + `00:00–05:00` transfer surge (`SIM_SWAP_NIGHT_CASHOUT`, `new_device_new_beneficiary_flag`). |
| `F5` | **Aged Mule / "Masked History" Laundering** (`24h`/`7d` + baseline Z-score) | **P0 (Done)** | Core-field-only detection of sudden passthrough bursts (`WINDOWED_PASSTHROUGH`) diluted in lifetime ratios. |
| `F6` | **Co-Beneficiary Mule Syndicate** | **P1 (Done)** | Multiple unrelated senders (`> 5`) with `shared_device_accounts = 0` funnelling to 1 `beneficiary_id`. |
| `F7` | **Sub-Rule Micro-Smurfing (`< 2,000`)** | **P1 (Done)** | Low-CV repeated transfers (`CV < 0.08`, exact amounts below the legacy `2000..9999` structuring window). |
| `F8` | **Cross-Currency FX Arbitrage / Layering Hop** | **P1 (Done)** | Rapid inbound `USD` -> outbound `EUR`/`GBP`/`INR` within `<= 2h` using FX-normalized passthrough ratios. |
| `F9` | **Shell Merchant Collusion / Cash-Out Proxy** | **P1 (Done)** | High volume concentration (`merchant_hhi > 0.70`) + high-ticket off-peak settlements. |
| `F10` | **Vishing / Social-Engineering Guided Transfer** | **P1 (Done)** | Known `device_id`/`location` combined with ascending step-up amounts to a novel `beneficiary_id`. |
| `F11` | **Card BIN Brute-Force Enumeration** | **P1 (Done)** | Sub-10s multi-account sequential attempts originating from a single `ip_address` or `device_id`. |
| `F12` | **Synchronized "Batch Drop" Syndicate** | **P2 (Done)** | Tight cross-account timestamp synchronization (`std(ts) < 120s`) across `/24` IP subnet cohorts. |
| `F13` | **Split-Hop Peel Chain (`A -> B -> C -> D`)** | **P1 (Done)** | Monotonic 5–15% decay (`0.85 <= hop_out/hop_in <= 0.98`) across `>= 3` directed hops within `6h` when closed cycles are absent. |
| `F14` | **Circular Loan-Repayment / Wash Trading Loop** | **P2 (Done)** | High `reciprocity_ratio > 0.80` + high turnover with near-zero `net_flow`. |
| `F15` | **Credit Card Refund / Chargeback Bust-Out** | **P2 (Done)** | Credit-limit burst followed by `REFUND`/`REVERSAL` flows across alternative channels. |
| `F16` | **Shared IP Subnets Without Device Reuse (Emulator Farm)** (`shared_ip_accounts_1h`) | **P0 (Done)** | Correlates `>= 3` distinct accounts per eligible public IP within 1h; skips RFC1918, `100.64.0.0/10` CGNAT, and `SHARED_IP_ALLOWLIST`. |

### Edge Cases, False-Positive Controls & Adversarial Threat Model

- **Edge Cases & False-Positive Controls:**
  - **Carrier CGNAT & Office NAT (`F16`):** Private IPs (`10.x`, `172.16.x`, `192.168.x`), carrier CGNAT (`100.64.0.0/10`), and explicitly configured enterprise NATs (`SHARED_IP_ALLOWLIST`) never generate `SHARED_IP_FARM` alerts.
  - **Location String Variance (`F2`):** `"Mumbai"` and `"Mumbai, IN"` normalize to identical coordinates (`0.0 km/h`); unmapped rural towns raise `geo_unresolved_location_flag=1.0` without triggering impossible travel.
  - **Legitimate Payroll & Bill-Splitting (`GraphIntelligenceV2`):** High counterparty repeat ratios discount asymmetric hub penalties; 2-node reciprocal pairs (`A <-> B`) are excluded from 3+-hop circular ring alerts.
  - **Cold-Start & Missing Columns:** Accounts with `< COLD_START_MIN_TX` (`3`) transactions mark `is_cold_start=1.0` and set `temporal_rules` & `graph_intelligence_v2` `informative=False` for `EvidenceFusionV2` abstention. Optional telemetry columns preserve explicit `has_*_telemetry` presence flags instead of fabricating zero-value anomalies.
- **Adversarial Threat Model & Integrity Controls:**
  - *Strict `as_of` Causality:* Feature extractors (`FeatureExtractorV2`, `FeatureExtractorV21`) and temporal rules (`TemporalAnalysisEngine.analyze_rules`) accept explicit `as_of` timestamps so future events never leak into historical baselines.
  - *DB Telemetry Persistence:* Upload ingestion (`apps/api/app/services/ingestion.py`) stores optional enrichment fields (`device_id`, `ip_address`, `location`, `country`, `channel`, `merchant_id`, `beneficiary_id`, `account_balance`) in `Transaction.metadata_json` and `transaction_loader.py` reconstructs them for asynchronous re-investigations.
  - *CSV Formula Injection Defense:* `apps/web/src/lib/sanitize.ts` (`sanitizeCsvCell`) neutralizes spreadsheet prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`) on CSV export; `ml/preprocessing/csv_parser.py` (`sanitize_csv_cell`) applies the same rule to text/identifier columns inside `DataQualityPipeline` before analysis and DB persistence. Numeric columns (`amount`, `account_balance`) are deliberately left untouched.

### Evaluation Strategy & Layer Responsibility Matrix

- **Evaluation Protocol (`scripts/evaluate_v21_comparison.py`, `scripts/evaluate_real_world_v2.py`):**
  - Strictly chronological, entity-disjoint train/validation/test splits (`verify_temporal_entity_split`).
  - Operating thresholds calibrated on validation sets via target FPR (`select_threshold_for_fpr`) — never hardcoded to `0.5`.
  - Reported metrics: **PR-AUC** (primary for class imbalance), **ROC-AUC**, **Recall @ FPR <= 1%**, **False Positives per 1,000 legit accounts**, **Recall @ Precision >= 80%**, **Precision@10**, **Brier score**, and **ECE**.
  - On the external OpenML ULB credit-card transaction benchmark (`docs/evaluation/release_metrics_summary.json`), `sup_xgboost_reg` achieved `ROC-AUC = 0.9788` / `PR-AUC = 0.7699` and `sup_random_forest_d8` achieved `PR-AUC = 0.7820` (`graph_and_sequence_applicable = false`, single-transaction prediction unit).
  - **Benchmark honesty (synthetic `seed=42`):** V2.1 (76) `PR-AUC = 0.9871`, identical to V2.0 (52) `0.9871`; V2.2 (103) is `0.9861`. No real-bank dataset has been evaluated. The deployed champion artifact remains V2.0 (52 features, schema `2.0.0`). `fusion_abstention_v2` reports its in-distribution scope (`0/217` abstained) plus a separate forced-OOD stress row (`217/217` abstained); the latter is a gate check, not a live cross-generator shift measurement.

| Layer | Module | Primary Role | Missing / Sparse Data Behavior |
| :--- | :--- | :--- | :--- |
| **Temporal Rules** | `ml/temporal/engine.py` | Fast, deterministic pattern reason codes (`RAPID_PASSTHROUGH`, `WINDOWED_PASSTHROUGH`, `ATO_BALANCE_DRAIN`, `GEO_IMPOSSIBLE_TRAVEL`, `MICRO_PROBE_SPIKE`) | Marks `informative=False` when `tx_count < 3`; disables optional rules when `has_*_telemetry == 0`. |
| **Graph Intelligence** | `ml/graph/engine.py`, `ml/graph/intelligence_v2.py` | Multi-hop rings (`>= 3`), fan-in/out hubs with repeat-ratio discounts, device clusters, `SHARED_IP_FARM` | Excludes CGNAT/private/allowlisted IPs; `topology_informative=False` when `tx_count < 3` or degree `< 3`. |
| **Supervised ML** | `ml/supervised/champion.py` (`FeatureExtractorV2` / `V21`) | Calibrated non-linear interaction scoring across `52` (V2.0) or `76` (V2.1) causal features with TreeSHAP attribution | Flags `ood_detected` on domain shift; schema-versioned artifacts preserve `v2.0.0` compatibility. |
| **Evidence Fusion** | `ml/fusion/engine_v2.py` | Aggregates calibrated/supporting signals weighted by `informative` state, confidence, and conflict | Triggers `ABSTAIN_HUMAN_REVIEW` when primary OOD/degraded or supporting coverage is insufficient. |

---

## 📑 Enterprise Documentation Suite

- [Production Release Gate (`v2.0.0`)](docs/RELEASE_GATE.md) — Gate A–D verdicts, verification matrix, and regression evidence (`242/242` passed).
- [Final Release Evidence Index](docs/FINAL_RELEASE_EVIDENCE.md) — Complete artifact & report ledger for `v2.0.0`.
- [Final Security Audit](docs/FINAL_SECURITY_AUDIT.md) — `PyJWT`, `Next.js 16.5`, SSRF/CSP hardening, `bandit`/`semgrep`/`gitleaks`/`trivy`/`pip-audit`/`npm audit --omit=dev` & HTTP DAST probe.
- [External Generalization & Calibration Report](docs/EXTERNAL_GENERALIZATION_REPORT.md) — ULB Credit Card validation, GNN post-hoc calibration, `V4->V3.1` shift & OOD abstention.
- [Browser E2E Verification Report](docs/BROWSER_E2E_REPORT.md) — Playwright Chromium verification across auth, RBAC, CSV upload, investigations, graph, models & audit.
- [Reliability & Endurance Report](docs/RELIABILITY_TEST_REPORT.md) — 7-service Compose health, `0.0` cross-env parity, bounded load test & SIGKILL recovery.
- [Release Notes V2](docs/RELEASE_NOTES_V2.md) — V2 summary, model alignment, Compose hardening, and upgrade guidance.
- [Owner Actions Required](docs/OWNER_ACTIONS.md) — External Kaggle datasets (`IBM AML`/`PaySim`/`Elliptic`/`IEEE-CIS`), S3 Object Lock WORM setup & CI `trivy image`.
- [Production Readiness Audit](docs/PRODUCTION_READINESS_AUDIT.md) — Baseline defect identification & audit register.
- [Production Readiness Report](docs/PRODUCTION_READINESS_REPORT.md) — Comprehensive executive summary & verification matrix.
- [System Architecture](docs/ARCHITECTURE.md) — Detailed runtime topology, sequence diagrams, and detection layers.
- [Database Guide](docs/DATABASE_GUIDE.md) — Schema models, indexes, connection pooling, and Alembic migrations.
- [Distributed Worker Architecture](docs/DISTRIBUTED_WORKER_ARCHITECTURE.md) — Celery, Redis, outbox, and lease mechanics.
- [Audit Integrity Design](docs/AUDIT_INTEGRITY_DESIGN.md) — Ed25519 signing, canonical schema v2, and anchoring.
- [API Reference](docs/API_REFERENCE.md) — Complete v1 REST API specifications.
- [Threat Model & Security](docs/THREAT_MODEL.md) — STRIDE security analysis and defense matrix.
- [Security Assessment](docs/SECURITY_ASSESSMENT.md) — Internal vulnerability audit and findings.
- [Model Cards](docs/MODEL_CARDS.md) — Specifications for all active and baseline ML models.
- [Dataset Provenance](docs/DATASET_PROVENANCE.md) — Anti-leakage splitting and dataset cards.
- [Experimental Results](docs/EXPERIMENTAL_RESULTS.md) — Baseline benchmarks, calibration, and layer ablations.
- [Research Methodology](docs/RESEARCH_METHODOLOGY.md) — Scientific protocol and anti-fabrication mandate.
- [Operations Runbook](docs/OPERATIONS_RUNBOOK.md) — Alert triaging, worker scaling, and operational procedures.
- [Backup & Disaster Recovery](docs/BACKUP_RECOVERY.md) — Backup procedures, PITR, and recovery drills.
- [Performance Report](docs/PERFORMANCE_REPORT.md) — Latency percentiles, throughput, and load testing.
- [Known Limitations](docs/KNOWN_LIMITATIONS.md) — Honest status register of remaining boundaries.
- [Engineering Changelog](docs/CHANGELOG.md) — Chronological history of all architectural upgrades.
- [Claims Register](docs/CLAIMS_REGISTER.md) — Verification status of all public capability claims.
