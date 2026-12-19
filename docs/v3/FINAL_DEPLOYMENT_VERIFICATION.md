# AEGIS v3 - Final Deployment Verification (H-08 / H-14 / H-15)

**Date:** 2026-12-18  
**Candidate:** uncommitted `fix/audit-findings-v1` working tree on baseline `296ef8d`.  
**Status:** local staging candidate verified; external staging deployment **not performed**.

## 1. Docker / Compose hardening (H-08)

| Item | Verification | Result |
| :--- | :--- | :--- |
| Base (`lite`) Compose config | `docker compose config --quiet` with only required `DB_PASSWORD`, `SECRET_KEY`, `AEGIS_PII_MASK_SALT` set | PASS (exit 0) |
| Optional credential interpolation | Removed required-variable failures when optional profiles are disabled; loopback-only local placeholders for `NEO4J_PASSWORD` / `CLICKHOUSE_PASSWORD` with override requirement documented | PASS |
| Named profiles | `observability` (prometheus), `graph` (neo4j), `analytics` (neo4j+clickhouse), `streaming`/`full-streaming` (redpanda + kafka-consumer), `ai` (ollama 0.5.13) | Config valid for all profiles (exit 0) |
| New Kafka consumer image | `docker/api/Dockerfile.kafka` mirrors API image + installs `requirements-optional.txt` (`aiokafka==0.15.0`); Compose service `kafka-consumer` under streaming/full-streaming | Config validated; image not built/run here (disk/RAM/time) - residual item |
| Healthchecks | Added to `ml-service` (`/health`), `prometheus` (`/-/ready`), `neo4j` (`cypher-shell RETURN 1`), `clickhouse` (`/ping`), `redpanda` (`rpk cluster info`), `kafka-consumer` (process check in image); existing postgres/redis/api/worker/beat/web healthchecks retained | Config validated; prior Phase 1b live closure verified core healthchecks |
| Resource limits / graceful shutdown | Added `mem_limit` and `stop_grace_period` to core and optional services (postgres 1g, redis 256m, ml 1g, api 1g, worker 1g, beat 256m, web 512m, kafka-consumer 512m, prometheus 256m, neo4j 1536m, clickhouse ~1.5g, redpanda 1g, ollama 2g) | Config validated |
| Compose lifecycle | Full core lifecycle (start -> healthy -> functional -> restart -> persistence -> down) verified in prior Phase 1b (`2026-12-16-phase1b-compose-closure.md`). In this phase `graph` profile lifecycle was run end-to-end on the hardened Compose file: `docker compose -p aegis_h08_verify --profile graph up -d neo4j` -> healthy, `cypher-shell RETURN 1` = ok 1, restart -> healthy/query again, `down -v --remove-orphans` -> no remaining containers (evidence `logs-2026-12-18/compose-graph-profile-lifecycle.log`, `2026-12-18-compose-graph-profile-lifecycle.json`). This found and fixed two real Neo4j defects: an `NEO4J_PASSWORD` env var interpreted by Neo4j as a strict config setting (removed; password only in `NEO4J_AUTH`/healthcheck substitution) and a 1 GB memory limit that caused restart loops (raised to 1536 MB). Other optional heavy profiles were config-validated only due ~1.9 GB free RAM; each optional service was verified individually on disposable containers in earlier phases (PG/Redis/Neo4j/ClickHouse/Redpanda/Timescale). | PASS_WITH_HOST_LIMIT |

No unrelated container/volume was modified; all disposable `aegis_v3_*` containers and volumes
created during verification were removed.

## 2. Local staging candidate verification

