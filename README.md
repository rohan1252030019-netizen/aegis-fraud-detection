# AEGIS (`v2.0.0`): Enterprise Multi-Layer Financial Fraud & Anti-Mule Intelligence Platform

> **AEGIS (`v2.0.0`)**: *An Enterprise Multi-Layer Framework for Explainable Mule-Account and Coordinated Financial Fraud Detection Using Distributed Asynchronous Execution, Graph Correlation, Cryptographically Verifiable Audit Chains, and Scientifically Grounded Multi-Model Baselines.*

---

## 🌟 Overview & Enterprise Production Architecture

AEGIS is an enterprise financial fraud detection and anti-money laundering (AML) intelligence platform built to surface complex coordinated money-mule networks, multi-hop structuring rings, and rapid pass-through conduits that evade traditional static rules.

The platform provides dual-mode flexibility:
1. **Lightweight Local Mode:** Zero-config SQLite database, in-process leased worker threadpool, and local audit verification for analyst laptops.
2. **Distributed Enterprise Mode:** Celery worker fleet, Redis broker & distributed rate limiting, PostgreSQL 16 primary state store with Alembic migrations, and Ed25519-signed audit chains with external WORM / S3 anchoring.

Every public claim, detector capability, and operational limitation is tracked with mathematical evidence in [`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md) and [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md).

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
[1] DATA_INGESTION ──────► Bounded 1-hop / 2-hop Subgraph Loader (capping memory)
      │
      ▼
[2] PREPROCESSING ────────► Schema normalization, deduplication, quality profiling
      │
      ▼
[3] TEMPORAL_ANALYSIS ────► Velocity bursts, pass-through conduits, structuring
      │
      ▼
[4] TRANSFORMER_INFERENCE ► Gated / Refused on missing provenance metadata
      │
      ▼
[5] BEHAVIORAL_ANALYSIS ──► Isolation Forest anomaly detector on behavioral features
      │
      ▼
[6] GRAPH_CORRELATION ────► Fan-in/out hubs, circular loops, shared device clusters
      │
      ▼
[7] SHAP_EXPLANATION ─────► TreeExplainer with fidelity tests (deletion/insertion)
      │
      ▼
[8] FORMAL_VERIFICATION ──► Ledger grounding assertions on all claims
      │
      ▼
[9] THREAT_MEMORY ────────► Pattern similarity against known synthetic typologies
      │
      ▼
[10] EVIDENCE_FUSION ─────► Weighted risk index + coverage + disagreement metrics
      │
      ▼
[11] OLLAMA_INVESTIGATION ► Local narrative synthesis (or deterministic fallback)
      │
      ▼
[12] FINAL_DOSSIER ───────► Immutable signed investigation dossier
```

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

```bash
# 1. Create and activate virtual environment
python -m venv .venv
.venv\Scripts\activate  # Windows
# source .venv/bin/activate  # Linux/macOS

# 2. Install dependencies
pip install -e apps/api
pip install -r apps/api/requirements.txt

# 3. Initialize database (Alembic automatic migration)
python scripts/migrate_database.py

# 4. Provision initial administrator
python scripts/create_user.py \
    --email admin@aegis.local \
    --full-name "Lead Investigator" \
    --org "Financial Intelligence Unit" \
    --role ADMIN

# 5. Start API Gateway (runs on port 8000 with leased in-process worker)
cd apps/api
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 6. Start Web Console (runs on port 3000)
cd apps/web
npm install
npm run dev
```

### 2. Distributed Enterprise Production (PostgreSQL + Redis + Celery)

```bash
# 1. Configure production environment
cp .env.example .env
# Set DATABASE_URL=postgresql+asyncpg://aegis:PASSWORD@host:5432/aegis
# Set CELERY_BROKER_URL=redis://host:6379/0
# Set REDIS_URL=redis://host:6379/1
# Set AUDIT_SIGNING_PRIVATE_KEY=<32-byte-hex-key>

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

### 3. Docker Compose Stack (`7` Services + Optional Prometheus Profile)

```powershell
# Configure non-default production secrets (never use .env dev defaults in production)
$env:ENVIRONMENT="production"; $env:DEBUG="false"
$env:DB_USER="aegis"; $env:DB_PASSWORD="<strong-pg-password>"; $env:DB_NAME="aegis"
$env:SECRET_KEY="<unique-48-char-secret>"

# Validate config, build images (python:3.13-slim + node:22-alpine), and start stack
docker compose config --quiet
docker compose up -d --build

# Verify migrate (Exited 0) and postgres, redis, api, worker, beat, web all report (healthy)
docker compose ps -a
```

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
