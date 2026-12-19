# AEGIS v3 - Staging Release Gate (H-15)

**Date:** 2026-12-18  
**Candidate:** uncommitted working tree on `fix/audit-findings-v1` (baseline `296ef8d`); no commit/push/merge/release tag created.  
**Gate verdict:** **CONDITIONAL STAGING READY** - the local verified candidate may be deployed to an isolated staging environment only after the blocking staging-host actions listed in Section 3 are completed and recorded; it is **not** production-ready and no banking-grade claim is made.

## 1. Gate criteria and status

| # | Gate | Status | Evidence |
| :--- | :--- | :--- | :--- |
| 1 | Kafka application consumer group: business processing, idempotent replay, DLQ, manual offsets, restart, lag, rebalance | PASS | unit `tests/test_kafka_consumer.py` 4 passed; live Redpanda `tests/test_kafka_consumer_live_integration.py` 1 passed (`live-kafka-consumer-groups.log`) |
| 2 | Redis schema v3 currency/cold-start/derived features + live parity; AOF restart persistence | PASS | `live-redis-feature-store-v3.log` 15 passed; `2026-12-18-redis-aof-restart.json` PASS (Redis 7 AOF `appendfsync always` restart kept schema v3 hash/counters/TTL `FRESH`) |
| 3 | ClickHouse 9 analytics endpoints/projection health + fail-closed + live parity | PASS | `live-clickhouse-analytics-endpoints.log` 1 passed; unit analytics tests passed |
| 4 | Alert dedup / deep escalation / case correlation / evidence idempotency | PASS (functional) | `test_continuous_ml.py`, `test_mule_monitoring.py`, `test_live_monitoring.py` passed (`logs-2026-12-18/local-ci-backend-tests.log`); prior live PG/ML stack drill `2026-12-18-live-pipeline-verification.json` (alert + deep job COMPLETED + investigation persisted); dashboard live monitoring/risk history PASS |
| 5 | ML artifact validation: reproducibility, leakage, calibration, parity; findings documented | PASS_WITH_FINDINGS | `FINAL_MODEL_VALIDATION.md`, `2026-12-18-model-validation-v3.json` (13/13 tabular validated, 0 failed, parity <=4.9e-7; PaySim findings + composite not recomputed) |
| 6 | Database integrity + backup/restore drill (constraints, FK, audit chain, zero row loss) | PASS | `FINAL_DATABASE_INTEGRITY_REPORT.md`, `2026-12-18-database-integrity-backup-restore.json` |
| 7 | Docker profiles hardened (config, limits, healthchecks, named profiles) | PASS_WITH_HOST_LIMIT | base + all profiles config valid; `graph` profile lifecycle verified end-to-end (healthy/query/restart/down, `2026-12-18-compose-graph-profile-lifecycle.json`); fixed Neo4j `NEO4J_PASSWORD` strict-config crash and 1g limit restart loop (1536m); prior Phase 1b full core Compose closure PASS; other heavy optional profiles config-validated only due 1.9 GB free RAM |
| 8 | GPU inference benchmark CPU vs RTX 4050 CUDA | PASS | `FINAL_GPU_BENCHMARK.md`, `2026-12-18-gpu-benchmark-v3.json` |
| 9 | Security: SAST, secret scan, prod dependency audit, SBOM | PASS_WITH_GAPS | `FINAL_SECURITY_ASSESSMENT.md`; bandit/ruff SAST 0, secret scan 0, pip-audit 0, npm prod 0, SBOMs; container scan and independent pentest NOT VERIFIED |
| 10 | Recovery drills: PG outage/restart, Kafka interruption/consumer restart, outbox worker crash lease recovery, Ollama fallback (+ prior Redis/Neo4j/CH/ML/API drills) | PASS | `FINAL_RECOVERY_REPORT.md`, `2026-12-18-recovery-drills-v3.json` |
| 11 | XRPL Testnet read-only live: RPC poll, cursor/dedupe, unified ingestion+outbox, WebSocket streams/subscribe/reconnect | PASS | `2026-12-18-xrpl-live-testnet.json` |
| 12 | Sustained staged TPS benchmark (laptop lite profile) | PASS_WITH_LIMITS | `FINAL_PERFORMANCE_REPORT.md`, `2026-12-18-sustained-tps-benchmark.json`; supported max verified 25 TPS single-event ingest (drain ~100 TPS); 1000 TPS NOT supported |
| 13 | Live dashboard functional audit across all routes and core interactions | PASS | `FINAL_FUNCTIONAL_AUDIT.md`, `2026-12-18-live-dashboard-audit.json`: 14/14 routes, 6/6 interactions (login, live monitoring snapshot/SSE/timeline, account risk history, simulator start/pause/stop, cases controls, audit controls), 0 page/console errors, 0 unexpected 5xx, screenshots `2026-12-18-live-audit-*.png` |
| 14 | CI workflow updates + local equivalents | PASS (local only) | `.github/workflows/ci.yml`, `ml-pipeline-ci.yml` updated; hosted GitHub Actions not executed; local equivalents: backend focused **83 passed / 11 skipped** (env-gated live tests), Ruff E/F + S clean, ESLint 0 errors/15 pre-existing warnings, Vitest 13 files/69 tests passed, tsc exit 0 (`logs-2026-12-18/local-ci-*.log`) |
| 15 | Docs, tracker, known limitations, final re-audit | PASS | `FINAL_HARDENING_TRACKER.md`, `IMPLEMENTATION_TRACKER.md`, `FINAL_RELEASE_READINESS.md`, `KNOWN_LIMITATIONS.md`, phase reports |
| 16 | Real/authorized banking dataset validation; independent security/ops assessment; regulatory review | BLOCKED / NOT DONE | no licensed bank data, no external assessor, no regulatory sign-off |

