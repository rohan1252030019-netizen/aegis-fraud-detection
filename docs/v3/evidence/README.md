# Evidence Directory

This directory holds raw, dated evidence for claims made in v3 documentation.

Rules:

1. One file per run: `YYYY-MM-DD-<subject>.md`, with the raw log or JSON beside it.
2. Each file records commit, date, hardware, dataset, exact command, environment
   profile/flags, results, and caveats.
3. A number in a README, post, or release note must link to a file here.
4. Failed and partial runs are kept. Deleting an inconvenient run is a process
   violation.
5. No secrets, tokens, customer data, or full dataset rows (PII) are stored here.

Existing evidence:

| File | Subject | Commit | Result |
| :--- | :--- | :--- | :--- |
| `event_outbox_benchmark.md` + `.json` | Phase 1b outbox cost, lifecycle producers and consumer drain | `e2ea88b` (2026-12-14) | 20,000 rows / batch 1,000 / 5 repeats / 50 transitions per kind; 8.66 ms and 585 B per isolated event write; consumer drain 25.1 events/s, 39.4 ms average and 207.3 ms worst apply, 0 dead letters |
| `2026-12-15-live-broker.md` + `-results.json`, `-health.json`, `-resource.json` | Phase 1b live Redis/Celery suite, HTTP health end-to-end and worker resources (SQLite database) | `e5fb4c3` (2026-12-15) | 14/14 broker scenarios (800/800 concurrent claims, crash recovery 1.51 s, graceful restart 7.631 s, 0 dead letters), 6/6 HTTP health checks, 40.5 events/s burst, P50/P95/P99 7,722.9 / 12,083.0 / 12,312.3 ms, peak RSS 755.6 MB |
| `2026-12-15-postgresql-verification.md` + `-pg-schema.json`, `-pg-semantics.json`, `-pg-concurrency-*.json`, `-pg-interrupt.json`, `-pg-bench-*.json` | PostgreSQL 16.16 (WSL2) migrations/schema, claim semantics, leases, retry/dead letter, tenancy, recovery, concurrency and 500–10,000 event benchmarks | `fffefe2` (2026-12-15) | 9 migrations → 22 tables, version 0009; migration round trip + 2 PostgreSQL integration tests passed; semantics all correct; 2,000 events at 1/2/4 workers = 60.38 / 163.79 / 160.66 events/s with 0 duplicates; interrupt recovery 120/120; benchmarks producer 316–447 events/s, consumer 126–145 events/s, peak RSS 73.5–74.7 MB |
| `2026-12-15-live-pg-redis-celery.md` + `-results.json` | Live PostgreSQL 16.16 + Redis 7.0.15 + Celery 5.6.3 scenario suite | `fffefe2` (2026-12-15) | **13/13** scenarios, 516.51 s: 1/2/4-worker drains, rollback, redelivery, stale lease, dead letter, retry/backoff recovery, tenant scope, worker kill recovery (80/80), broker disconnect/reconnect, DB-backend termination recovery (20/20), graceful shutdown; at-least-once only |
| `2026-12-15-full-regression.md` + `2026-12-15-regression-results.json`, `logs-2026-12-15/` | Fresh Phase 1b full regression sweep, Ruff, web checks and failure accounting | `fffefe2` (2026-12-15/16) | 71 files swept per-file: 396 passed, 0 assertion failures, 3 perf deselected, 8 collection errors; after reruns **434 passed**, 0 failed; 5 CI-ignored training/serving replay checks uncompleted (hung `.venv` run, terminated); Ruff clean; web `tsc` clean, 15 lint warnings, vitest 50 passed, build OK, Playwright 18 + 18 passed |
| `2026-12-15-sqlite-bench.json` | SQLite event-plane benchmark, 500/1,000/5,000/10,000 events at 1 and 4 workers | `fffefe2` (2026-12-15) | 55.6-78.4 events/s, all integrity invariants true; kept separate from PostgreSQL results |
| `2026-12-16-phase1b-compose-closure.md` + `2026-12-16-compose-phase1b.json` | Phase 1b isolated Docker Compose topology (9 services), migrations, health, real beat/worker outbox round trip, restart and `down`/`up` persistence | `e46d49f` + closure commit (2026-12-16) | PASS: 9 services; `migrate` exit 0 at `0009_event_outbox` (22 tables); API/ML/Web/Prometheus/Redis checks green; 2 producer events drained in 1.867 s with 0 dead letters; data/volumes survived restart and recreate; isolated project removed afterwards |
| `2026-12-17-timescale-phase2.md` + `2026-12-17-timescale-phase2.json` | Phase 2 TimescaleDB shadow time-series store: optional Timescale HA override (also ships pgvector), guarded migration `0010`, hypertable/compression/retention/daily continuous aggregate, downgrade/re-upgrade, resumable backfill, query parity, plain Postgres guard profile | Phase 2 commit (2026-12-17, parent `30b4144`) | PASS, 144.2 s: TimescaleDB 2.32.3 + pgvector 1.0.0; 25 tables -> 22 on downgrade with 8/8 OLTP rows preserved; live pytest 3 passed; backfill 4/7 partial -> 7/7 completed with 4 checksummed chunks, idempotent rerun 0 chunks, 0 tenant-B rows leaked; parity true for totals (`1486.740000`), 6 hourly velocity buckets, 5 daily entity-day rows and continuous aggregate; base `pgvector/pgvector:pg16` profile stamped 0010 as no-op (22 tables, 0 `timeseries_*`) |
| `2026-12-17-redis-features-phase3.md` + `2026-12-17-redis-features-phase3.json` | Phase 3 Redis online feature store: versioned keys/TTL/atomic Lua apply, velocity/pass-through/device/geo features, freshness/lag/stale/schema-mismatch, event-id idempotency and replay, outbox consumer end-to-end, CLI status/read/clear, batch-scoring identity | Phase 3 commit (2026-12-17, parent `b06b33b`) | PASS, 44.9 s: isolated `redis:7-alpine` 7.4.9 on loopback; pytest `test_redis_feature_store.py` 14 passed (6 SQLite/no-Redis + 8 live) in 25.32 s, 0 skipped; 24 concurrent updates no lost counts; duplicate/redelivery/rebuild replays do not double-count; stale aged key `usable_for_scoring=false`, schema mismatch rejected; CLI disabled/OPERATIONAL/FRESH/clear-refused/9 keys cleared/MISSING; DBSIZE 0 after pytest and CLI; container removed; batch scoring identical flags off vs on |
| `harness/` | Reproducible harnesses: `pg_suite.py`, `pg_live.py`, `sqlite_bench.py`, `sweep.py`, `compose_phase1b.py` (+ non-secret `compose_phase1b.override.example.yml`), `timescale_phase2.py`, `redis_features_phase3.py` | `fffefe2`; `compose_phase1b.py` added in the closure commit; `timescale_phase2.py` added in the Phase 2 commit; `redis_features_phase3.py` added in the Phase 3 commit | Sources for the raw JSON above; no secrets, DSNs read from `AEGIS_PG_*` environment variables (the committed copies have the run password removed); Compose verifiers read secrets from a caller-supplied temp env file; the Phase 3 harness starts/removes its own uniquely named loopback Redis container |
| `2026-12-18-v3-phases4-9-unit-evidence.md` + `logs-2026-12-18/` | Phases 4-9 isolated SQLite/fake-backend/UI verification summary and raw per-suite logs | Uncommitted work on `fix/audit-findings-v1` (baseline `296ef8d`, 2026-12-18) | **Unit/fake only (no live Neo4j/ClickHouse/Kafka/Postgres/Redis):** 12 new focused backend suites passed (61 tests; 5 reconciliation + 2 metrics + 5 failure drills included); regression suites passed (9 outbox, 9 outbox-ingestion, 22 lifecycle, 4 recovery, 6 scoring, 13 producers, 5 XRPL connector, 2 security/observability, 1 API workflow); Timescale SQLite 2 passed/1 skipped (live URL unset); web tsc exit 0, lint 0 errors/15 pre-existing warnings, vitest 11 files/62 tests, build OK, Playwright 20 passed in demo mode. Docker daemon unavailable; live runtime unverified |
| `2026-12-18-v3-event-plane-benchmark.md` + `.json` | Phase 9 reproducible SQLite laptop-profile benchmark: unified ingestion cold/warm batches, continuous simulator ticks, consumer single-event and batch drains with p50/p95 and hardware/RAM metadata | Uncommitted work on `fix/audit-findings-v1` (baseline `296ef8d`, 2026-12-18) | Real synthetic-data run (`--repeat 7 --events 200 --batch-size 25 --single-samples 40`): 200 simulator events in 8 ticks, 217 outbox rows incl. audit events, all 217 published, 0 duplicates/failed/dead-letter; cold/warm ingestion and consumer p50/p95 in file. Host-specific SQLite profile only; not Postgres/Neo4j/ClickHouse/Kafka capacity and not customer evidence |
| `2026-12-18-live-pipeline-verification.json` + `live-failure-drills.json` + `live-ml-outage.json` + `live-restart-recovery.json` | Live disposable-stack verification: PostgreSQL 16.14, TimescaleDB 2.32.3, Redis 7.4.9, Neo4j 5, ClickHouse 24.8, Redpanda 24.2.7, real ML service + API + browser E2E (no demo/mocks) | Uncommitted work on `fix/audit-findings-v1` (2026-12-18) | PASS: 25 live-infra pytest cases (2 PG + 3 Timescale + 15 Redis + 2 Neo4j + 1 ClickHouse + 2 Kafka); full pipeline ingest→DB→outbox→Redis/Neo4j/ML→alert→deep job→live snapshot/SSE/risk-history→reconciliation OK; failure/restart/reconciliation drills passed; Playwright live 1 passed; screenshots; disposable `aegis_v3_*` containers removed afterwards |
| `2026-12-18-live-stack-benchmark.json`, `2026-12-18-secret-scan.json`, `logs-2026-12-18/` | Live-stack benchmark, secret scan and post-live test/audit logs | Uncommitted work (2026-12-18) | Benchmark: 100 tx/200 accounts/306 outbox events/100 SCORED decisions/0 dead letters; ingest p50 758 ms, drain p50 1507 ms (6.27 outbox ev/s) on disposable stack; secret scan 728 files 0 findings; API + venv pip-audit 0 known vulnerabilities (torch CUDA skipped), npm audit 0; current re-audit in `FINAL_COMPLETION_REPORT.md` |