| Area | Evidence | Result |
| :--- | :--- | :--- |
| Production Next.js standalone + real FastAPI API (no demo mode) | `2026-12-18-live-dashboard-audit.json` - 14/14 routes, 6/6 interactions, 0 page/console errors, 0 unexpected 5xx | PASS |
| Kafka application consumer group | unit 4 passed; live Redpanda consumer group 1 passed (duplicate replay, DLQ sanitized, offsets/restart, lag, rebalance) | PASS |
| Redis features schema v3 + live parity + AOF restart | 15 live tests passed earlier; AOF restart evidence PASS | PASS |
| ClickHouse analytics endpoints | unit + live 1 passed (9 endpoints, projection health, parity vs SQL) | PASS |
| ML artifacts validation | 13/13 tabular validated, parity <=4.9e-7; PaySim findings documented | PASS_WITH_FINDINGS |
| DB integrity + backup/restore | `2026-12-18-database-integrity-backup-restore.json` PASS (0 rows lost, audit chain verified) | PASS |
| Extended recovery drills | `2026-12-18-recovery-drills-v3.json` 4/4 PASS | PASS |
| XRPL live Testnet read-only | `2026-12-18-xrpl-live-testnet.json` PASS | PASS |
| GPU benchmark | `2026-12-18-gpu-benchmark-v3.json` PASS | PASS |
| Sustained TPS benchmark | `2026-12-18-sustained-tps-benchmark.json` PASS (10/25 TPS sustained; 50/100/250 not; zero loss; 1000 not claimed) | PASS_WITH_LIMITS |
| Security SAST/secret/deps/SBOM | `FINAL_SECURITY_ASSESSMENT.md` + evidence JSONs | PASS_WITH_GAPS |
| CI workflows updated + local equivalents | `.github/workflows/ci.yml`, `ml-pipeline-ci.yml`; local backend/frontend/security logs under `docs/v3/evidence/logs-2026-12-18/` | PASS (hosted CI not run) |

## 3. Local CI-equivalent commands run

```powershell
# Security (see FINAL_SECURITY_ASSESSMENT.md for raw outputs)
bandit -r apps/api/app ml -ll
ruff check --select S --ignore S110,S112 apps/api/app ml
uvx pip-audit -r apps/api/requirements.txt
uvx pip-audit -r requirements-optional.txt
python scripts/secret_scan_v3.py docs/v3/evidence/2026-12-18-secret-scan-final.json
(cd apps/web && npm audit --omit=dev --audit-level=high)
# Backend focused/local-CI suites
python -m pytest tests/test_kafka_consumer.py tests/test_clickhouse_analytics.py tests/test_redis_feature_store.py tests/test_xrpl_connector.py tests/test_xrpl_continuous_events.py tests/test_continuous_ml.py tests/test_mule_monitoring.py tests/test_live_monitoring.py tests/test_event_outbox.py tests/test_event_outbox_lifecycle.py tests/test_reconciliation.py tests/test_service_ingestion_security.py tests/test_postgresql_integration.py -q
# Frontend
(cd apps/web && npm run lint && npm test && npx tsc --noEmit && npm run build)
# Compose
docker compose config --quiet
docker compose --profile graph --profile analytics --profile full-streaming --profile observability --profile ai config --quiet
```

Local results: backend focused suites **83 passed, 11 skipped** (`local-ci-backend-tests.log`; skips are env-gated live tests verified separately); ESLint **0 errors / 15 pre-existing warnings** (`local-ci-web-lint.log`); Vitest **13 files / 69 tests passed** (`local-ci-web-vitest.log`); `tsc --noEmit` **exit 0** (`local-ci-web-tsc.log`); Ruff `E4,E7,E9,F` across `apps/api ml scripts tests` **All checks passed** after fixing 21 unused imports/vars; Ruff `S` (`--ignore S110,S112`) on `apps/api/app ml` **All checks passed**. Full results are recorded under `docs/v3/evidence/logs-2026-12-18/local-ci-*` and summarized in `STAGING_RELEASE_GATE.md`. Hosted GitHub Actions execution is not available in this session;
workflow YAML was parsed/validated locally only.

## 4. Deployment artifacts and constraints

- Required secrets in production/staging: `DB_PASSWORD`, `SECRET_KEY` (32+ unique chars),
  `AEGIS_PII_MASK_SALT`; optional profile passwords must be overridden (local placeholders are
  for loopback development only).
- Do not enable `NEXT_PUBLIC_DEMO_MODE=true` in staging/production.
- Optional Kafka/ClickHouse/Neo4j/Timescale/Ollama remain feature-flagged off by default;
  TimescaleDB is shadow-only (no cutover).
- Staging deployment itself (managed host, TLS, secret manager, persistent volumes, container
  scanning, hosted CI, backup storage/WORM, staging load test, independent pentest) has **not**
  been executed and is a blocking prerequisite before "staging verified".
- See `STAGING_DEPLOYMENT_GUIDE.md`, `STAGING_RELEASE_GATE.md`, `FINAL_RELEASE_READINESS.md`.
