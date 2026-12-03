# AEGIS `v2.0.0-rc.1` Reproducibility Guide

This guide provides the exact commands, environment pins, and verification checksums required to reproduce all model builds, scientific benchmarks, Compose runtime checks, security scans, and SBOMs for `v2.0.0-rc.1`.

---

## 1. Environment & Dependency Pins

- **Python Host / Container:** Python `3.13` (`3.13.14` host, `3.13.18` `python:3.13-slim` container).
- **Locked ML & API Packages (`apps/api/requirements.txt`):** `fastapi==0.139.2`, `starlette==1.3.1`, `uvicorn[standard]==0.51.0`, `sqlalchemy[asyncio]==2.0.51`, `asyncpg==0.31.0`, `alembic==1.18.5`, `celery[redis]==5.6.3`, `redis==8.1.0`, `cryptography==50.0.1`, `bcrypt==5.0.0`, `python-multipart==0.0.32`, `pydantic-settings==2.14.2`, `python-dotenv==1.2.2`, `pandas==3.0.3`, `numpy==2.5.1`, `scikit-learn==1.9.0`, `xgboost==3.4.1`, `shap==0.52.0`, `joblib==1.5.3`, `torch==2.11.0+cpu` (`+cu128` on CUDA host).
- **Frontend:** Node `20+`, Next.js `14.2.35`, React `18.3.1` (`apps/web/package.json` & `package-lock.json`).

---

## 2. Reproduce Canonical Model Artifacts

```powershell
cd "C:\Users\ADMIN\Documents\EDI PROJECT\aegis"

# 1. Supporting Isolation Forest behavioral detector (seed=7)
python scripts/train_models.py --synthetic-seed 7 --dataset-name synthetic_seed_v1

# 2. Experimental Temporal Sequence Transformer V1 (seed=2026; remains NOT_PROMOTED)
python scripts/reproduce_transformer_training.py

# 3. Run full V3.1 + V4 benchmark & persist Primary Supervised Champion (random_forest_d12)
python scripts/run_intelligence_v2_benchmark.py --seeds 20260101 20260102 20260103
```

---

## 3. Reproduce Cross-Generator, Leakage, Fusion & External Validation Reports

```powershell
# Cross-generator (V3.1 <-> V4), future-cutoff leakage audit, LOAO, imbalance stress & 8-scenario Fusion V2
python scripts/run_cross_generator_validation.py

# Genuine external ULB Credit Card Fraud evaluation (requires data/creditcard.csv, OpenML 1597)
python scripts/evaluate_real_world_v2.py

# Public dataset status audit (reports IBM AML / PaySim / Elliptic / IEEE-CIS as 'not run' when absent)
python scripts/evaluate_public.py

# Deterministically regenerate unified release tables & checksums directly from JSON outputs
python scripts/generate_release_metrics.py
```

### Canonical Artifact & Dataset Checksums (`v2.0.0-rc.1`)

| File Path | SHA-256 |
|---|---|
| `ml/models/champion_model.joblib` | `da4b56148e4b7ff62ad8a9f5e045cfcf9a35d8133f0423afecbe9ce53223e9bc` |
| `ml/models/champion_model_meta.json` | `d6aadfd935bcf91fc5842d70ecc610b21b2790e97bb2469f0522c032fab5934b` |
| `ml/models/isolation_forest.joblib` | `4f090ee9721c648cf246dc6a9f1c68f343049a13c9df3fb1f08128caa00064cc` |
| `ml/models/isolation_forest_meta.json` | `6a360662b08179d70024adf6efc8eef5755e0b7f3d043ca25731da716431d04c` |
| `ml/models/temporal_transformer.pt` | `0d90243b67eafce51fc1dc9375a92699409c6b9674d644afc2e40f78207bd6e0` |
| `ml/models/temporal_transformer_meta.json` | `525a205017986ae669273feca6e1d382a3a823528ef6d8a4d680aef104910255` |
| `ml/models/intelligence_v2_benchmark.json` | `adc366cb1e02631c8b0b01fda5d602c17546f125a6958fb8373c2aa09d44c551` |
| `ml/models/cross_generator_and_fusion_report.json` | `e7d7be91a19a68e2ce6d3593011485eb613958bb733f4ee5150eb9c586ffa77f` |
| `ml/models/external_real_world_validation.json` | `3de88d30bfcc55d75fd1910ffa87bc642c3eed439772bf835d6736088894d911` |
| `data/creditcard.csv` *(gitignored, local)* | `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a` |

---

## 4. Reproduce Security Scans & SBOMs

```powershell
pip-audit -r apps/api/requirements.txt
bandit -r apps/api/app ml -ll
cyclonedx-py requirements apps/api/requirements.txt -o docs/evaluation/sbom_python.cdx.json

cd apps/web
npm audit
npm audit --omit=dev
npm sbom --sbom-format cyclonedx > ../../docs/evaluation/sbom_web.cdx.json
```

---

## 5. Reproduce Full Regression & Live Container Verification

```powershell
# 1. Static lint + full backend/PG16 test suite (WSL PostgreSQL 16 active on 127.0.0.1:5432)
ruff check .
$env:AEGIS_TEST_POSTGRES_URL="postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/aegis_test"
pytest -v -rs

# 2. Frontend type-check & production build
cd apps/web
npx tsc --noEmit
npm run build

# 3. Live 7-service Docker Compose runtime + model parity + crash/restart recovery suite
# (Stop local PG on 5432 first if active on Windows/WSL host)
cd ..\..
$env:ENVIRONMENT="production"; $env:DEBUG="false"
$env:DB_USER="aegis"; $env:DB_PASSWORD="<strong-pg-password>"; $env:DB_NAME="aegis"
$env:SECRET_KEY="<unique-48-char-secret>"
docker compose up -d --build
python scripts/verify_compose_stack.py
```
