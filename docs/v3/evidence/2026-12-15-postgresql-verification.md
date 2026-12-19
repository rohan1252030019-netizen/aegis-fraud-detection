# Phase 1b PostgreSQL 16 verification (WSL2 fallback)

Commit: `fffefe2` (working tree measured; contains `fa92fa8` migration-runner fix and
`fffefe2` atomic projection upsert)
Date: 2026-12-15
Hardware: Intel Core i5-12450H, 16 GB RAM, Windows 11, CPU only (no CUDA)
Server: PostgreSQL **16.16** (Ubuntu 16.16-0ubuntu0.24.04.1) on WSL2 Ubuntu 24.04,
isolated database `aegis_verify_20261215` owned by role `aegis` (primary development
database not used)
Connection: direct WSL VM address `172.26.234.2:5432`, `ssl=disable` (asyncpg TLS
over the WSL NAT relay fails; the Windows localhost relay drops long-lived DDL)
Dataset: synthetic `alert.acknowledged` v1 events in throw-away verification tenants

**This is a WSL2 PostgreSQL fallback, not Docker Compose verification.** The Docker
daemon (`com.docker.service`) is stopped and cannot be started without elevation, so
the Compose `postgres`, `redis`, `api`, `ml`, `web`, `worker` and `beat` services were
not exercised. Nothing in this file is a Compose result.

## Commands

```powershell
# Isolated PostgreSQL DSNs (WSL IP resolved at run time)
$env:AEGIS_PG_DSN="postgresql+asyncpg://aegis:<pw>@<wsl-ip>:5432/aegis_verify_20261215?ssl=disable"
$env:AEGIS_PG_RAW_DSN="postgresql://aegis:<pw>@<wsl-ip>:5432/aegis_verify_20261215"
$env:AEGIS_TEST_POSTGRES_URL=$env:AEGIS_PG_DSN
$env:EVENT_OUTBOX_ENABLED="1"
$env:CUDA_VISIBLE_DEVICES=""

python -m pytest tests/test_postgresql_integration.py -q --tb=short --timeout=300 -p no:cacheprovider
python pg_suite.py schema
python pg_suite.py semantics
python pg_suite.py concurrency --workers 1 --events 2000
python pg_suite.py concurrency --workers 2 --events 2000
python pg_suite.py concurrency --workers 4 --events 2000
python pg_suite.py interrupt
python pg_suite.py bench --events 500   --workers 4
python pg_suite.py bench --events 1000  --workers 4
python pg_suite.py bench --events 5000  --workers 4
python pg_suite.py bench --events 10000 --workers 4
```

Environment profile: `EVENT_OUTBOX_WORKER_BATCH_SIZE=100`, poll 1 s, max attempts 3,
retry base 1 s, retry cap 4 s (live Celery run); `pg_suite.py` uses the project's
`consume_outbox` defaults with batch 100. Harness sources are copied under
`harness/pg_suite.py`, `harness/pg_live.py`, `harness/sqlite_bench.py`.

## Migration, schema, rollback

- `apps/api/alembic/env.py` (`fa92fa8`) pre-creates/widens
  `alembic_version.version_num` to `VARCHAR(128)` and commits after `run_sync`, so
  PostgreSQL transactional DDL is actually persisted. Before this fix all nine
  migrations rolled back at exit and the stock `VARCHAR(32)` column could not hold
  `0009_event_outbox` plus the revision id.
- Fresh upgrade applied all 9 revisions: **22 public tables** (21 domain/outbox
  tables plus `alembic_version`; raw list in `2026-12-15-pg-schema.json`),
  `alembic_version = 0009_event_outbox`, `version_num` length **128**,
  `missing_columns = []` against SQLAlchemy metadata.
- `tests/test_postgresql_integration.py`: **2 passed in 5.85 s** —
  upgrade → `downgrade -1` → `upgrade head` round trip, schema parity, full outbox
  lifecycle, 12 concurrent audit writers, and pool recovery.
- Health probe `check_database`: `status=CONNECTED`, `dialect=postgresql`,
  `server_version=16.16`, `persistent=true`, pool size 10, latency 44.72 ms on the
  first sample (WSL NAT).

## Semantics (`2026-12-15-pg-semantics.json`)

All checks passed on real PostgreSQL:

| Check | Result |
| :--- | :--- |
| Duplicate `event_id` insert | first insert `true`, second `false` (no-op) |
| Tenant isolation | tenant A claimed/published 1; other tenant's 3 rows stayed `PENDING` |
| Stale lease vs fresh lease | stale `PROCESSING` row recovered to `PUBLISHED`; fresh claim left `PROCESSING` and was not stolen |
| Graceful stop mid-batch | after stop with 1 published, 5 claimed rows released to `PENDING` with attempts unchanged (0 before / 0 after) |
| Retry backoff → dead letter | round 1 `PENDING` attempts 1 (`failed=1`, retries 1); round 2 `PENDING` attempts 2; round 3 `DEAD_LETTER` attempts 3, 1 dead-letter row, error records `after 3 attempts` |
| Unknown event type/version | 1 dead letter, error `Unknown event_version 1 for alert.unknown_type` |
| Redelivery | duplicate count 1, `published=0`, projection before 7 / after 7 |
| Final integrity | processed == published (7), projection events == processed (7), 2 dead-letter rows |

