# Phase 3 - Redis online feature store verification

- Date: 2026-12-17 local (run window `2026-12-16T20:16:56Z` to
  `2026-12-16T20:17:41Z`, 44.9 s)
- Branch / commit: `fix/audit-findings-v1`, Phase 3 commit (parent `b06b33b`);
  local only, not pushed or merged
- Host: Windows laptop reference profile (Intel i5-12450H, 16 GB RAM), Docker
  Desktop Linux engine 29.9.3
- Data: synthetic transactions/accounts only; no customer data, no secrets in
  this directory
- Profiles / flags verified: default flags `EVENT_OUTBOX_TRANSACTION_ENABLED=false`,
  `REDIS_FEATURES_ENABLED=false`, `REDIS_FEATURES_READS_ENABLED=false`; isolated
  standalone `redis:7-alpine` container on loopback `127.0.0.1:56379`; base
  `docker-compose.yml` unchanged
- Raw report: `2026-12-17-redis-features-phase3.json`
- Reproducer (run with the repo `.venv` Python 3.12; no env file or secrets
  required):

```powershell
.\.venv\Scripts\python.exe docs\v3\evidence\harness\redis_features_phase3.py `
  --port 56379 `
  --report docs\v3\evidence\2026-12-17-redis-features-phase3.json
```

The harness starts a uniquely named `aegis_p3_redis_<hex>` container with label
`aegis.phase3=redis`, runs `pytest tests/test_redis_feature_store.py` with
`AEGIS_TEST_REDIS_URL=redis://127.0.0.1:56379/0`, drives
`scripts/redis_features.py`, checks `DBSIZE=0` after each stage, removes the
container and verifies no labelled container remains.

## 1. Isolated Redis container

- Image: `redis:7-alpine` (locally present; no pull performed); Docker reported
  server `7.4.9`; `redis-cli ping` -> `PONG`; ready in 1.02 s.
- Listen address: `127.0.0.1:56379` only; no Compose project, fixed container
  name, volume or unrelated container was touched.
- Cleanup: `removed=true`, `containers_remaining=[]`,
  `labelled_containers_remaining=[]`.

## 2. What Phase 3 implements

All writes are opt-in and off by default; the v2 `transactions` table remains
the source of truth.

- **Namespace and schema.** Entity state lives in a Redis hash at
  `aegis:feat:{org_id}:{entity_id}:v1` (prefix configurable via
  `REDIS_FEATURE_KEY_PREFIX`; org/entity components are URL-quoted so
  separators cannot collide). Every hash stores `schema_version=1`, `entity_id`,
  `updated_at` (Redis `TIME` at apply), `last_event_at` (transaction event
  time), last-event identifiers and the feature fields. Auxiliary keys
  (`:outwin`, `:outamt`, `:inwin`, `:inamt`, `:devices`, `:countries` at `:v1`)
  hold per-entity window sorted sets, amounts, device set and country set.
- **TTL.** Entity hashes, populated auxiliary keys and idempotency markers all
  receive explicit `EXPIRE`/`EX` (`REDIS_FEATURE_TTL_SECONDS=604800` and
  `REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS=604800` by default).
- **Atomic updates.** One Lua script does everything in a single Redis command:
  checks the idempotency key `aegis:feat:idem:{org_id}:{event_id}:v1`, prunes
  windows older than 24 h, records the event in the sender outbound and receiver
  inbound sorted sets, recomputes 1 h/24 h counts and amounts with wall-clock
  Redis `TIME`, updates cumulative counters, sender device set/`is_new_device`
  and geo state (`last_country`, `country_count`, `geo_changed`,
  `last_location`, `previous_location`, `location_switch_count`), receiver
  velocity/inflow, 24 h pass-through ratio, refreshes TTLs, and only then writes
  the idempotency marker. Redis executes the script atomically, so concurrent
  consumers cannot lose or double-apply an increment.
