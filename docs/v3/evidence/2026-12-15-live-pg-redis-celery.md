# Phase 1b live PostgreSQL 16 + Redis 7 + Celery 5.6 verification

Commit: `fffefe2` (contains `fa92fa8` migration-runner fix and `fffefe2` atomic
projection upsert)
Date: 2026-12-15 (run captured 2026-12-15T12:33:54Z)
Hardware: Intel Core i5-12450H, 16 GB RAM, Windows 11, CPU only (no CUDA)
Database: PostgreSQL **16.16** (Ubuntu 16.16-0ubuntu0.24.04.1) in WSL2 Ubuntu 24.04,
isolated database `aegis_verify_20261215` owned by `aegis` (primary development
database not used)
Broker/result backend: Redis **7.0.15** in WSL2, loopback-only,
`redis://127.0.0.1:6379/3`; `redis-cli ping` returns `PONG`
Worker: Celery **5.6.3**, `--pool=solo --concurrency=1`, real OS worker processes
Command: `python pg_live.py` (harness under `harness/pg_live.py`)
Environment: `EVENT_OUTBOX_ENABLED=1`, `EVENT_OUTBOX_WORKER_ENABLED=1`, batch 100,
poll 1 s, max attempts 3, retry base 1 s, cap 4 s; `acks_late=True`,
`task_reject_on_worker_lost=True`, prefetch 1; `CUDA_VISIBLE_DEVICES=""`

Result: **13/13 scenarios passed, 0 failed, 516.51 s**. Raw output:
`2026-12-15-live-pg-redis-celery-results.json`.

**This is a real Redis broker + real Celery workers + real PostgreSQL 16 server,
but it is not Docker Compose verification.** WSL2 is the approved local fallback;
Compose service startup/health/restart/networking/storage remains blocked because
the Docker daemon cannot be started without elevation.

## Scenarios

| Scenario | Result | Evidence |
| :--- | :--- | :--- |
| 1 worker smoke | PASS | 25 claimed / 25 published / 25 processed / 25 projection events in 1 row, 0 duplicates, 0 dead letters; occurrence→publish p50 2,412.0 ms |
| 2 concurrent workers | PASS | 120/120 published, split 100 + 20, no duplicate claims, second round claimed 0, projection 1 row / 120 events, 0 dead letters; p50 1,579.9 ms, p95 2,714.4 ms |
| 4 concurrent workers | PASS | 120/120 published, split 100 + 20 across four workers, others claimed 0, projection 1 row / 120 events, 0 dead letters; p50 1,714.5 ms, p95 2,602.9 ms |
| Producer rollback | PASS | event + domain write rolled back → 0 outbox rows, 0 processed, 0 projection |
| Redelivery | PASS | first delivery published 1; forced redelivery claimed 1, `duplicates=1`, `published=0`, processed stays 1 and projection stays 1 event |
| Stale lease recovery | PASS | row aged to `PROCESSING` with old claim → claimed and published, processed 1 |
| Unknown event type/version | PASS | 1 row `DEAD_LETTER`, 0 processed, error `Unknown event_version 1 for alert.unknown_type` |
| Retry backoff recovery | PASS | temporary projection-table failure through the real worker: 5 claimed, 5 failed, 5 retries scheduled, 0 dead letters; all rows `PENDING`, attempts 1, backoff delayed; a dispatch inside the backoff window claimed 0; after the window 5/5 published, 5 processed, 0 dead letters |
| Tenant scope | PASS | tenant-A worker published 5/5; tenant B kept 5 `PENDING`, 0 processed, 0 projection |
| Worker interruption | PASS | mid-run kill left 36 published + 44 `PROCESSING`; after lease release and a fresh worker, 80/80 published, 80 processed, projection 80 events in 1 row, 0 dead letters |
| Broker disconnect/reconnect | PASS | with Redis stopped a dispatch failed with `OperationalError` (connection refused); after `systemctl start redis-server` and `PONG`, the next task claimed and published 10/10, 0 duplicates, 0 dead letters |
| Database interruption/recovery | PASS | other PostgreSQL backends terminated; the next dispatch reconnected transparently (`first_error=null`, `pool_pre_ping`) and 20/20 were published, 20 processed, projection 20, 0 dead letters |
| Graceful shutdown | PASS | 40/40 published and processed, no rows left `PROCESSING`, 0 dead letters after signaling the solo worker; exit code 1 from the Windows `CTRL_BREAK_EVENT` |

## What each scenario proves

- **Claiming:** concurrent Celery workers on PostgreSQL use `FOR UPDATE SKIP LOCKED`;
  each event was claimed once. No worker double-published an event and no projection
  increment was lost (after the `fffefe2` atomic upsert fix).
- **Idempotency:** redelivery is absorbed by `event_processed`; the projection does
  not double-count. Delivery is **at-least-once**, never exactly-once.
- **Failure handling:** transient apply failure schedules an exponential retry; a
  dispatch before `available_at` claims nothing; the retry succeeds once the cause is
  removed. Permanent/unknown events dead-letter without blocking other tenants.
- **Tenancy:** an org-scoped worker touched only its tenant; the other tenant's rows
  stayed `PENDING`.
- **Infrastructure failure:** broker loss is surfaced as an error and recovers after
  Redis returns; PostgreSQL connection loss reconnects through the pool and does not
  lose outbox rows.
- **Interruption:** a killed worker leaves `PROCESSING` leases that a later worker can
  reclaim; after recovery all events are published exactly once at the projection
  level.
- **Graceful shutdown:** the signaled worker exits without stuck claims. The signal in
  this scenario arrived after the 40-event batch had already completed, so it proves
  clean exit/no leaked rows at that boundary. The mid-batch release path (claimed rows
  returned to `PENDING` with attempts refunded) is proven separately in
  `2026-12-15-pg-semantics.json` (`graceful_stop`: 5 rows released, attempts 0 → 0)
  and by `tests/test_event_outbox_lifecycle.py`.

## Caveats

- **Not Compose.** WSL2 Redis/PostgreSQL are real services and a legitimate local
  fallback, but they are not the Compose `postgres`/`redis`/`api`/`ml`/`web`/`worker`/
  `beat` topology. No Compose health, startup ordering, restart policy, network or
  volume check was performed.
- **Single host, single worker process per scenario.** The workers run on the same
  laptop as PostgreSQL and Redis; latency includes WSL2 NAT and host contention. The
  numbers are functional evidence, not a capacity plan.
- **Retry simulation.** The retry scenario renames `event_projection` briefly so the
  worker's real apply path raises `UndefinedTableError`, then restores it. This is a
  controlled transient failure, not a production schema outage.
- **DB interruption observation.** The first dispatch after terminating backends
  recovered transparently, so no error was surfaced; the scenario verifies the final
  state (all published, no loss/duplication), not that an error was raised.
- **Graceful shutdown timing.** See the scenario table: the live signal landed after
  the batch drained; mid-batch release is covered by the semantics harness and unit
  tests.
- **Cleanup.** The harness deletes prior verification-tenant rows (`pg-%`) from the
  isolated database before each run; it never touches `aegis_test`/`cnt_project` or
  the primary development database.
- Raw JSON is unedited harness output; both the harness and results are committed
  under `docs/v3/evidence/` (`harness/pg_live.py`,
  `2026-12-15-live-pg-redis-celery-results.json`). The committed harness is the
  run harness with the DSN credentials externalized to `AEGIS_PG_HOST`,
  `AEGIS_PG_USER`, `AEGIS_PG_PASSWORD` and `AEGIS_PG_DB`; no password is stored
  in the repository. Its absolute paths are the run host's.
