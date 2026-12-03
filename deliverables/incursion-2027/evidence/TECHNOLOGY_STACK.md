# AEGIS (`v2.0.0`) — Technology Stack & Pinned Dependencies

Verified runtime versions observed directly across host, lockfiles, and Docker build definitions:

---

## 1. Backend & API Gateway (`apps/api/requirements.txt`, `apps/api/pyproject.toml`)

- **Language & Runtime:** Python `3.13` (Host `3.13.14` / API Container `3.13.18` on `python:3.13-slim`)
- **Web Framework:** `FastAPI==0.139.2`, `Starlette==1.3.1`, `Uvicorn==0.51.0`, `Pydantic==2.12.5`, `pydantic-settings==2.14.2`, `python-multipart==0.0.32`
- **Database & Migrations:** PostgreSQL `16` (`pgvector/pgvector:pg16`, verified server `16.16`), `SQLAlchemy==2.0.51`, `asyncpg==0.31.0`, `aiosqlite`, `Alembic==1.18.5` (head `0003_threat_memory_table`)
- **Distributed Workers & Cache:** `Celery==5.6.3`, `Redis==8.1.0` (`redis:7-alpine`)
- **Security & Cryptography:** `PyJWT==2.15.1`, `cryptography==50.0.1` (Ed25519 signing + verification), `bcrypt==5.0.0`, `httpx==0.28.1`
- **Observability:** `prometheus-client==0.26.0`, structured JSON logging with `X-Request-ID` correlation context

---

## 2. Machine Learning, Graph & Explainability (`ml/`)

- **Core Numerics & Tabular ML:** `numpy==2.5.1`, `pandas==3.0.3`, `scikit-learn==1.9.0`, `xgboost==3.4.1`, `joblib==1.5.3`
- **Deep Learning (Graph GNNs & Temporal Sequences):** `PyTorch==2.11.0` (Host `2.11.0+cu128` CUDA RTX 4050; Container `2.11.0+cpu`)
- **Graph Analytics:** `NetworkX` (`GraphEngine`, `GraphIntelligenceV2`, plus custom `GCN`/`GraphSAGE`/`GAT` modules in `ml/graph/gnn_model.py`)
- **Explainability & Calibration:** `shap==0.52.0` (`TreeExplainer`), isotonic regression, Platt logistic scaling, temperature scaling, PSI & 2-sample KS drift detectors (`ml/drift.py`)

---

## 3. Frontend Web Console (`apps/web/package.json`)

- **Framework & UI:** `Next.js@^16.5.0` (Turbopack), `React@19.3.1`, `React DOM@19.3.1`, `TypeScript@^5.6.3`, `Tailwind CSS@^3.4.13` (`Node v24.17.0` host / `node:22-alpine` container)
- **State, Data & Visualization:** `@tanstack/react-query@^5.59.0`, `zustand@^5.0.0`, `axios@^1.7.7`, `d3@^7.9.0`, `recharts@^2.15.4`, `lucide-react@^0.454.0`, `date-fns@^4.1.0`
- **Desktop Packaging (`devDependencies` only):** `electron@^33.4.11`, `electron-builder@^26.18.0` (excluded from web runtime & Docker web runner container via `npm ci --omit=dev`)

---

## 4. DevSecOps, Testing & Verification Toolchain

- **Regression & Browser E2E:** `pytest` (`242` tests, PostgreSQL 16 test fixture + SQLite), `Playwright 1.63.0` (Headless Chromium `1255`)
- **Static & Supply-Chain Security:** `pip-audit`, `npm audit`, `bandit`, `semgrep` (`1.188.0`), `gitleaks` (`v8.30.1`), `trivy` (`v0.77.0`), `ruff`, `cyclonedx-py`, `npm sbom`
