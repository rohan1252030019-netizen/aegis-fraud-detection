# AEGIS v3 - API Reference (v3 additions and key surfaces)

All routes are under `API_V1_PREFIX` (`/api/v1`). JWT bearer auth is required unless noted.
Tenant is derived from the authenticated user/service client, never from request bodies.
Errors use FastAPI `detail`; the UI renders structured details with `formatApiDetail`.

## Authentication and service clients

| Method | Path | Notes |
| :--- | :--- | :--- |
| POST | `/auth/login` | OAuth2 password form (`username` = email, `password`); returns bearer tokens |
| GET | `/auth/me` | Current identity/tenant |
| GET/POST | `/service-clients` | Admin list/create; secret returned once on create, never listed |
| POST | `/service-clients/{id}/rotate` | Rotate secret (one-time reveal), audited |
| POST | `/service-clients/{id}/revoke` | Revoke client, audited |

Service writes use `X-AEGIS-Service-Id` / `X-AEGIS-Service-Secret`; missing/invalid -> 401,
insufficient scope -> 403, rate limit -> 429.

## Unified ingestion

| Method | Path | Auth | Notes |
| :--- | :--- | :--- | :--- |
| POST | `/stream/transactions` | Service `ingest:write` | Validates, persists Transaction + Account activity + `transaction.ingested` outbox row in one tx; idempotent duplicates |
| POST | `/ingest/events` | Service `ingest:write` | Generic registry-validated event records |
| POST | `/ingest/batch` | Service `ingest:write` | Batch alias |
| GET | `/ingest/status` | JWT | Tenant outbox counts/dead-letter count/registry |
| GET | `/ingest/dead-letters` | JWT | Sanitized dead letters (SHA-256, error; no raw payload) |

## Accounts, risk history, transactions

| Method | Path | Notes |
| :--- | :--- | :--- |
| GET | `/accounts` | Tenant-scoped paginated/filterable accounts |
| GET | `/accounts/{account_id}` | Account detail |
| GET | `/accounts/{account_id}/risk-history` | Persisted investigation risk timeline + alerts + recent transactions + monitoring state/evidence (payload stripped) + continuous ML decisions |
| GET | `/transactions` | Tenant-scoped ledger |
| POST | `/upload/validate`, `/upload` | CSV/JSON ingestion with validation and async job support |

## ML inference and continuous ML

| Method | Path | Notes |
| :--- | :--- | :--- |
| POST | `/ml/score` | Real-time/replay/post-hoc scoring via ML service; persisted `MlScoredEvent`; rate-limited |
| POST | `/ml/score-batch` | Batch CSV scoring |
| GET | `/ml/models`, `/ml/alerts`, `/ml/clusters` | Models/alerts/clusters |
| GET | `/ml/continuous/status` | Continuous ML counts/thresholds/notice |
| GET | `/ml/continuous/decisions` | Tenant decisions (sanitized) |

## Mule monitoring

| Method | Path | Notes |
| :--- | :--- | :--- |
| GET | `/monitoring/status` | State counts/leases |
| GET | `/monitoring/entities` | List with state/type/limit filters |
| GET | `/monitoring/entities/{entity_type}/{entity_id}` | State, linked case, evidence timeline |
| GET | `/monitoring/evidence/recent` | Recent tenant evidence |
| POST | `/monitoring/entities/{entity_type}/{entity_id}/evidence` | Append analyst evidence (idempotent, audited) |
| POST | `/monitoring/entities/{entity_type}/{entity_id}/transition` | Explicit reversible state transition (409 invalid) |
| POST | `/monitoring/entities/{entity_type}/{entity_id}/assess` | Admin policy assessment (indicators only) |
| POST | `/monitoring/entities/{entity_type}/{entity_id}/link-case` | Link existing case |

## Simulator

| Method | Path | Notes |
| :--- | :--- | :--- |
| GET | `/simulator/status` | Enabled/scheduler/backpressure/modes/notice |
| POST | `/simulator/runs` | Start durable run (`name`, `mode`, `tps`, `speed`, `batch_size`, `total_events`, optional fixture) |
| GET | `/simulator/runs`, `/simulator/runs/{run_id}` | Tenant-scoped runs/checkpoint status |
| POST | `/simulator/runs/{run_id}/tick` | Emit one bounded batch (502 with FAILED state preserved) |
| POST | `/simulator/runs/{run_id}/pause|resume|stop` | Explicit transitions, audited |
| POST | `/simulator/runs/{run_id}/controls` | Update tps/speed/batch_size (409 terminal) |

## Live monitoring

| Method | Path | Notes |
| :--- | :--- | :--- |
| GET | `/live/snapshot` | Explicit `DISABLED` snapshot when flag off; otherwise tenant-scoped outbox lag/counts, monitoring state, recent whitelisted event summaries and evidence |
| GET | `/live/entities/{entity_id}/timeline` | 503 when disabled; exact entity lookup across events/evidence |
| GET | `/live/stream` | Bounded SSE (`snapshot`, sanitized `error` with exception type only, `end`); bearer header auth |

## Analytics (ClickHouse, flag-gated)

`GET /analytics/events/daily`, `GET /analytics/scores/summary`, `GET /analytics/alert-funnel`:
503 with explicit reason when ClickHouse/reads disabled or unavailable.

## System health and observability

- `GET /system/pipeline-health` - tenant-scoped counts/status for outbox, Kafka, feature
  store, Neo4j, ClickHouse, audit, jobs, models.
- `GET /system/feature-store/entities/{entity_id}` - diagnostic online feature read with
  freshness; 503 unavailable.
- `GET /metrics` - Prometheus HTTP/outbox/ingest-rate/consumer-lag/error-rate/
  feature-freshness/Neo4j-projection-lag/ClickHouse/Neo4j availability gauges.
- `GET /health`, `/health/live`, `/health/startup`, `/health/ready`.