- **Velocity / pass-through / device / geo features.** Sender hash carries
  `outflow_count_1h`, `outflow_count_24h`, `velocity_count_1h`,
  `velocity_amount_1h`, `velocity_count_24h`, `velocity_amount_24h`,
  `inflow_*`, `passthrough_ratio_24h`, `device_count`, `is_new_device`,
  `last_device_id`, `country_count`, `last_country`, `geo_changed`,
  `last_location`, `previous_location`, `location_switch_count`,
  `last_ip_address`, `last_channel`. Receiver hash carries cumulative
  in/out totals plus the same inflow/outflow/velocity/pass-through window fields.
  A 2 h-old event increments cumulative/24 h values but not the 1 h window, and
  never moves `last_event_at` backwards.
- **Idempotency.** Event ids are blocked by the Redis marker, and SQL
  `event_processed` remains the authoritative outbox ledger. The outbox consumer
  (`_apply_event`) calls the feature store only for `transaction.ingested` when
  `REDIS_FEATURES_ENABLED=true`; a Redis failure propagates so the consumer rolls
  back the processed row and schedules a retry/backoff instead of silently
  losing the event. A redelivered event or a `rebuild_projection` replay returns
  `DUPLICATE` and leaves counters unchanged.
- **Freshness, lag and stale state.** `get_entity_features` reports
  `FRESH`, `STALE`, `MISSING`, `SCHEMA_MISMATCH` or `UNAVAILABLE` (plus
  `fresh`, `stale`, `freshness_age_seconds`, `event_lag_seconds`,
  `stale_after_seconds`, `ttl_seconds`, `schema_version`,
  `observed_schema_version`, `usable_for_scoring`). A key older than
  `REDIS_FEATURE_STALE_SECONDS` (300 s default) is `STALE` with
  `usable_for_scoring=false`; a key whose `schema_version` differs is
  `SCHEMA_MISMATCH` with no features returned; an unreachable/disabled store is
  `UNAVAILABLE` and never raises into the health endpoint. `usable_for_scoring`
  is only true when the store is fresh **and**
  `REDIS_FEATURES_READS_ENABLED=true`.
- **Exposure.** `/system/pipeline-health` now includes a `feature_store` block
  (status `DISABLED`/`OPERATIONAL`/`DEGRADED`/`UNAVAILABLE`, sampled entity
  counts by fresh/stale/schema-mismatch, max freshness age, max event lag,
  latency, Redis version, scan-limit flag). A tenant-scoped diagnostic endpoint
  `GET /api/v1/system/feature-store/entities/{entity_id}` returns the freshness
  record (HTTP 503 for `UNAVAILABLE`); `scripts/redis_features.py` provides
  `status`, `read`, and confirmed `clear` (bounded `SCAN`, never `KEYS`).
- **Streaming producer.** `app/events/producers.py` adds
  `emit_transaction_ingested` with a deterministic UUID-v5 event id from
  `(org_id, transaction_id)` so producer retries/re-ingests do not duplicate
  events. `persist_transactions` emits one event per inserted row only when
  `EVENT_OUTBOX_ENABLED=true` and `EVENT_OUTBOX_TRANSACTION_ENABLED=true`,
  inside the same transaction as the rows (rollback removes both). Default
  ingestion keeps the bounded batch-event policy from Phase 1b.
- **Fail-closed.** With flags off, the store returns `DISABLED`/`UNAVAILABLE`
  without connecting; `apply_transaction_event` raises
  `FeatureStoreUnavailable`; the consumer test with a closed Redis port showed
  `failed=1`, `attempts=1`, row back to `PENDING`, and 0 `event_processed` rows.

## 3. Live and non-live tests

`pytest tests/test_redis_feature_store.py -q -p no:cacheprovider` against the
isolated Redis: **14 passed in 25.32 s**, 0 failed, 0 skipped.