Counts after the scenario: outbox 9 (`PUBLISHED=7`, `DEAD_LETTER=2`), processed 7,
projection 1 row / 7 events, dead letters 2. `attempts_total=12`, `retry_attempts=3`.

## Concurrency and claim safety (`2026-12-15-pg-concurrency-*-2000.json`)

2,000 events seeded in batches of 250, then `consume_outbox` workers drain the tenant
in batches of 100 concurrently. Claiming uses `FOR UPDATE SKIP LOCKED` on PostgreSQL.

| Workers | Seed events/s | Drain wall (s) | Drain events/s | Claimed / Published | Duplicates | Dead letters | Avg / max processing ms | Projection |
| :--- | ---: | ---: | ---: | :--- | ---: | ---: | :--- | :--- |
| 1 | 371.54 | 33.122 | 60.38 | 2000 / 2000 | 0 | 0 | 851.34 / 2377.76 | 1 row, 2000 events |
| 2 | 395.70 | 12.211 | 163.79 | 2000 / 2000 | 0 | 0 | 624.93 / 1554.96 | 1 row, 2000 events |
| 4 | 417.06 | 12.449 | 160.66 | 2000 / 2000 | 0 | 0 | 1264.59 / 2732.76 | 1 row, 2000 events |

All invariants true in all three runs: `all_published`, `processed_equals_events`,
`projection_equals_events`, `no_dead_letters`, `no_duplicates`, `no_consumer_errors`,
`single_projection_row`. `attempts_total=2000`, `retry_attempts=0`.

**Defect found and fixed by this test.** The original `_increment_projection`
performed a read-modify-write on `event_projection`; with concurrent PostgreSQL
consumers two workers read the same `event_count` and one increment was lost, so
`projection_equals_events` failed under 2/4 workers. Commit `fffefe2` replaces it with
a dialect-aware atomic upsert (`ON CONFLICT (org_id, event_type) DO UPDATE SET
event_count = event_count + 1` on PostgreSQL; SQLite `INSERT ... ON CONFLICT` path),
using the existing `uq_event_projection_org_type` constraint. With the fix the
projection equals the 2,000 processed events in every run.

Scaling plateaus at 2 workers (~160 events/s): the single Python process, asyncpg
pool and event commit work saturate before 4 workers add value. Two and four workers
remain correct and deadlock-free; three workers were not measured. This is a
single-process asyncio harness on one laptop, not a multi-host benchmark.

## Connection interruption and recovery (`2026-12-15-pg-interrupt.json`)

1. Pre-interrupt batch published 20/20 events.
2. One PostgreSQL backend (`pg_terminate_backend` for another session in the same
   verification database) was terminated.
3. The next consumer call reconnected (`recovered=true`, `last_error=null`) and
   published the remaining 100 events in 1.676 s (3 batches, 0 failures).
4. Final state: 120 outbox rows all `PUBLISHED`, 120 processed, 120 projection events
   in one row, 0 dead letters, `at_least_once=true`, `no_projection_drift=true`.

The harness asserts at-least-once semantics; it does **not** claim exactly-once.

## Throughput decomposition — PostgreSQL, 4 workers, batch 100

Four separate runs, one event count per process, PostgreSQL 16.16 on WSL2.
Sampling: process RSS and cumulative CPU via `psutil` at 0.2 s; queue depth polled
from `event_outbox` every 1 s. A single Python process with 4 concurrent consumers.

| Events | Seed wall (s) | Producer events/s | Drain wall (s) | Consumer events/s | Queue window (s) | Max queue depth | Peak RSS (MB) | CPU (s) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 | 1.341 | 372.85 | 3.457 | 144.63 | 0.684 | 500 | 73.45 | 4.953 |
| 1,000 | 2.733 | 365.89 | 7.918 | 126.29 | 2.113 | 1,000 | 73.88 | 8.562 |
| 5,000 | 11.186 | 446.99 | 34.814 | 143.62 | 10.651 | 5,000 | 74.17 | 36.469 |
| 10,000 | 31.612 | 316.34 | 78.716 | 127.04 | 30.980 | 10,000 | 74.74 | 80.016 |

Latency decomposition (milliseconds; queue wait = `claimed_at - available_at`,
consumer execution = `published_at - claimed_at`, end-to-end = `published_at - occurred_at`):

| Events | Queue p50 / p95 | Exec p50 / p95 / p99 | E2E p50 / p95 / max |
| ---: | ---: | ---: | ---: |
| 500 | 1,008.26 / 1,348.04 | 1,822.25 / 3,317.29 / 3,424.19 | 2,708.28 / 4,499.96 / 4,791.15 |
| 1,000 | 2,030.37 / 6,083.84 | 2,641.60 / 5,268.51 / 5,501.41 | 5,600.33 / 8,075.21 / 8,539.87 |
| 5,000 | 20,663.90 / 27,322.78 | 2,635.03 / 5,051.43 / 5,673.35 | 22,347.47 / 32,161.42 / 35,349.12 |
| 10,000 | 55,460.14 / 72,848.37 | 3,008.10 / 6,223.75 / 7,014.85 | 58,248.14 / 76,881.83 / 79,344.42 |