`event_outbox_benchmark.*` is generated by
`python scripts/benchmark_event_outbox.py`; do not hand-edit it, re-run it.

The producer benchmark was taken on the reference Windows/SQLite laptop profile
with all `EVENT_OUTBOX_*` producer flags on, CPU only. It measures producer cost,
not a Postgres/Timescale cluster. The live broker evidence uses Redis 7.0.15 in
WSL2 with Celery 5.6.3 and an isolated SQLite database. The PostgreSQL evidence
uses a real PostgreSQL 16.16 server in WSL2 against the isolated
`aegis_verify_20261215` database; it is not the Compose `postgres` service.
The **Docker Compose topology was verified separately on 2026-12-16** using an
isolated project (`aegis_p1b_verify`) on Docker Desktop: 9 services, migrations,
health checks, real beat + worker outbox round trip and restart/volume
persistence passed (`2026-12-16-phase1b-compose-closure.md`). That closes the
Phase 1b Compose gate; it remains a single-host verification, not a production
deployment claim. The ML training/serving parity tests were re-run on `.venv`
Python 3.12 CPU-only: 6 passed in 47.01 s (`2026-12-16-ml-parity-ci.log`); the
GitHub-hosted `ml-parity` CI job was not executed from this session.

**Phase 2 (TimescaleDB)** was verified on 2026-12-17 with an isolated
single-host Docker Desktop stack and a synthetic 7-row tenant fixture
(`2026-12-17-timescale-phase2.md` + `.json`): the optional
`docker-compose.timescale.yml` override uses `timescale/timescaledb-ha:pg16`
(TimescaleDB 2.32.3 + pgvector 1.0.0) and passed migration/reversibility,
hypertable/compression/retention/continuous-aggregate checks, resumable
checksummed backfill, query parity and tenant isolation; the unchanged base
`pgvector/pgvector:pg16` profile stamped migration `0010` as a guarded no-op.
The shadow store is populated only by `scripts/timescale_backfill.py`; feature
flags remain `false`, the API request path is not routed to Timescale and no
production-volume or cutover benchmark was run.

