# AEGIS v3 — Release and Rollback Guide

Status: **DRAFT**. No v3 release has been cut. This document defines the only
conditions under which one may be cut, and how to undo it.

## 1. Versioning

- The v2 line remains tagged and shippable; v3 is developed on its own branch.
- v3 releases use `v3.0.0-alpha.N` until every mandatory phase is `VERIFIED`.
- A phase that is `BLOCKED` does not block a release **only if** its feature flag
  is off by default and the UI reports it as unavailable, not as working.
- The application version string is changed in exactly one place and surfaced by
  `/health`; it must not claim v3 while running v2 code.

## 2. Profiles and flags

Every v3 capability is off by default on the `core` profile.

| Flag | Default | Enables | Absent-runtime behaviour |
| :--- | :--- | :--- | :--- |
| `EVENT_OUTBOX_ENABLED` | `false` | Outbox rows on domain writes | Nothing; tables idle |
| `EVENT_OUTBOX_CONSUMER_ENABLED` | `false` | reserved; no code path reads it yet (superseded by `EVENT_OUTBOX_WORKER_ENABLED`) | No effect |
| `EVENT_OUTBOX_WORKER_ENABLED` | `false` | Celery beat entry `aegis.consume_event_outbox` | Backlog grows visibly; no task is scheduled |
| `EVENT_OUTBOX_ALERT_ENABLED` | `false` | `alert.*` producers | Alert state changes write no event |
| `EVENT_OUTBOX_CASE_ENABLED` | `false` | `case.*` producers | Case changes write no event |
| `EVENT_OUTBOX_INVESTIGATION_ENABLED` | `false` | `investigation.*` producers | Job transitions write no event |
| `KAFKA_ENABLED` | `false` | Kafka transport | Outbox remains the transport |
| `REDIS_FEATURES_ENABLED` | `false` | Online feature reads | Batch features |
| `TIMESCALE_READS_ENABLED` | `false` | Time-series endpoints | OLTP queries, or 503 |
| `NEO4J_PROJECTION_ENABLED` | `false` | Durable graph | In-process graph |
| `CLICKHOUSE_ANALYTICS_ENABLED` | `false` | Analytical endpoints | 503 with reason |

Profiles: `core` (default), `stream-lite`, `stream`, `analytics`, `graph`.
Starting a profile without its services is a configuration error and must fail
at startup with a named missing dependency, not at request time.

## 3. Migrations

- Expand → backfill → shadow read → cutover → contract. No destructive migration
  in the same release as the feature that needs it.
- Every Alembic revision has a tested `downgrade()`.
- SQLite must pass after every revision; Postgres-only DDL is guarded by dialect.
- Backfills are chunked, resumable, tenant-scoped, and write progress rows.
- A backup is taken before cutover and its restore is verified, not assumed.

## 4. Rollback runbook

### Outbox (Phase 1 + 1b)
1. `EVENT_OUTBOX_ENABLED=false`, `EVENT_OUTBOX_CONSUMER_ENABLED=false`,
   `EVENT_OUTBOX_WORKER_ENABLED=false`.
2. Stop the Celery beat entry and let in-flight tasks finish; a hard kill leaves
   `PROCESSING` rows that the next start reclaims after the lease.
3. Producers become no-ops immediately (each checks the flag first), so no new
   rows accumulate. Existing `PENDING` rows stay for a later replay; nothing is
   deleted.
4. Leave tables in place; no data loss. Downgrade drops them only on an explicit
   cleanup release after the rollback window.
5. `event_dead_letter` rows are kept: they are the audit trail of events that
   could not be applied and are never replayed automatically.

### Live Redis/Celery checks and the WSL fallback (Phase 1b)
1. Before a release, health must show `services.event_outbox.status` as
   `OPERATIONAL` (or an explained `DEGRADED`), `consumer_enabled=true`, and the
   broker probe `CONNECTED`. `DEGRADED` means a dead letter exists or the oldest
   pending event is older than 300 s; `UNAVAILABLE` means the stats query failed.
2. Confirm the broker with `redis-cli ping` and a real task drain; do not accept a
   green health block alone, because `UNAVAILABLE` is reported inside the block
   rather than as an HTTP failure.