All four runs: `all_published=true`, `processed_equals_events=true`,
`projection_equals_events=true`, `no_dead_letters=true` (0 dead letters).

Reading the decomposition:

- **Producer persistence:** seeding is one transaction per 250 envelopes, so this
  measures batched insert throughput (~316–447 events/s), not per-event autocommit.
  The earlier isolated per-event SQLite write measured 8.66 ms/event in
  `event_outbox_benchmark.md`; that is a different workload and must not be mixed.
- **Queue wait:** grows with backlog because the producer seeds faster than 4
  consumers drain; at 10,000 events the p50 queue wait is 55.5 s.
- **Consumer execution:** `claimed_at` is stamped for the whole claimed batch, so
  `published_at - claimed_at` includes waiting behind earlier events in the same
  batch. Its p50 (~1.8–3.0 s) is mid-batch; p95/p99 (~5.1–7.0 s) is near the end of
  a 100-event batch, implying roughly 50–70 ms per event serially inside one
  consumer (including row load, idempotent apply, projection upsert and commit).
  Combined with queue wait, this accounts for the end-to-end latency.
- **Broker delivery:** this harness calls `consume_outbox` directly, so there is no
  broker hop, poll delay or Celery serialization cost in these numbers. Broker
  scenarios are in `2026-12-15-live-pg-redis-celery.md`.
- **Memory/CPU:** peak RSS stayed flat at 73.5–74.7 MB across 500–10,000 events; CPU
  scales roughly linearly with event count (4.95 s → 80.0 s). Values are for the
  harness process only, not PostgreSQL's server process inside WSL2.

These are **event-plane throughput numbers**, not financial scoring throughput. No
ML model, feature computation, or transaction scoring is involved.

## SQLite comparison — kept separate (`2026-12-15-sqlite-bench.json`)

A separate harness (`harness/sqlite_bench.py`) ran the same event counts on an
isolated SQLite file (WAL). It is **not** comparable as a PostgreSQL result and is not
mixed into any Postgres claim.

| Events | Workers | Producer events/s | Consumer events/s | Peak RSS (MB) |
| ---: | ---: | ---: | ---: | ---: |
| 500 | 1 | 220.04 | 68.47 | 69.71 |
| 500 | 4 | 250.14 | 55.60 | 70.57 |
| 1,000 | 1 | 227.99 | 78.39 | 70.76 |
| 1,000 | 4 | 286.86 | 72.08 | 71.12 |
| 5,000 | 1 | 346.61 | 67.46 | 71.74 |
| 5,000 | 4 | 301.25 | 55.32 | 73.00 |
| 10,000 | 1 | 288.93 | 68.94 | 70.38 |
| 10,000 | 4 | 251.88 | 57.59 | 72.94 |

All eight cases: `all_published=true`, `processed_equals_events=true`,
`projection_equals_events=true`, `no_dead_letters=true`. SQLite has no
`FOR UPDATE SKIP LOCKED`; its single-writer lock serialises the concurrent consumers,
so 4 workers are consistently *slower* than 1 worker (55–72 vs 67–78 events/s).
PostgreSQL 4-worker throughput (126–145 events/s) is higher than the SQLite
single-process result, but the two use different engines, drivers and concurrency
models — treat this as descriptive, not as a controlled head-to-head benchmark.

## Caveats

- WSL2 PostgreSQL is a real PostgreSQL 16.16 server, but it is **not** the Docker
  Compose topology. Compose `postgres`, `redis`, `api`, `ml`, `web`, `worker`, `beat`
  startup/health/restart/networking/storage checks remain **BLOCKED** on the Docker
  daemon, so Phase 1b remains **PARTIAL**.
- `pg_suite.py` runs `consume_outbox` in-process; the live Celery/Redis/broker path is
  covered separately in `2026-12-15-live-pg-redis-celery.md`.
- The two-worker plateau and the single Python process limit are properties of this
  harness on this laptop, not a capacity plan.
- WSL2 NAT drops idle TCP flows after roughly 60–90 s; all PostgreSQL runs used the
  direct VM IP with `ssl=disable` and kept traffic active. PostgreSQL clock was
  8–11 ms ahead of Windows, so time-based SQL uses server `now()`.
- Raw JSON files are unedited harness output:
  `2026-12-15-pg-schema.json`, `2026-12-15-pg-semantics.json`,
  `2026-12-15-pg-interrupt.json`, `2026-12-15-pg-concurrency-{1,2,4}w-2000.json`,
  `2026-12-15-pg-bench-{500,1000,5000,10000}-4w.json`,
  `2026-12-15-sqlite-bench.json`.
