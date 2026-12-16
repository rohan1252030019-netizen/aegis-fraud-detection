# AEGIS v3 — Migration Plan

Status: **PARTIALLY IMPLEMENTED**. Migration `0009_event_outbox` exists and its
upgrade/downgrade is tested on SQLite (Phase 1). No v3 migration has been applied
to a production or shared database.
Rule: every step below is independently reversible and must keep the `core`
profile (SQLite or Postgres, no Kafka/Neo4j/ClickHouse) green.

## 0. Preconditions

- [ ] Baseline tag/commit recorded.
- [ ] `pytest` green on the supported profile.
- [ ] Database backup taken before any schema change.
- [ ] Every new feature has an environment flag defaulting to off.

## 1. Outbox (Phase 1)

**Expand** — *implemented in `0009_event_outbox`*
- Add `event_outbox`, `event_processed`, `event_projection` and
  `event_dead_letter` tables (Alembic `0009`).
- Add `EVENT_OUTBOX_ENABLED` (default `false`).
- No existing table or column is altered.

**Dual-write** — *implemented for the audit path*
- When enabled, `append_event` appends an `audit.event.appended` row in the same
  transaction as the audit entry.
- Rollback of the domain write rolls back the event (covered by
  `tests/test_event_outbox.py`).
- Ingestion and scoring producers are Phase 1b: the ledger has 1.36M rows, so the
  per-row event policy needs a measured decision.

**Backfill**
- Not applicable. Events start at cutover; historical state is not replayed as
  events unless an explicit, audited backfill job is requested.

**Cutover**
- Enable the outbox consumer in `stream-lite`; it marks `published_at` and advances
  a checkpoint row.

**Rollback**
- Set `EVENT_OUTBOX_ENABLED=false`; leave the tables in place (dropping them is a
  separate, later migration). Downgrade `0009` drops the tables and is tested on a
  scratch database.

## 2. TimescaleDB (Phase 2)

**Status (2026-12-17):** expand, backfill and shadow-read parity are implemented
and verified on an isolated single-host Docker Desktop stack
(`evidence/2026-12-17-timescale-phase2.md`). The shadow hypertable is
`timeseries_transactions` (the v2 `transactions` table is not altered); the
backfill is `scripts/timescale_backfill.py` / `app/services/timescale.py`.
Cutover (`TIMESCALE_READS_ENABLED=true` routing API reads) and live dual-write
are **not** wired yet; both flags remain `false`. Downgrade drops shadow-table
data, so take a backup first.

**Expand**
- Add a Timescale-enabled compose profile; keep the existing `pgvector/pgvector:pg16`
  service for the core profile.
- Add hypertable DDL as a guarded migration: only runs when the extension exists.
- Keep the existing `transactions` table as the source of truth during shadow read.

**Backfill**
- Chunk by `(org_id, occurred_at)` with a resumable cursor.
- Record row counts and checksums per chunk in a backfill table.

**Shadow read**
- Compare totals, velocity and per-entity counts between OLTP and Timescale on a
  fixed fixture. Publish the result under `docs/v3/evidence/`.

**Cutover**
- Flip `TIMESCALE_READS_ENABLED=true`; leave OLTP writes unchanged.

**Rollback**
- Flip the read flag off. The hypertable remains; no data loss.
- Downgrade drops continuous aggregates and the hypertable only after a backup.

## 3. Redis feature store (Phase 3)

Status (2026-12-17): **expand implemented and verified behind flags** on an
isolated synthetic Redis 7.4.9 instance (`evidence/2026-12-17-redis-features-phase3.md`).
The consumer-side projection and freshness metadata are live only when
`REDIS_FEATURES_ENABLED=true`; **scoring cutover was not performed** - the batch
pipeline remains the authoritative scoring path and returns identical scores
with the Phase 3 flags on or off. `EVENT_OUTBOX_TRANSACTION_ENABLED` and
`REDIS_FEATURES_READS_ENABLED` default to `false`.

**Expand**
- Key namespace `aegis:feat:{org}:{entity}:v1` (URL-quoted components) with
  `schema_version=1`, `updated_at`, `last_event_at`, TTL
  (`REDIS_FEATURE_TTL_SECONDS`, default 7 days) and auxiliary
  window/device/country/idempotency keys. Implemented in
  `app/services/feature_store.py`; inspected via `scripts/redis_features.py`.
- `emit_transaction_ingested` emits one deterministic-id
  `transaction.ingested` event per inserted transaction when
  `EVENT_OUTBOX_ENABLED=true` and `EVENT_OUTBOX_TRANSACTION_ENABLED=true`
  (same transaction as the rows; off by default keeps bounded batch events).
- `_apply_event` updates Redis from `transaction.ingested` only when
  `REDIS_FEATURES_ENABLED=true`; Redis failure propagates so the outbox
  consumer rolls back `event_processed` and retries with backoff.
- Freshness/lag exposed through `feature_store_status` in
  `/system/pipeline-health`, `GET /api/v1/system/feature-store/entities/{entity_id}`
  and the CLI; `usable_for_scoring` is true only when fresh and the reads flag
  is on. Stale, missing, schema-mismatch and unavailable states are explicit.

**Cutover (not yet executed)**
- Scoring would read online features only when
  `REDIS_FEATURES_READS_ENABLED=true` **and** the read is FRESH; cutover must be
  paired with parity tests against batch-computed features before any scoring
  change.

**Rollback**
- Set `EVENT_OUTBOX_TRANSACTION_ENABLED=false`,
  `REDIS_FEATURES_ENABLED=false` and `REDIS_FEATURES_READS_ENABLED=false`
  (already the defaults); scoring is already on batch-computed features.
- Delete one tenant's namespace with a bounded `SCAN`
  (`python scripts/redis_features.py clear --org-id <uuid> --yes`), never
  `KEYS *`. Idempotency markers expire per
  `REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS` (default 7 days); clear the namespace
  before a full rebuild older than that retention.

## 4. Neo4j (Phase 4)

**Expand**
- Add a projection consumer and stable keys (`org_id`, entity type, entity id).
- Keep the in-process graph detector as the default.

**Backfill**
- Replay events or snapshot the current account/transaction tables in bounded pages.
- Idempotent `MERGE`; store `last_event_id` per node for debugging.

**Cutover**
- `NEO4J_PROJECTION_ENABLED=true`; graph endpoints prefer Neo4j and fall back.

**Rollback**
- Flip the flag off. Neo4j can be wiped and rebuilt from the outbox; it is a
  projection, not a source of truth.

## 5. ClickHouse (Phase 5)

**Expand**
- Create event/score tables with `ReplacingMergeTree` keyed by `event_id`.
- Analytics endpoints are new and flag-gated; existing endpoints unchanged.

**Backfill**
- Replay the outbox or export bounded ranges; dedupe on `event_id`.

**Cutover**
- `CLICKHOUSE_ANALYTICS_ENABLED=true`; UI labels the source.

**Rollback**
- Flip the flag off; analytics endpoints return `503` with a reason, never zeros.

## 6. Cross-cutting rules

1. **No destructive migration in the same release as a feature.** Expand first,
   contract later.
2. **SQLite parity.** Tests that run on SQLite must pass after every migration;
   Postgres-only DDL is guarded.
3. **Data never leaves the tenant.** Backfills and projections filter by `org_id`.
4. **Observable.** Every backfill/cutover writes an audit event and emits a metric.
5. **Documented rollback.** Each release note names the exact flags and downgrade
   commands.
