# AEGIS v3 - Streaming Pipeline and Unified Ingestion

## Endpoints

Service-to-service writes require the headers `X-AEGIS-Service-Id` and
`X-AEGIS-Service-Secret` (secret shown once with `aegis_sk_` prefix) and the
`ingest:write` scope. Tenant identity is bound to the service client; a payload
carrying a different `org_id` is rejected to `event_dead_letter` with a SHA-256
only (never raw payload).

- `POST /api/v1/stream/transactions` - transaction batch (`transactions`, `source`).
- `POST /api/v1/ingest/events` - generic event records (allowed registry types/versions).
- `POST /api/v1/ingest/batch` - event records batch alias.
- `GET /api/v1/ingest/status` - tenant outbox counts/dead-letter count/registry (JWT).
- `GET /api/v1/ingest/dead-letters` - sanitized dead letters (JWT, no payloads).

Accepted transaction records now persist the authoritative `transactions` row and
update/create sender/receiver `accounts` aggregates **and** enqueue the validated
`transaction.ingested` envelope in one database transaction. Duplicate transaction
IDs or deterministic event IDs are rejected idempotently with `duplicates` counts.

## Simulator

`SIMULATOR_ENABLED=true` + `UNIFIED_INGESTION_ENABLED=true` enables durable runs:
`POST /api/v1/simulator/runs` (modes `historical|accelerated|synthetic|continuous`),
`GET /api/v1/simulator/runs`, `GET /api/v1/simulator/runs/{id}`,
`POST /api/v1/simulator/runs/{id}/tick|pause|resume|stop|controls`.
A run keeps cursor/emitted_events; failures persist only the exception class and keep
the cursor for explicit resume. All simulator data is synthetic and labelled.
Celery task `aegis.tick_simulators` advances active runs when scheduler flags are on.
The UI is at `/simulator`.

## Outbox consumer and projections

`consume_outbox` claims `PENDING` rows with lease/`FOR UPDATE SKIP LOCKED` (PostgreSQL)
or atomic SQLite claim, applies idempotently by event id, and marks `PUBLISHED`.
Transient projection failures roll back the apply transaction and schedule retry with
bounded backoff; exhausted retries land in `event_dead_letter`.

Projection switch order/behaviour:

1. Redis feature store (if `REDIS_FEATURES_ENABLED`).
2. Neo4j graph projection (if `NEO4J_PROJECTION_ENABLED`).
3. ClickHouse analytics (if `CLICKHOUSE_ENABLED`).
4. Mule monitoring evidence/state (if `MULE_MONITORING_ENABLED`).
5. Continuous ML fast path (if `CONTINUOUS_ML_ENABLED`); transient ML outage is recorded
   as `UNAVAILABLE` decision and does **not** dead-letter the transaction.
6. Optional Kafka sink (if `KAFKA_ENABLED`); publisher failures propagate for retry and
   the outbox remains authoritative.

## Operational notes

- Delivery semantics: at-least-once + idempotent apply; exactly-once is not claimed.
- Checkpoint/rebuild CLIs: `scripts/redis_features.py`, `scripts/neo4j_graph.py`,
  `scripts/clickhouse_analytics.py`, `scripts/reconcile_v3.py`.
- Live verification: `scripts/verify_v3_live_pipeline.py`, `scripts/verify_v3_live_failures.py`,
  `scripts/verify_v3_live_ml_outage.py`; evidence under `docs/v3/evidence/2026-12-18-*`.
