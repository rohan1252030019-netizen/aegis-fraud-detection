# AEGIS Setup Guide

## Prerequisites

- Python 3.11+ (verified on 3.13)
- Node.js 18+
- Optional: Ollama with `llama3` for local narratives

## 1. Python Environment

```bash
cd "C:\Users\ADMIN\Documents\EDI PROJECT\aegis"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

If `requirements.txt` is absent, install the API/ML dependencies declared in
`apps/api/pyproject.toml` and `ml/` (fastapi, uvicorn, sqlalchemy, aiosqlite,
asyncpg, pandas, numpy, scikit-learn, shap, networkx, torch, python-jose, bcrypt).

## 2. Environment

Copy `.env.example` to `.env` and review:

```ini
ENVIRONMENT=development
DEBUG=true
SECRET_KEY=<at least 32 characters>
DATABASE_URL=sqlite+aiosqlite:///./aegis.db
LLM_PROVIDER=none

INGESTION_BATCH_SIZE=1000
MAX_INGEST_ROWS=0
ANALYSIS_BATCH_SIZE=100
MAX_ANALYZED_ACCOUNTS=0

LOGIN_RATE_LIMIT_ATTEMPTS=5
LOGIN_RATE_LIMIT_WINDOW_SECONDS=60
```

`MAX_INGEST_ROWS=0` and `MAX_ANALYZED_ACCOUNTS=0` mean “no explicit limit”.
Every response still reports what was inserted, skipped, truncated or failed.

## 3. Database

```bash
python scripts/migrate_database.py
```

This creates only missing tables. It never drops or rewrites data.

For PostgreSQL, set:

```ini
DATABASE_URL=postgresql+asyncpg://aegis:CHANGE_ME@localhost:5432/aegis
```

## 4. First User

There is no open registration.

```bash
python scripts/create_user.py --email analyst@bank.example \
    --full-name "A. Analyst" --org "Bank Fraud Ops" --role ADMIN
```

Passwords must be 12–72 bytes. The script prompts without echoing.

## 5. Backend

```bash
cd apps/api
set PYTHONPATH=.;../../
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

- OpenAPI: <http://localhost:8000/docs>
- Health: <http://localhost:8000/api/v1/system/pipeline-health>
- Models: <http://localhost:8000/api/v1/models>

## 6. Frontend

```bash
cd apps/web
npm install
npm run dev
```

Open <http://localhost:3000>. Demo mode is **off** unless
`NEXT_PUBLIC_DEMO_MODE=true` is set.

## 7. Tests

```bash
python -m pytest -q
```

Expected: **193 passed**.

## 8. Model Registry

```bash
python scripts/build_model_registry.py
```

This re-verifies artifact hashes and writes `ml/models/model_registry.json`.

## 9. Optional Transformer Training

The transformer refuses heuristic labels.

```bash
python scripts/train_transformer.py \
    --dataset data/labelled/transactions.csv \
    --labels data/labelled/labels.json \
    --dataset-name bank_holdout_2026 \
    --epochs 50
```

The checkpoint is only `PROMOTED` if the held-out test split passes the
documented gate. Even then it is excluded from fusion until
`AEGIS_ENABLE_TRANSFORMER_FUSION=true` is explicitly set.

## 10. Public Dataset Evaluation

Place licensed dataset files under `data/` (see `docs/DATASET_CARDS.md`), then:

```bash
python scripts/evaluate_public.py
```

With no files present, every dataset is reported as `not run`. That is the
expected, honest result in this checkout.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `can't render element of type JSONB` | Old models before portable types | Pull latest `app/db/types.py`; run migrate |
| `password cannot be longer than 72 bytes` | Old passlib path | Use current `app/core/security.py` |
| Login 401 for every user | No user provisioned | Run `scripts/create_user.py` |
| `MISSING_METADATA` transformer | Shipped `.pt` has no manifest | Expected; train with grounded labels |
| Health `DEGRADED` | Transformer unavailable | Expected until a promoted checkpoint exists |
| `not run` public datasets | Files absent | Add licensed files under `data/` |
