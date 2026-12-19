# AEGIS v3 - Final Recovery Report (H-11)

**Date:** 2026-12-18  
**New extended drill script:** `scripts/verify_recovery_drills_v3.py`  
**Raw evidence:** `docs/v3/evidence/2026-12-18-recovery-drills-v3.json` (log: `logs-2026-12-18/recovery-drills-v3.log`)  
**Overall result:** PASS (4/4 new drills) plus prior live outage/failure evidence retained.

## New drills executed this phase

### 1. PostgreSQL outage and restart (disposable PG 16 container)

| Item | Result |
| :--- | :--- |
| Seeded committed row before outage | `committed-before-outage` |
| Simulated outage | container stopped with 3 s grace; connection probe failed |
| Outage detected | true (5.45 s stop/outage window) |
| Recovery | same container restarted, `pg_isready`, committed row survived unchanged |
| Recovery time (local proxy) | 4.51 s |
| Passed | YES |

This complements the full `pg_dump`/`pg_restore` backup/restore drill in
`FINAL_DATABASE_INTEGRITY_REPORT.md` / `BACKUP_RESTORE_VERIFICATION.md`.

### 2. Kafka/Redpanda broker interruption + consumer restart (live disposable Redpanda 24.2.7)

| Item | Result |
| :--- | :--- |
| Topic / group | `aegis.recovery.5a1535db` / `aegis-recovery-5a1535db` (unique per run) |
| Before outage | published `TX-REC-K-1`, consumer group processed 1, committed offset |
| Broker stopped | consumer surfaced explicit `KafkaConnectionError` (no silent success/false ack) |
| Broker restarted on same data volume | published `TX-REC-K-2` |
| After recovery | new consumer with same group processed exactly 1 (the new event); first event was not reprocessed; DB contains `TX-REC-K-1` and `TX-REC-K-2`; 0 dead letters |
| Passed | YES |

This validates the new Kafka application consumer-group path (H-01) under broker
interruption and restart with durable offsets; it is optional — the outbox/Celery path
remains the default.

### 3. Outbox worker crash / stale lease recovery (simulated Celery worker crash)

| Item | Result |
| :--- | :--- |
| Setup | event enqueued, then marked `PROCESSING` with a claim timestamp 120 s in the past and `attempts=1` (stale, simulating worker death before ack) |
| Recovery consumer | `consume_outbox(lease_seconds=30)` re-claimed the stale row, published it, inserted one `event_processed` idempotency row |
| Final state | outbox `PUBLISHED`, attempts=2, failed=0, dead-lettered=0, processed ledger rows=1 |
| Passed | YES |

Graceful stop (`should_stop` / `stopped_early`) releasing unclaimed rows back to `PENDING`
is covered by unit tests and prior live worker restart evidence.

### 4. Ollama unavailable fallback + SSRF guard

| Item | Result |
| :--- | :--- |
| Closed Ollama endpoint | `http://127.0.0.1:65534` (Ollama not running on host) |
| Availability probe | `is_available() = false` |
| Investigation brief | fell back to `Deterministic Grounded Synthesis` / `rule-based-v1`, narrative present, `verification_status=UNVERIFIED` |
| Elapsed | 1.318 s (no hang on 45 s generation timeout) |
| SSRF guard | link-local metadata endpoint `http://169.254.169.254` rejected with `ValueError` |
| Passed | YES |

## Prior live drills retained (same code line, earlier evidence)

| Scenario | Evidence | Outcome |
| :--- | :--- | :--- |
| Redis feature store outage → recovery | `2026-12-18-live-failure-drills.json` (`redis_down` / `redis_recovered`) | ingestion stayed 200; outbox retried, replayed after restart; feature status FRESH |
| Redis AOF restart persistence | `2026-12-18-redis-aof-restart.json` | schema v3 state survived container restart with `appendfsync always` |
| Neo4j outage → recovery | `2026-12-18-live-failure-drills.json` | graph API fell back to SQL with `degraded=true`; outbox retried/replayed; backfill repaired graph |
| ClickHouse outage → recovery | `2026-12-18-live-failure-drills.json` | API reads returned explicit UNAVAILABLE; outbox retried; backfill + reconciliation repaired |
| ML service outage | `2026-12-18-live-ml-outage.json` | continuous ML decision recorded UNAVAILABLE/no misleading NORMAL risk; transaction not dead-lettered; recovered after ML restart |
| API restart | `2026-12-18-live-restart-recovery.json` | data/outbox state persisted and drained after restart |
| Reconciliation mismatch/repair | `2026-12-18-live-pipeline-verification.json` | deliberate mismatch detected and repaired by reconciliation |
| Replay/out-of-order/concurrent/network | focused suites (see local CI evidence log) | duplicate replay idempotent, late/out-of-order Redis windows repaired, concurrent claims safe; network partitions above |

## Measured recovery metrics (local proxies only)

| Drill | Observed downtime / recovery |
| :--- | :--- |
| PostgreSQL stop/start | outage window 5.45 s; ready + data verified 4.51 s after `docker start` |
| PostgreSQL logical restore (previous drill) | dump 0.34 s, restore 4.89 s, 0 rows lost |
| Kafka broker stop/start + consumer resume | explicit failure during outage; new event consumed after restart without first-event replay |
| Stale outbox claim recovery | recovered on first consumer pass with lease 30 s (local SQLite drill) |
| Ollama down | immediate deterministic fallback (1.3 s total including unreachable probe) |

**RPO/RTO caveat:** these are loopback disposable-container measurements on a shared 16 GB
laptop, not staging/production SLOs. Real RTO depends on container orchestration, database
size, backup storage, network, WAL/PITR and operator runbooks. No managed WORM/S3 Object Lock
backup or production HA failover was tested; see `BACKUP_RESTORE_VERIFICATION.md`.