3. The Compose stack (including its Redis service) was verified on 2026-12-16
   on Docker Desktop in an isolated project (`evidence/2026-12-16-phase1b-compose-closure.md`);
   make sure Docker Desktop is running before using it. The earlier approved
   local fallback is Redis 7.0.15 in WSL2 Ubuntu 24.04, bound loopback-only
   (`bind 127.0.0.1 -::1`, `protected-mode yes`) and kept alive with a
   `sleep infinity` process; WSL otherwise stops the broker when idle. Do not expose it beyond loopback or point it at shared data.
   PostgreSQL verification likewise used PostgreSQL 16.16 in WSL2 on an
   isolated database through the direct VM IP with `ssl=disable` (the Windows
   localhost relay drops long DDL sessions and TLS over the NAT fails). Use an
   isolated database for migrations; never point destructive tests at the
   primary development database. The Alembic runner fix (`fa92fa8`) widens
   `alembic_version.version_num` to 128 and commits after `run_sync`; without it
   PostgreSQL transactional DDL rolls back and the version string does not fit.
4. The Windows solo worker forces `WindowsSelectorEventLoopPolicy`
   (`app/worker/outbox_consumer.py`). If a worker stops consuming while the queue
   grows, check its log for a Proactor `WinError 64` self-pipe reset before
   restarting it.
5. Rollback order: stop beat, stop workers (warm shutdown releases claimed rows),
   then set the event flags off. Leave the outbox tables and dead letters in
   place. A killed worker's `PROCESSING` rows are reclaimed after the lease; the
   idempotent apply absorbs the redelivery.

### Timescale (Phase 2)
1. `TIMESCALE_READS_ENABLED=false`; OLTP remains the source of truth.
2. Drop continuous aggregates, then the hypertable, only after a backup.

### Redis features (Phase 3)
1. `REDIS_FEATURES_ENABLED=false`; scoring falls back to batch features.
2. Delete the namespace with a bounded scan (never `KEYS *`).

### Neo4j (Phase 4)
1. `NEO4J_PROJECTION_ENABLED=false`; in-process graph resumes.
2. Neo4j is a projection; it can be rebuilt from the outbox.

### ClickHouse (Phase 5)
1. `CLICKHOUSE_ANALYTICS_ENABLED=false`; analytics endpoints return 503.
2. Tables may stay; replay rebuilds them.

### Broken release
1. Deploy the previous tag; flags default off, so no schema knowledge is needed.
2. If a migration ran, run its `downgrade()` only after the backup check.
3. Never roll back by editing data by hand.

## 5. Release checklist

- [ ] `ruff`, `pytest`, `tsc`, `eslint`, `vitest`, `next build` green on the
      supported profile; results recorded with the commit.
- [ ] Playwright smoke on `localhost` and `127.0.0.1`, including a wrong-schema
      CSV that returns 422 without crashing the UI.
- [ ] No secrets, `.env`, database, cache, model binary, or uploaded data in the
      commit; `git ls-files` reviewed.
- [ ] Every schema change has an upgrade and a downgrade.
- [ ] Every new endpoint has a tenant-isolation test.
- [ ] Every new dependency is pinned and audited.
- [ ] Evidence files exist for every claimed metric.
- [ ] Rollback runbook updated for anything shipping in this release.
- [ ] Known limitations updated; unresolved items are stated, not hidden.
- [ ] Servers started for testing are stopped; temp artifacts removed.

## 6. Readiness verdict rubric

| Verdict | Meaning |
| :--- | :--- |
| READY | Mandatory phases VERIFIED on the reference hardware; rollback proven |
| READY FOR CONTROLLED PILOT | Core path VERIFIED; optional stores BLOCKED but flag-off and honest |
| NOT READY | Any mandatory phase unverified, or any claim unsupported by evidence |

The verdict is written at the end of `docs/v3/REPOSITORY_AUDIT.md` and must cite
the evidence it rests on. “Not ready” with a precise blocker list is a valid,
successful outcome.

## 7. What a v3 release may never do

- Freeze an account, block a payment, or move money automatically.
- Present synthetic or demo data as live.
- Claim a compliance certification or approvability.
- Publish a metric without an evidence file.
- Hide a degraded or unavailable subsystem behind empty charts.
