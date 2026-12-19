# AEGIS v3 — Target Architecture

Status: **PARTIALLY IMPLEMENTED** - Phase 1 (event envelope + transactional
outbox) and Phase 1b (batch/lifecycle producers + Celery consumer) are in the
code behind flags, benchmarked, verified live through Redis/Celery on SQLite,
PostgreSQL and an isolated 9-service Docker Compose stack. Phase 2 (TimescaleDB
shadow time-series store: optional `docker-compose.timescale.yml` override,
guarded migration `0010_timescale_timeseries`, chunked resumable backfill and
query-parity verification) is **VERIFIED** on a single-host synthetic fixture
with flags off; API request-path cutover, live dual-write and production-volume
benchmarks were not exercised. Phase 3 (Redis online feature store: versioned
`aegis:feat:{org}:{entity}:v1` hashes with TTL, atomic Lua updates,
velocity/pass-through/device/geo features from `transaction.ingested`, explicit
freshness/lag/stale states, event-id idempotency and `/system/pipeline-health` +
CLI exposure) is **VERIFIED** on an isolated single-host Redis 7.4.9 container
with synthetic data; online reads remain shadow/diagnostic and are not cut over
into scoring. Later phases (Neo4j, ClickHouse, stateful investigations, live UI)
remain design-stage.
Companion: `REPOSITORY_AUDIT.md`, `IMPLEMENTATION_TRACKER.md`

## 1. Principles

1. **Additive, never a rewrite.** The v2 CSV/replay path, RBAC, audit chain, threat
   memory, SHAP, Transformer, Isolation Forest, graph correlation and Ollama stay.
2. **Flag-gated.** Every new store or consumer has an explicit enable flag. Absence
   of Kafka/Neo4j/ClickHouse degrades to a documented path, not a 500.
3. **Reversible.** Every schema change has a tested downgrade; every cutover has a
   backout.
4. **Honest.** No compliance certification, no copied metrics, no synthetic data
   presented as live. Stale and unavailable states are visible in the UI.
5. **Laptop-first.** A 16 GB Windows machine with a 6 GB RTX 4050 must be able to run
   the core loop without the full distributed stack.

## 2. Profiles

| Profile | Services | Purpose |
| :--- | :--- | :--- |
| `core` (default) | Gateway + SQLite/Postgres + Redis + ML service + web | Existing v2 behaviour, no new dependencies |
| `stream-lite` | core + outbox consumer + Redis feature store | Continuous state without Kafka |
| `stream` | stream-lite + Kafka/Redpanda | Durable event backbone |
| `analytics` | stream + TimescaleDB + ClickHouse | Time-series + columnar analytics |
| `graph` | analytics + Neo4j | Durable entity graph |

The `core` profile must remain green at all times. `analytics` and `graph` are
optional and are not claimed as verified until their checks run on real services.
Phase 2 adds the TimescaleDB piece as an optional Compose override
(`docker compose -f docker-compose.yml -f docker-compose.timescale.yml ...`):
it swaps only the `postgres` image/volume for `timescale/timescaledb-ha:pg16`
(which includes pgvector) while the base `pgvector/pgvector:pg16` service stays
the default.

## 3. Logical architecture

```
CSV / API / simulator
        │  (existing writes, same transaction)
        ▼
  domain tables ──────────────► outbox(event_envelope)
        │                              │
        │                              ├── outbox consumer (stream-lite)
        │                              │       ├── Redis online features
        │                              │       ├── investigation state machine
        │                              │       └── projections
        │                              │
        │                              └── Kafka producer (stream profile)
        │                                      ├── Timescale writer
        │                                      ├── ClickHouse writer
        │                                      └── Neo4j projector
        ▼
  existing REST/UI ◄──── read models / analytics endpoints (flag-gated)
```

The outbox is the seam. It lets v3 be built and replayed with **zero** new
infrastructure, then attach Kafka without changing producers.

Producers, all in the caller's transaction (Phase 1 + 1b):

| Path | Event | Granularity |
| :--- | :--- | :--- |
| Audit write | `audit.event.appended` | per audit row |
| CSV/dataframe ingest | `ingestion.batch.persisted`, `ingestion.job.completed` | per committed batch + per job |
| Realtime/batch scoring | `scoring.event.persisted`, `scoring.batch.completed` | per realtime score / per upload |
| Alert create / `PATCH /alerts` | `alert.raised`, `alert.{acknowledged,resolved,dismissed}`, `alert.risk_updated` | per transition |
| Case create / update / feedback | `case.opened`, `case.assigned`, `case.status_changed`, `case.reopened`, `case.decision_recorded` | per transition |
| Investigation job store | `investigation.{requested,started,completed,failed,cancelled,interrupted}` | per lease attempt/transition |