## 2. What is verified and safe to demonstrate on staging

- Lightweight default path (outbox + Celery + PostgreSQL + Redis + ML service + web);
- Optional Kafka consumer group/DLQ/offset behaviour, ClickHouse analytics endpoints,
  Redis AOF persistence, Neo4j/Redis/ClickHouse/ML/API outage recovery;
- Tenant isolation, auth/RBAC, service-client ingestion, audit hash chain and backup/restore;
- No autonomous freeze/payment/customer decisions; continuous ML outputs are analyst-review indicators only;
- Truth-in-reporting: unavailable/degraded optional services return explicit status and the UI does not synthesize live telemetry.

## 3. Blocking actions before staging deployment is called "staging verified"

1. Deploy to an actual isolated staging host with managed secrets, TLS and persistent volumes; record host details and health evidence.
2. Run staging backup + clean restore rehearsal with managed encrypted backup storage (and WORM/S3 Object Lock where required) and record RPO/RTO.
3. Run a container/image scanner and sign SBOM/provenance artifacts; rerun hosted CI or equivalent on staging branch.
4. Complete optional profile lifecycle verification on staging hardware (`analytics`, `graph`, `full-streaming`, `observability`, `ai` Ollama only if approved) within RAM/VRAM budgets.
5. Resolve or formally accept PaySim artifact findings (retrain without balance-derived features + refresh embedded metadata) before any PaySim model is promoted.
6. Upgrade dev tooling dependencies (vitest/vite/electron) or remove desktop packaging from scope; re-run npm audit and frontend tests.
7. Re-run live dashboard audit and load tests against staging URLs; verify Prometheus alerts and log redaction/correlation with a real salt.
8. Independent penetration test, model-risk review with licensed/authorized data, and regulatory/compliance review.

## 4. Non-negotiable release prohibitions

No production banking deployment, no autonomous customer/payment freeze, no TimescaleDB
authoritative cutover, no commit/push/merge/release without explicit owner approval, and no
storage of credentials or real customer data in evidence.
