# AEGIS v3 - Disaster Recovery and Failure Drills

Authoritative state is PostgreSQL (`transactions`, accounts, outbox, monitoring state,
investigations, audit chain). Redis features, Neo4j graph, ClickHouse analytics and Kafka
sink are derived/optional; TimescaleDB is shadow-only.

## Recovery commands

| Store | Inspection/rebuild |
| :--- | :--- |
| Outbox | `consume_outbox` retries with backoff; `rebuild_projection` replays SQL outbox; dead letters retained and never auto-replayed |
| Redis features | `scripts/redis_features.py status|read|parity|clear --yes`; replay published transaction events or clear+replay tenant namespace |
| Neo4j graph | `scripts/neo4j_graph.py status|backfill|findings|rebuild|correct|clear --yes`; tenant-scoped rebuild from SQL |
| ClickHouse | `scripts/clickhouse_analytics.py --status|--schema|--backfill --org-id ...`; event-id dedupe makes replay safe |
| Reconciliation | `scripts/reconcile_v3.py --org-id <uuid>`; explicit `OK|MISMATCH|INCOMPLETE|ERROR` per store |

## Live failure drills (2026-12-18, disposable services)

Evidence: `docs/v3/evidence/2026-12-18-live-failure-drills.json`,
`2026-12-18-live-ml-outage.json`, `2026-12-18-live-restart-recovery.json`.

1. **Redis down:** feature health `UNAVAILABLE`; ingested event outbox `PENDING` 1 attempt,
   0 processed rows, 0 dead letters; restart + retry -> `PUBLISHED`, Redis `FRESH`; replay of
   published SQL events rebuilt tenant features.
2. **Neo4j down:** graph status `UNAVAILABLE`; API graph subgraph returned HTTP 200
   `source=sql, degraded=true`; outbox row `PENDING` 1 attempt, 0 processed (Redis had
   applied before failure; idempotent retry handles duplicate); restart + retry -> `PUBLISHED`,
   graph API `source=neo4j`; backfill rebuilt all SQL transactions.
3. **ClickHouse down:** status `UNAVAILABLE`; outbox row `PENDING`/0 processed; restart +
   schema + retry -> `PUBLISHED`; live backfill scanned 32, inserted 27, skipped 5;
   reconciliation across SQL/ClickHouse/Neo4j/Redis = `OK`, 0 mismatches.
4. **ML service down:** transaction still `PUBLISHED`; continuous ML decision recorded
   `UNAVAILABLE` with `MLServiceUnavailableError`, 0 dead letters; ML restart -> next event
   decision `SCORED`, score 1.0, flagged true, alert created.
5. **Reconciliation mismatch + rebuild:** clearing Redis tenant namespace (52 keys) produced
   `MISMATCH` (`entity_key_count_mismatch`, delta 8); replaying 4 published SQL transaction
   events -> `OK` across Neo4j/feature store.
6. **API restart recovery:** API process stopped/restarted (PID 3004 -> 6460); health ready,
   login 200, live snapshot 200 enabled with 50 events, risk-history timeline persisted (1).

## Residual DR limits

- Redis persistence/restart with AOF/RDB (current disposable drill used a fresh ephemeral
  Redis and rebuilt from SQL outbox; production must configure persistence/volume and RPO/RTO).
- Managed PostgreSQL backup/restore and external WORM/S3 Object Lock were not available;
  verify with `scripts/backup_restore.py` / `scripts/verify_disaster_recovery.py` in staging.