Lifecycle identity is derived from the audit row that records the mutation (or
the job attempt for machine transitions), so a retry of the same mutation is a
no-op while a genuine second transition gets a new `event_id`. See
`EVENT_CONTRACTS.md` for the identity and dedup rules.

The Celery consumer (`aegis.consume_event_outbox`) polls one bounded batch per
tick, claims rows with a lease, retries with exponential backoff into a
dead-letter table after the attempt budget, reclaims stale claims after a worker
crash, and releases unprocessed claims on graceful shutdown. PostgreSQL claims
with `FOR UPDATE SKIP LOCKED`; SQLite, which has no row lock, claims with a
single atomic `UPDATE … RETURNING`. Delivery is **at-least-once**; idempotent
apply by `event_id` is what makes redelivery harmless. Exactly-once is not
claimed.

The live Phase 1b run (Redis 7.0.15 in WSL2 + Celery 5.6.3, isolated SQLite)
verified this path end to end: 14/14 scenarios, 800/800 events claimed and
published by two workers, crash recovery in 1.51 s and graceful restart in
7.631 s (`evidence/2026-12-15-live-broker.md`). PostgreSQL 16.16 in WSL2 was then
verified separately: 9 migrations applied and rolled back, 22-table schema parity,
`FOR UPDATE SKIP LOCKED` multi-worker claiming with no lost increments after the
atomic projection upsert fix (`fffefe2`), stale-lease/retry/dead-letter/tenant
semantics, connection-termination recovery, and a live PostgreSQL + Redis/Celery
scenario suite (`evidence/2026-12-15-postgresql-verification.md`,
`evidence/2026-12-15-live-pg-redis-celery.md`). The 9-service Docker Compose
topology (postgres, migrate, redis, api, ml-service, web, worker, beat,
prometheus) was verified on 2026-12-16 in an isolated project: migrations and
health checks passed, a real producer event drained through beat + Celery worker
via Redis in 1.867 s, and PostgreSQL, Redis and outbox state survived both a
restart and a `down`/`up` recreate (`evidence/2026-12-16-phase1b-compose-closure.md`).
This is single-host Docker Desktop verification, not a production deployment.

## 4. Event envelope

One versioned envelope for every state change:

| Field | Type | Rule |
| :--- | :--- | :--- |
| `event_id` | UUID string | producer-generated; idempotency key |
| `event_type` | string | `domain.entity.action`, e.g. `transaction.ingested` |
| `event_version` | int ≥ 1 | schema version; unknown versions are dead-lettered |
| `occurred_at` | aware UTC datetime | naive datetimes rejected |
| `org_id` | string | required; every consumer re-validates tenancy |
| `aggregate_type` / `aggregate_id` | string | the entity the event is about |
| `correlation_id` | string? | request/trace correlation |
| `causation_id` | string? | the event that caused this one |
| `producer` | string | service name, not a user email |
| `payload` | object | schema-validated per `event_type` + version |

Delivery is **at-least-once**. Consumers must be idempotent by `event_id`.
Ordering is per aggregate, not global. Poison messages go to a dead-letter table
with the validation error, never silently dropped.

## 5. State and stores

- **Postgres/SQLite (OLTP):** existing tables + outbox + consumer checkpoints +
  dead letters. Remains the source of truth for cases and audit.
- **Redis (Phase 3, verified behind flags):** online feature keys
  `aegis:feat:{org}:{entity}:v1` with TTL, `schema_version`, `updated_at` and
  `last_event_at`, updated atomically by one Lua script per
  `transaction.ingested` event (`app/services/feature_store.py`). Sender and
  receiver velocities (1 h/24 h), pass-through ratio, cumulative totals,
  device set/`is_new_device` and geo state are derived from the outbox event and
  never become the only copy (`transactions` is authoritative). Idempotency is
  keyed by event id in a TTL'd Redis marker plus SQL `event_processed`;
  redelivery and `rebuild_projection` replays do not double-count. Reads report
  `FRESH|STALE|MISSING|SCHEMA_MISMATCH|UNAVAILABLE` with freshness age, event
  lag and `usable_for_scoring` (false when stale, disabled, or
  `REDIS_FEATURES_READS_ENABLED=false`); exposed in `/system/pipeline-health`
  `services.feature_store`, `GET /system/feature-store/entities/{entity_id}`
  and `scripts/redis_features.py` (`status|read|clear`, bounded `SCAN`).
  `EVENT_OUTBOX_TRANSACTION_ENABLED`, `REDIS_FEATURES_ENABLED` and
  `REDIS_FEATURES_READS_ENABLED` default to `false`; streaming producer emits a
  deterministic event per inserted transaction only when explicitly enabled;
  a Redis failure makes the outbox consumer retry instead of losing the event.
  Online features are shadow/diagnostic and scoring is not cut over. Verified
  2026-12-17 (`evidence/2026-12-17-redis-features-phase3.md`).
