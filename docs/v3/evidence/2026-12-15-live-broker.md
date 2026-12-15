# Phase 1b live broker verification — Redis 7.0.15 + Celery 5.6.3

Commit: `e5fb4c3` (working tree that was measured; the two fixes are committed there)
Date: 2026-12-15
Hardware: Intel Core i5-12450H, 16 GB RAM, Windows 11 (10.0.26300), CPU only (no CUDA)
Dataset: synthetic `alert.acknowledged` events in a throw-away SQLite database
Command:

```
python live_suite.py            # 14 broker-backed scenarios
python health_e2e.py            # HTTP checks against uvicorn on 127.0.0.1:8011
python resource_probe.py        # CPU/RSS/queue-depth drain of 500 events
```

Environment: `EVENT_OUTBOX_ENABLED=1`, `EVENT_OUTBOX_WORKER_ENABLED=1`,
`EVENT_OUTBOX_ALERT_ENABLED=1`, batch 100, poll 1 s, max attempts 3, retry 1–4 s;
Celery solo pool, `acks_late=True`, `task_reject_on_worker_lost=True`,
prefetch 1; broker and result backend `redis://127.0.0.1:6379/1`.

## Broker and infrastructure

- Redis **7.0.15** runs inside WSL2 Ubuntu 24.04, bound to loopback only
  (`bind 127.0.0.1 -::1`, `protected-mode yes`). Windows reaches it through
  WSL localhost forwarding; `redis-cli ping` and Celery's broker probe return
  `PONG` / `CONNECTED`.
- A background WSL keeper (`sleep infinity`) is required because WSL terminates
  an idle distribution and stops Redis.
- Docker Desktop's privileged service `com.docker.service` is stopped and cannot
  be started without elevation, so the Compose Redis path was not exercised.
  This run is a real broker, but not the planned Compose topology.

## Live suite — 14/14 scenarios

| Scenario | Result | Key evidence |
| :--- | :--- | :--- |
| Broker roundtrip | PASS | 1 claimed, 1 published, 3,641.73 ms roundtrip (poll-based) |
| Bounded batch | PASS | 100 claimed/published, then 150 pending, 100, 50; final 250 published |
| Throughput and latency | PASS | 500 events, 5 tasks × 100, 12.35 s wall, **40.5 events/s**; consumer apply **43.2 events/s**, 2,312.6 ms/task |
| End-to-end latency (same scenario) | PASS | min 2,178.7 / **P50 7,722.9** / **P95 12,083.0** / **P99 12,312.3** / max 12,352.6 ms |
| Duplicate delivery idempotency | PASS | 1 redelivered, 1 duplicate detected, 0 published, processed and projection stayed 751→751 |
| Concurrent workers | PASS | 2 workers, 8 tasks × 100 = **800 claimed / 800 published**, duplicates 0, both workers consumed 4 tasks, processed join 800 |
| Retry then recover | PASS | 5 failures scheduled, first retry delay 898.9 ms, 0 claimed before `available_at`, all 5 published after restore |
| Dead-letter exhaustion | PASS | 3 attempts → 3 dead letters in 4,159.5 ms, payload SHA-256 stored (64 chars), no automatic replay |
| Stale lease reclaimed | PASS | claim aged 600 s against 300 s lease → 2 reclaimed and published |
| Active lease not stolen | PASS | 0 claimed while 2 rows were `PROCESSING` inside the lease |
| Worker crash/restart | PASS | killed mid-batch at 300 pending / **84 processing** / 16 published; 0 claimed before expiry; **1.51 s** recovery after lease aging; final 400 published, 0 dead letters |
| Graceful shutdown/restart | PASS | warm shutdown left 0 `PROCESSING`; 400 pending released; **7.631 s** recovery; final 500 published, 0 dead letters |
| Tenant isolation | PASS | tenant A 5 published, tenant B 5 stayed pending, task org scope = tenant A |
| Transactional rollback | PASS | event id absent after rollback |
| Broker interruption | PASS | while Redis stopped: `UNAVAILABLE` / `TimeoutError`; after restart `CONNECTED`; 5 events published |

The concurrent-claims result is post-fix: the previous SQLite
SELECT-then-UPDATE claim over-claimed overlapping rows and under-drained
(800 claimed but final 400 pending / 400 published). With the atomic
`UPDATE … RETURNING` claim, claimed and published totals are both exactly 800.