**Phase 3 (Redis online feature store)** was verified on 2026-12-17 with an
isolated loopback `redis:7-alpine` 7.4.9 container on synthetic data
(`2026-12-17-redis-features-phase3.md` + `.json`): `pytest
tests/test_redis_feature_store.py` passed 14 tests (6 SQLite/no-Redis + 8 live;
25.32 s), covering versioned `aegis:feat:{org}:{entity}:v1` keys with TTL and
schema version, atomic Lua updates under concurrency, velocity/pass-through/
device/geo features, explicit freshness/lag/stale/schema-mismatch states,
event-id idempotency with redelivery/`rebuild_projection` replays not
double-counting, outbox-consumer application with retry-on-Redis-failure, and
tenant isolation with bounded-scan clear. `scripts/redis_features.py` checks
covered disabled/empty/read/clear behavior; `DBSIZE` returned to 0 after pytest
and CLI runs and the container was removed. Batch `AegisPipelineOrchestrator`
scoring on a fixed fixture was byte-identical with Phase 3 flags off vs on
(closed Redis port). Flags remain `false` by default, online reads are not cut
over into scoring, and this single-host standalone Redis run is not a
production-readiness or throughput claim.

Raw sweep totals and every failure, deselect and exclusion are itemised in
`2026-12-15-full-regression.md`; the per-file logs for the reruns are in
`logs-2026-12-15/`. The sweep is not reused from an earlier session — it was
re-run on the commit above.

The audit report (`../REPOSITORY_AUDIT.md`) and the tracker
(`../IMPLEMENTATION_TRACKER.md`) cite test and timing results rather than
benchmark claims.
