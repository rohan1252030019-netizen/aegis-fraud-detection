# AEGIS v3 - Redis Online Feature Engine

## Scope and storage

`apps/api/app/services/feature_store.py` maintains a disposable derived projection of
`transaction.ingested` events keyed by tenant/entity:
`aegis:feat:{org_id}:{entity_id}:v2` (schema version 2). The SQL `transactions`
table remains authoritative. The store is flag-gated (`REDIS_FEATURES_ENABLED`,
`REDIS_FEATURES_READS_ENABLED`, both default `false`).

One atomic Lua script per event checks an event-id idempotency marker, prunes window
sorted sets, updates sender and receiver hashes, updates first/last event bounds,
computes all rolling windows, updates novelty sets (devices, countries, channels, IPs,
counterparties) and refreshes TTLs.

## Rolling windows and features

Windows are materialised for both entities: `1m`, `5m`, `15m`, `1h`, `6h`, `24h`,
`7d`, `30d`. For each window:

- `velocity_count/amount`, `outflow_count/amount`, `inflow_count/amount`
- `velocity_avg_amount`, `velocity_max_amount`, `velocity_std_amount`
  (same for `inflow_*` and `outflow_*`)
- `passthrough_ratio` = outflow amount / inflow amount (0 when no inflow)

Plus totals (`tx_count_total`, `tx_amount_total`, `out_count_total`, `in_out_total`,
`unique_counterparties_total`), novelty counts/flags (`device_count`, `country_count`,
`channel_count`, `ip_count`, `is_new_*`, `geo_changed`, switch counters),
out-of-order-safe `last_event_at`/`previous_event_at`/`first_event_at`,
`inactivity_gap_seconds`, `is_reactivated` (gap >= 24 h), and `feature_completeness`
(ratio of core fields present in the hash). Reads report explicit
`FRESH|STALE|MISSING|SCHEMA_MISMATCH|UNAVAILABLE`, `freshness_age_seconds`,
`event_lag_seconds`, `ttl_seconds`, and `usable_for_scoring` only when fresh and reads
enabled.

## Online/offline parity

`compute_offline_entity_features(db, org_id, entity_id, as_of=...)` computes the same
aggregates directly from SQL `transactions` (timestamps, amounts, metadata_json).
`compare_online_offline_features(...)` compares 139 fields with a tolerance (default
0.001), returning `MATCH`, `MISMATCH`, or an explicit online status with a bounded
mismatch list. CLI: `python scripts/redis_features.py parity --org-id <uuid> --entity-id <id>`
(requires `--database-url` or `DATABASE_URL`).

Scoring is **not** cut over to online reads; parity is diagnostic/shadow verification.

## Live verification (2026-12-18)

- `tests/test_redis_feature_store.py`: **15 passed** against disposable `redis:7-alpine`
  7.4.9 (including live multi-window counts/stats/reactivation/offline parity
  `status=MATCH, mismatch_count=0`; key namespace/TTL/concurrency/idempotency/freshness/
  schema mismatch/tenant isolation/bounded clear/consumer replay).
- Full pipeline live run: online `FRESH`, `tx_count_total=1`, schema `2`, completeness
  `0.9852`, offline parity `MATCH` across 139 fields.
- Failure drill: Redis outage -> feature status `UNAVAILABLE`, outbox row PENDING/0
  processed; restart + replay -> `FRESH`, outbox PUBLISHED, reconciliation OK.
- Evidence: `docs/v3/evidence/logs-2026-12-18/live-redis-feature-store.log`,
  `2026-12-18-live-pipeline-verification.json`, `2026-12-18-live-failure-drills.json`.