## HTTP health end-to-end — 6/6 checks

Real uvicorn app on `127.0.0.1:8011` against the isolated database; the
`event_outbox` block is read from `services.event_outbox`.

| Check | Result | Evidence |
| :--- | :--- | :--- |
| Healthy operation | PASS | HTTP 200, overall `HEALTHY`, outbox `OPERATIONAL`, pending 3, consumer enabled, batch 100, poll 1 s, delivery semantics `at-least-once; idempotent apply per event id` |
| Tenant-scoped counts | PASS | tenant C sees 3 pending, tenant D sees 1; neither sees the global 4 |
| No sensitive payloads | PASS | actor `live-verifier`, payload value `alert-live-1`, `payload` and error text absent; block carries counts/ages/config only |
| Degraded on pending age | PASS | pending aged 600 s → outbox `DEGRADED`, overall `DEGRADED`, `degraded_services=["event_outbox"]` |
| Unavailable on query failure | PASS | table renamed → outbox `UNAVAILABLE`, `reason="OperationalError"`, HTTP still 200, raw SQL error not leaked |
| Recovery after restore | PASS | table restored → `OPERATIONAL`, pending 3, overall `HEALTHY`, no degraded services |

## Resource usage — 500-event drain

Measured by `resource_probe.py` on a dedicated SQLite file, one solo-pool
worker, 5 tasks of 100:

| Metric | Value |
| :--- | :--- |
| Wall time to all published | 8.721 s |
| Throughput | **57.33 events/s** |
| Worker CPU average / peak | 81.6% / 114.1% of one core (psutil per-process; >100% is multi-core accounting) |
| Worker RSS peak | 755.6 MB |
| Redis queue depth peak | 4 |
| Final statuses | `PUBLISHED=500` |
| `event_processed` join / projection | 500 / 500 |
| Dead letters | 0 |

The probe's own occurrence→publish latency (P50 ~28.2 s) includes the idle time
between seeding and the start of the drain, so the suite's 12.35 s burst latency
above is the number to use.

## Reliability fixes confirmed by this run

- **SQLite atomic claim** (`apps/api/app/events/outbox.py`): one
  `UPDATE … RETURNING` instead of SELECT-then-UPDATE; claimed ids re-sorted by
  `occurred_at` because `RETURNING` does not preserve the subquery order.
  PostgreSQL keeps `FOR UPDATE SKIP LOCKED`.
- **Windows event loop** (`apps/api/app/worker/outbox_consumer.py`): the solo
  worker sets `WindowsSelectorEventLoopPolicy`; the Proactor self-pipe reset
  (`WinError 64`) had stopped consumption with the queue growing to 76.
- `tests/test_event_outbox_lifecycle.py` 22 passed; `test_event_outbox.py` 9,
  `test_event_outbox_ingestion.py` 9, `test_event_outbox_scoring.py` 6,
  `test_event_outbox_recovery.py` 4; producers 13; Ruff clean.
- **Test isolation:** with live Redis up, `resolve_execution_backend()` correctly
  chose Celery for `test_api_workflow_functions.py`, but that test runs no Celery
  worker and waited 180 s for a local completion. The fixture now pins
  `EXECUTION_BACKEND=local` (commit `a10f9cf`); the test passes in 31 s. The
  auto→Celery selection remains covered by the distributed-jobs tests and this
  live suite.

## Caveats

- **PostgreSQL `SKIP LOCKED` is unverified**: no PostgreSQL server is available
  on this host (Docker daemon unavailable), so only the SQLite atomic claim is
  measured. The concurrent-worker result does not prove the Postgres branch.
- **Compose Redis is unverified**: WSL2 Redis is a real broker but an isolated
  local fallback, not the Compose service. Its data directory and `bind` setting
  are host-local only.
- **At-least-once only.** Duplicate delivery is absorbed by `event_processed`;
  exactly-once is not claimed.
- **Single-host laptop numbers.** 40–57 events/s and 755 MB RSS are SQLite plus
  one solo worker on this machine, not a cluster or a Postgres/Timescale result.
- The crash and restart scenarios simulate lease expiry by aging `claimed_at`;
  they do not wait 300 s of real time.
- Numbers in `live_results.json`, `health_results.json` and
  `resource_results.json` are raw and unedited.
