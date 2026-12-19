# AEGIS v3 - Deployment Guide

## Profiles (16 GB laptop friendly)

Default `docker-compose.yml` profile: `postgres` (pgvector/pg16), `redis`, `ml-service`,
`migrate`, `api`, `worker`, `beat`, `web`; `prometheus` is under `observability`.
Optional profiles are never started by default:

- `analytics`: `neo4j` (5.26 community), `clickhouse` (24.8)
- `streaming`: `redpanda` (Kafka-compatible, v24.2.7)
- `observability`: `prometheus`
- `docker-compose.timescale.yml`: swaps postgres image to `timescale/timescaledb-ha:pg16`
  (shadow store only; no automatic cutover).

Run heavy optional services sequentially on a 16 GB host, e.g.:
`docker compose --profile analytics up -d neo4j` then later `clickhouse`.

## Required environment

Copy `.env.example` to `.env` (never commit `.env`) and set at minimum:
`DB_PASSWORD`, `SECRET_KEY` (32+ unique chars), `AEGIS_PII_MASK_SALT`, `ALLOWED_ORIGINS`.
Optional service profiles also require explicit `NEO4J_PASSWORD` and
`CLICKHOUSE_PASSWORD` when enabled (no committed defaults). All v3 flags default `false`:
`UNIFIED_INGESTION_ENABLED`, `EVENT_OUTBOX_*`, `XRPL_CONTINUOUS_EVENTS_ENABLED`,
`REDIS_FEATURES_*`, `NEO4J_PROJECTION_ENABLED`, `NEO4J_GRAPH_READS_ENABLED`,
`CLICKHOUSE_ENABLED`, `CLICKHOUSE_READS_ENABLED`, `MULE_MONITORING_ENABLED`,
`SIMULATOR_ENABLED`, `CONTINUOUS_ML_*`, `LIVE_MONITORING_ENABLED`, `KAFKA_ENABLED`.

`KAFKA_ENABLED=true` requires the optional `aiokafka` package (lazy import; installed
only for live streaming verification, not part of the lightweight base profile).

## Local (non-Docker) live-stack verification runbook

Validated on 2026-12-18 with disposable services:

1. Start disposable `postgres:16-alpine` (migrated to head), `redis:7-alpine`,
   `neo4j:5-community` on loopback; start real ML service
   `.venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080`.
2. Start API with `DATABASE_URL`, `REDIS_HOST/PORT`, `NEO4J_URI/USER/PASSWORD`,
   `ML_SERVICE_URL`, `EXECUTION_BACKEND=local`, all v3 flags true (or desired profile).
3. Apply migrations: `python scripts/migrate_database.py --database-url ... --target head`.
4. Seed admin: `AEGIS_NEW_USER_PASSWORD=... python scripts/create_user.py --email ... --role ADMIN`.
5. Run `scripts/verify_v3_live_pipeline.py`, `scripts/verify_v3_live_failures.py`,
   `scripts/verify_v3_live_ml_outage.py`, then build web with
   `NEXT_PUBLIC_DEMO_MODE=false NEXT_PUBLIC_API_URL=http://localhost:8000 npm run build`
   and run `npx playwright test -c playwright.live.config.ts` with live env values.
6. Stop/remove only the disposable containers you created; never remove unrelated volumes.

## Release gates

Run secret scan (`python scripts/secret_scan_v3.py`), dependency audits (`uvx pip-audit -r
apps/api/requirements.txt`, `uvx pip-audit --path .venv/Lib/site-packages`, `npm audit
--omit=dev`), test suites and evidence capture before tagging. No credentials or service
secrets are written to evidence files.
