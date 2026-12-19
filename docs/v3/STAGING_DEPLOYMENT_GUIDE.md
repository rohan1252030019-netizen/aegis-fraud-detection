# AEGIS v3 - Staging Deployment Guide

**Date:** 2026-12-18  
**Audience:** platform/DevOps engineer deploying the verified staging candidate.  
**Status:** procedure verified on isolated disposable infrastructure on a 16 GB laptop; no managed staging cluster or production deployment has been executed.

## 1. Preconditions

- Docker Engine / Compose v2 on a host with at least 8 GB RAM free (16 GB recommended);
  16 GB laptop full-stack build verified previously; optional profiles are resource-limited.
- Repository working tree from `fix/audit-findings-v1` baseline `296ef8d` plus the
  uncommitted hardening changes (do not commit/push until approved).
- Provide secrets **only** via environment/secret manager (never commit `.env`):
  - `DB_PASSWORD` (required), `SECRET_KEY` (32+ unique chars, required),
    `AEGIS_PII_MASK_SALT` (required in production), `AEGIS_NEW_USER_PASSWORD` (user bootstrap only).
  - Optional profiles: `NEO4J_PASSWORD`, `CLICKHOUSE_PASSWORD` (the Compose file has
    loopback-only local placeholders; staging MUST override them).
  - Service clients: create via API `POST /api/v1/service-clients`; secrets are shown once and only hashes stored.
- Ports on loopback: PostgreSQL 5432, Redis 6379, ML 8080, API 8000, Web 3000 (Prometheus 9090 optional).

## 2. Compose profiles (H-08 hardened)

Base (`lite`) profile starts only: `postgres`, `redis`, `migrate`, `ml-service`, `api`, `worker`, `beat`, `web`.
Optional services are never started by default:

| Profile | Services | Notes |
| :--- | :--- | :--- |
| `observability` | prometheus | Scrapes API `/metrics`; 256m limit |
| `graph` | neo4j | Graph projection/reads; 1536m limit; healthcheck via `cypher-shell` (do not add `NEO4J_PASSWORD` env ? Neo4j parses `NEO4J_*` as config; password is substituted into `NEO4J_AUTH`/healthcheck) |
| `analytics` | neo4j + clickhouse | ClickHouse 1.5g limit; healthcheck via `/ping` |
| `streaming` / `full-streaming` | redpanda + kafka-consumer | Consumer group CLI image `Dockerfile.kafka` (installs optional `aiokafka`); 1g/512m limits |
| `ai` | ollama (0.5.13) | Optional local LLM (`LLM_PROVIDER=ollama`); config validated only, image not pulled/run in this phase |

All core and optional services define healthchecks (web/api/worker/beat/postgres/redis
existing; added ml-service, prometheus, neo4j, clickhouse, redpanda, kafka-consumer) and
resource limits/grace periods. Validate configuration before starting:

```bash
export DB_PASSWORD=... SECRET_KEY=... AEGIS_PII_MASK_SALT=...
export ALLOWED_ORIGINS='["https://staging.example.internal"]'
docker compose config --quiet
docker compose --profile graph --profile analytics --profile full-streaming --profile observability --profile ai config --quiet
```

## 3. Start staging candidate

```bash
# 1) Build and start the core (lite) profile with explicit staging flags.
#    Keep optional Kafka/ClickHouse/Neo4j/Timescale disabled unless approved.
export ENVIRONMENT=production DEBUG=false EXECUTION_BACKEND=celery
export UNIFIED_INGESTION_ENABLED=true EVENT_OUTBOX_ENABLED=true
export EVENT_OUTBOX_CONSUMER_ENABLED=true EVENT_OUTBOX_WORKER_ENABLED=true
export EVENT_OUTBOX_TRANSACTION_ENABLED=true
export REDIS_FEATURES_ENABLED=true REDIS_FEATURES_READS_ENABLED=false
export MULE_MONITORING_ENABLED=true LIVE_MONITORING_ENABLED=true SIMULATOR_ENABLED=false
export CONTINUOUS_ML_ENABLED=false  # enable only with validated model policy
export ALLOWED_ORIGINS='["https://staging.example.internal"]'
docker compose up -d --build
docker compose ps
```

Wait for `migrate` exit 0 and `postgres`, `redis`, `api`, `worker`, `beat`, `web`
healthy. Check:

```bash
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/health/ready   # DB CONNECTED; optional stores explicit DEGRADED/DISABLED
curl -fsS http://127.0.0.1:8000/metrics | grep aegis_
curl -fsS http://127.0.0.1:8080/health
```

Provision the first admin (no open registration):

```bash
AEGIS_NEW_USER_PASSWORD='<strong-temp-password>' docker compose exec -T api \
  python scripts/create_user.py --email admin@staging.example.internal \
  --full-name "Staging Admin" --org "Staging Bank" --role ADMIN
```

## 4. Optional profile startup order (16 GB host: one heavy backend at a time)

```bash
docker compose --profile graph up -d neo4j
# wait until healthy, then if analytics approved:
docker compose --profile analytics up -d clickhouse
# streaming (Redpanda + consumer group):
docker compose --profile full-streaming up -d redpanda kafka-consumer
# observability:
docker compose --profile observability up -d prometheus
```

Healthchecks and resource limits are defined in `docker-compose.yml`. On this laptop
only configuration validation and individually verified disposable containers were
executed in the final hardening phase; prior Phase 1b Compose closure verified the full
core lifecycle (start → healthy → functional → restart → recovery → down). Full optional
profile lifecycle and Ollama image runtime must be validated on the staging host.

## 5. Post-start verification

Run these against the staging candidate and attach evidence to the release record:

```bash
# Repository gates (no secrets in output)
python scripts/secret_scan_v3.py staging-secret-scan.json
uvx pip-audit -r apps/api/requirements.txt
(cd apps/web && npm ci && npm run lint && npm test && npx tsc --noEmit && npm run build && npm audit --omit=dev --audit-level=high)

# Live backend checks (point env vars at staging, never production)
pytest tests/test_postgresql_integration.py tests/test_redis_feature_store.py tests/test_clickhouse_live_integration.py -q
python scripts/reconcile_v3.py --help   # schedule tenant reconciliation

# Browser functional audit (optional services disabled must show explicit states)
python scripts/verify_live_dashboard_v3.py
```

Use only synthetic data for smoke ingestion via a service client (`POST /api/v1/ingestion/events`)
and never reuse test credentials or demo mode (`NEXT_PUBLIC_DEMO_MODE=false`).

## 6. Backup, recovery and rollback

- Before any migration or go-live, follow `BACKUP_RESTORE_VERIFICATION.md` with a staging
  backup on managed storage; verify restore into a clean database and audit-chain validity.
- Rollback application flags without schema changes first; Alembic downgrade per
  `RELEASE_AND_ROLLBACK.md` only after a verified backup. No TimescaleDB cutover is
  authorized by this guide.
- Stop stack: `docker compose down` (never `-v` on real data). Remove isolated test
  volumes only for disposable verification projects.

## 7. Staging-specific must-do items not covered by this laptop

1. Managed secret store and rotation; remove loopback placeholder passwords.
2. TLS termination/reverse proxy, real DNS, restrictive CORS/origin allowlist.
3. Managed PostgreSQL with tested PITR/WAL archiving and off-site encrypted WORM backups.
4. Container image scanner (Trivy/Grype) + signed SBOM/provenance in CI.
5. Independent penetration test, load test at target concurrency, and staging GPU model
   benchmark; licensed/authorized bank-data model validation and regulatory review.
