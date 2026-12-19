# AEGIS v3 - ClickHouse Analytics Projection

Optional, flag-gated analytical projection (`CLICKHOUSE_ENABLED`,
`CLICKHOUSE_READS_ENABLED`, both default `false`). Uses the ClickHouse HTTP interface
via `httpx`; no ClickHouse Python package is required in the lightweight profile.

## Tables and pipeline

- `aegis_events` (`ReplacingMergeTree(ingested_at)`, ordered by
  `(org_id, event_type, occurred_at, event_id)`) with full validated envelope JSON.
- `aegis_scores` (`ReplacingMergeTree`, ordered by `(org_id, dataset, occurred_at, score_id)`)
  derived from `scoring.event.persisted` / `transaction.scored` envelopes.
- Idempotent inserts: event/score IDs are filtered before each insert; reads use `FINAL`.
- Backfill: `scripts/clickhouse_analytics.py --status|--schema|--backfill --org-id <uuid>`
  scans SQL outbox keyset pages `(occurred_at, event_id)` and is idempotent.
- Endpoints: `GET /api/v1/analytics/events/daily`, `/analytics/scores/summary`,
  `/analytics/alert-funnel`; explicit 503 with reason when disabled/unavailable/reads off.
- Health block `services.clickhouse`; Prometheus gauge `aegis_clickhouse_available`.

## Live verification (2026-12-18)

- Pulled and ran `clickhouse/clickhouse-server:24.8` on disposable loopback port.
- `tests/test_clickhouse_live_integration.py` **1 passed**: real DDL/schema, status
  OPERATIONAL, idempotent direct projection + score derivation, backfill
  4 rows/2 pages, replay skip 4, daily/score/funnel parity, tenant reconciliation OK,
  reads-disabled fail-closed.
- Full failure drill: ClickHouse stopped -> status UNAVAILABLE; outbox row PENDING
  (0 processed); restart + schema + retry -> PUBLISHED; live backfill scanned 32 outbox
  events, inserted 27, skipped 5 existing; reconciliation across SQL/ClickHouse/Neo4j/Redis
  returned OK (32 projected event ids, 0 mismatches).
- Evidence: `docs/v3/evidence/logs-2026-12-18/live-clickhouse-integration.log`,
  `2026-12-18-live-failure-drills.json`.
- Remaining scope: broader analytical endpoints beyond the three implemented; live
  production-volume tuning not tested.