- 6 SQLite/no-Redis tests: flags-off/fail-closed, unreachable Redis
  `UNAVAILABLE`/raise, outbox retry when Redis is down, deterministic producer
  id + registry validation + cross-tenant distinction, `persist_transactions`
  streaming emission dedupe/rollback, and batch-scoring identity with flags off
  vs on (pointing at a closed Redis port).
- 8 live Redis tests: namespace/TTL/schema + 24 concurrent atomic updates;
  velocity/pass-through/device/geo features including 2 h-old event windows and
  device novelty; idempotency via duplicate event id and envelope replay;
  freshness/lag/stale/schema-mismatch/health status; tenant isolation and
  bounded confirmed/unconfirmed clear; consumer end-to-end with redelivery and
  `rebuild_projection` replay (counters remain 2 events / `101.0`); scoped feature
  read endpoint behavior (FRESH 200, MISSING 200, disabled 503).

DBSIZE after pytest: `0`; DBSIZE after CLI checks: `0` (test fixtures and CLI
clear leave the isolated Redis clean).

## 4. CLI smoke checks against the isolated store

| Check | Command (flags via env) | Result |
| :--- | :--- | :--- |
| disabled path | `redis_features.py status` with `REDIS_FEATURES_ENABLED=false` | exit 0, `status=DISABLED`, `enabled=false` |
| empty enabled store | `redis_features.py status` with flags on, fresh prefix | exit 0, `status=OPERATIONAL`, `sampled_entity_keys=0`, Redis `7.4.9` |
| idempotent seed | service applies `harness-evt-1` twice (120.5, `ACC_HARNESS`) | first `APPLIED`, second `DUPLICATE`, read `FRESH`, `tx_count_total=1`, `velocity_count_1h=1`, `velocity_amount_1h=120.5`, `device_count=1`, `country_count=1`, `usable_for_scoring=false` |
| read | `redis_features.py read --org-id harness-org --entity-id ACC_HARNESS` | exit 0, `FRESH`, age 2.066 s, event lag 2.088 s, TTL 3597 s, schema `1`/observed `1`, `usable_for_scoring=false` |
| clear without confirmation | `redis_features.py clear --org-id harness-org` | refused, exit 1 |
| confirmed clear | `... clear --org-id harness-org --yes` | exit 0, 9 keys scanned/deleted via patterns `aegis:feat:harness-cli:harness-org:*:v1` and `...:idem:harness-org:*` |
| read after clear | `redis_features.py read ...` | `status=MISSING`, `usable_for_scoring=false` |
| final status | `redis_features.py status` | `OPERATIONAL`, 0 sampled, 0 fresh/stale/mismatch |

## 5. Targeted regression and static checks

| Check | Result |
| :--- | :--- |
| `pytest tests/test_event_outbox.py tests/test_event_producers.py tests/test_event_outbox_ingestion.py -q` | 31 passed in 102.79 s |
| `pytest tests/test_api_workflow_functions.py -q` | 1 passed in 29.05 s (includes `services.feature_store.status == "DISABLED"` in `/system/pipeline-health`) |
| Ruff on all changed/added Python files (`feature_store.py`, `producers.py`, `outbox.py`, `ingestion.py`, `system_health.py`, `scripts/redis_features.py`, `tests/test_redis_feature_store.py`, `harness/redis_features_phase3.py`, `config.py`) | clean |
| `py_compile` on changed/new Python modules | pass |

## 6. Acceptance mapping

1. **Feature keys per `(org, entity)` with TTL, atomic updates, versioned
   schema** - verified live: `aegis:feat:{org}:{entity}:v1` hash exists with
   `schema_version=1` and `0 < TTL <= REDIS_FEATURE_TTL_SECONDS`; 24 concurrent
   distinct events produced `tx_count_total=25`, `out_count_total=25`,
   `velocity_count_1h=25`, amounts `130.0` on both sender and receiver; fixture
   cleanup + bounded scan clear verified.