- **TimescaleDB (Phase 2, shadow behind flags):** v2 `transactions` stays the
  source of truth; optional `Timescale` override runs
  `timescale/timescaledb-ha:pg16` (ships TimescaleDB + pgvector) with a guarded
  `timeseries_transactions` hypertable keyed on `(org_id, transaction_id,
  timestamp)`, compression (7 days, segment by `org_id`) and retention
  (365 days) policies, a daily `timeseries_daily_entity_features` continuous
  aggregate, and resumable backfill checkpoints (`timeseries_backfill_state` /
  `timeseries_backfill_chunks`). `TIMESCALE_ENABLED`,
  `TIMESCALE_READS_ENABLED` and `TIMESCALE_BACKFILL_CHUNK_SIZE` default off;
  `scripts/timescale_backfill.py` runs backfill/parity. Base Postgres profile
  (`pgvector/pgvector:pg16`) is unchanged and treats migration 0010 as a guarded
  no-op. Verified 2026-12-17 (`evidence/2026-12-17-timescale-phase2.md`).
- **ClickHouse:** append-only event/score tables, `ReplacingMergeTree` by event id,
  tenant/time sort keys for analytics.
- **Neo4j:** account/device/beneficiary/transaction projection; idempotent `MERGE`
  by stable keys; tenant property on every node and relationship.

## 6. Investigation state machine

States: `OPEN → TRIAGED → INVESTIGATING → ESCALATED → CLOSED` with explicit
`REOPENED`. Transitions append evidence and audit rows; they never freeze accounts
or move money. A transition is either analyst-driven or policy-driven with a
recorded policy id. Restart recovery uses leases, not in-memory state.

## 7. Failure semantics

| Failure | Behaviour |
| :--- | :--- |
| Kafka down | Producer buffers in outbox; UI shows backlog, not “live” |
| Redis down | Feature reads report stale/unavailable; scoring falls back to batch features |
| Timescale down | OLTP queries keep serving; time-series endpoints return 503 with reason |
| Neo4j down | Graph endpoints fall back to the in-process detector |
| ClickHouse down | Analytics endpoints return 503; no empty chart pretending zero |
| Poison event | Dead-letter row + metric + alert; consumer continues |
| Replay storm | Idempotent writes; bounded consumer concurrency; backpressure visible |

## 8. Migration strategy (expand → backfill → cutover → contract)

1. **Expand:** add outbox + new tables/columns, keep old reads/writes.
2. **Dual-write:** domain write + outbox row in one transaction.
3. **Backfill:** chunked, resumable, idempotent copy into the new store.
4. **Shadow read:** compare old vs new for a fixed fixture; publish parity evidence.
5. **Cutover:** flip the read flag; keep the old path for one release.
6. **Contract:** remove the old path only after the rollback window.

Every step has a downgrade. SQLite dev/tests must pass at every step.

## 9. Security model

- Tenant (`org_id`) is mandatory on events and re-checked by every consumer.
- Producers/consumers authenticate to the broker; no ambient trust.
- Event schemas are validated; unknown versions are rejected, not coerced.
- Replay/projection rebuild/admin actions emit audit events.
- Secrets stay in the environment or a secret store; never in the repo, logs, or
  event payloads.
- No auto-freeze, no money movement. Those remain outside the system’s authority.

## 10. Observability

Required metrics: ingest rate, outbox backlog and age, consumer lag, feature
freshness, projection lag, dead-letter count, error rate, p50/p95 latency.
Health endpoints must distinguish `ok`, `degraded`, and `unavailable`, with a reason.

## 11. Non-goals and non-claims

- Not a certified compliance product. No SOC 2 / PCI / regulatory claim.
- Not a real-time payment authorizer. It scores and investigates; humans decide.
- No performance number is valid until `docs/v3/evidence/` contains the raw run
  on named hardware with a named dataset.
