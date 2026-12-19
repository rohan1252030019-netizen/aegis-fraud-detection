# AEGIS v3 - Neo4j Graph Model

Derived, disposable, tenant-scoped projection of authoritative SQL transactions.
Enabled only with `NEO4J_PROJECTION_ENABLED=true` (reads additionally require
`NEO4J_GRAPH_READS_ENABLED=true`). Default path remains the in-process NetworkX detector.

## Schema

- Unique `key` constraint per label (key = `{org_id}|{Label}|{quoted_id}`) and
  `org_id` indexes for `Account`, `Device`, `Beneficiary`, `Transaction`,
  `ProjectionCheckpoint`; composite `(org_id, occurred_ms)` index on Transaction.
- Nodes: `Account`, `Device`, `Beneficiary`, `Transaction`, `ProjectionCheckpoint`.
- Relationships: `(Account)-[:SENT]->(Transaction)-[:RECEIVED_BY]->(Account)`,
  `(Transaction)-[:TO_BENEFICIARY]->(Beneficiary)`,
  `(Account)-[:HAS_BENEFICIARY]->(Beneficiary)`,
  `(Account)-[:USES_DEVICE {device_id}]->(Device)`,
  `(Account)-[:TRANSFERRED_TO {transaction_id}]->(Account)`.

## Writes and queries

- `project_transaction_records` uses parameterized Cypher `MERGE` on natural keys
  (idempotent replay/backfill; no incrementing counters), updates checkpoint lag and
  supports `replace_existing=True` for corrections.
- Queries: `query_fan_in` (>=4 senders, <=2 receivers), `query_fan_out`,
  `query_account_degrees`, bounded `query_cycles` (2..5 hops, max per account),
  `query_findings`, `query_account_subgraph` (tenant-scoped, since/until windows).
- CLI `scripts/neo4j_graph.py status|backfill|findings|rebuild|correct|clear`
  (`clear` requires `--yes`, tenant-scoped). API graph read prefers Neo4j when enabled
  and falls back to SQL with `degraded=true` and exception type only.
- Audit actions: `GRAPH_PROJECTION_REBUILT`; corrective operations audited.

## Live verification (2026-12-18)

- Disposable `neo4j:5-community` container (heap 512m/pagecache 256m).
- `tests/test_neo4j_live_integration.py` **2 passed**: schema/constraints, idempotent
  projection, fan-in/fan-out/cycles/subgraph, tenant isolation, envelope/outbox hook,
  backfill/correction/rebuild/clear on SQLite source.
- Full pipeline live run projected the transaction and served Neo4j subgraph read.
- Failure drill: Neo4j stopped -> `status=UNAVAILABLE`; API graph read returned
  SQL fallback with `degraded=true`; outbox row PENDING/0 processed; restart + retry
  -> PUBLISHED, graph API `source=neo4j`, backfill rebuilt all SQL transactions;
  reconciliation OK.
- Evidence: `docs/v3/evidence/logs-2026-12-18/live-neo4j-integration.log`,
  `2026-12-18-live-pipeline-verification.json`, `2026-12-18-live-failure-drills.json`.