2. **Consumer applies transaction events to velocity/pass-through/device/geo
   features** - verified live: outbox consumer applied two emitted
   `transaction.ingested` events; read showed `velocity_count_1h=2`,
   `velocity_amount_1h=101.0`, `device_count=2`, receiver `inflow_count_1h=2`;
   feature test showed 1 h vs 24 h window split, 24 h pass-through `0.8` then
   `1.2` after a 2 h-old event, device novelty `true`/`false`, country/location
   switch counters.
3. **Feature freshness and lag exposed; stale state never silently used as
   fresh** - reads return explicit `FRESH`/`STALE`/`MISSING`/`SCHEMA_MISMATCH`/
   `UNAVAILABLE` with `freshness_age_seconds`, `event_lag_seconds`,
   `ttl_seconds`, `usable_for_scoring=false` unless fresh and reads flag on;
   aged key reported `STALE` with `usable_for_scoring=false` even with reads on;
   schema `999` reported `SCHEMA_MISMATCH` with empty features; health block and
   CLI status expose counts/max age/max lag and report `DEGRADED` with stale or
   mismatched keys. Online reads are **not** yet wired into the scoring path, so
   there is no stale-read path in scoring either.
4. **Idempotent by event id; replays do not double-count** - live duplicate
   event-id and envelope replays returned `DUPLICATE` and kept count/amount;
   consumer redelivery returned `duplicates=1` and counters stayed at 2 events /
   `101.0`; `rebuild_projection` replayed both events and counters stayed
   unchanged; deterministic producer id made repeated emission a no-op.
5. **Existing batch pipeline still produces identical scores on the same input**
   - test drives the real `AegisPipelineOrchestrator.run_account_investigation`
   on a fixed synthetic fixture with flags off and with all three Phase 3 flags
   on while Redis points at a closed port; the stable score/evidence payload is
   byte-identical (`composite_score`, risk level, layer scores, all evidence
   layers, explainability, intelligence-v2, threat-memory matches). Existing
   outbox/ingestion/producer/API workflow tests also pass unchanged.

## 7. Scope, limitations and rollback

- Single-host, standalone Redis 7.4.9 container on synthetic data; no Sentinel,
  Cluster, TLS/auth, persistence/restart drill, or production-volume/latency
  benchmark was run. This is not a production-readiness or throughput claim.
- Online features are a **shadow/diagnostic** projection: scoring still uses the
  batch-computed features, and `REDIS_FEATURES_READS_ENABLED=true` only marks
  fresh reads `usable_for_scoring=true`; cutover of scoring to online reads was
  not performed (per `MIGRATION_PLAN.md` §3 cutover is a later explicit step).
- Per-transaction streaming emission (`EVENT_OUTBOX_TRANSACTION_ENABLED`) is
  off by default and would multiply outbox rows on large CSV ingestion; it was
  exercised on small synthetic data only and was not benchmarked at 1.36M rows.
  Default CSV ingestion still emits bounded batch events.
- Redis idempotency markers expire after `REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS`
  (default 7 days); SQL `event_processed` is the durable outbox ledger. A full
  tenant rebuild older than the marker retention should clear the tenant's
  Redis namespace first (`scripts/redis_features.py clear --org-id <uuid> --yes`)
  and replay from the outbox, or extend the marker TTL.
- Velocity windows use processing-time Redis `TIME` scores against event
  timestamps: recent events count in 1 h/24 h windows, older events still
  increment cumulative totals and are exposed via `event_lag_seconds`.
- No database migration or schema change was introduced in Phase 3.
- Rollback: set `EVENT_OUTBOX_TRANSACTION_ENABLED=false`,
  `REDIS_FEATURES_ENABLED=false`, `REDIS_FEATURES_READS_ENABLED=false` (already
  the defaults) and optionally clear a tenant namespace with the bounded-scan
  CLI. Scoring already falls back to batch features because it never left them.
