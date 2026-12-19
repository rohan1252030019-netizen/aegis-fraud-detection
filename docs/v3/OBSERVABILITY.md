# AEGIS v3 — Observability

Status: **IMPLEMENTED for the event plane and optional v3 stores (Phase 9
metrics unit-tested); live multi-service scraping/dashboards unverified.**
The event plane exposes a tenant-scoped, counts-only health block on
`/system/pipeline-health` and global Prometheus gauges on `/metrics`. Live
Prometheus/Grafana stack scraping of the optional stores has not been run in
this session (Docker unavailable).

## 1. Principle

Every new component must be able to answer three questions without reading logs:
**Is it running? Is it keeping up? Is its data fresh?** A component that cannot
answer all three is reported as `unavailable`, never silently omitted.

## 2. Health model

Three states, exposed by `/health` and each subsystem probe:

| State | Meaning | UI |
| :--- | :--- | :--- |
| `ok` | Dependency reachable, lag within SLO | green |
| `degraded` | Reachable but lag/staleness above threshold, or fallback in use | amber + reason |
| `unavailable` | Not reachable or not configured | grey + reason, endpoints 503 where data is required |

The existing `/health` and queue diagnostics *(existing)* are extended with
per-store probes. Absence of a flag yields `unavailable: not configured`, which
is honest and expected on the `core` profile.

## 3. Required metrics

### Ingestion and scoring *(existing + v3)*
- `aegis_ingest_rows_total{source}` — CSV/API/simulator rows accepted.
- `aegis_ingest_errors_total{reason}` — parse/schema rejections (the 422 path).
- `aegis_score_latency_ms{mode}` — p50/p95 histogram for `realtime|batch`.
- `aegis_score_errors_total{model}`.

### Event plane *(existing + v3)*
- `/api/v1/system/pipeline-health` → `services.event_outbox` *(existing)*:
  - `status`: `OPERATIONAL`, `DEGRADED` (any dead letter, or the oldest pending
    event is older than 300 s) or `UNAVAILABLE` (the stats query itself failed —
    the block carries `reason` and never fabricated zeros).
  - `counts{pending,processing,published,DEAD_LETTER}` and the flat
    `pending`, `processing`, `published`, `failed`, `dead_letter` gauges.
    `failed` is **live retry pressure**: pending rows with `attempts > 0` and a
    recorded error, not a historical failure total.
  - `attempts_total`, `retry_attempts`, `oldest_pending_age_seconds`,
    `oldest_processing_age_seconds` (a stuck claim), and
    `processing_latency_ms{samples,avg,max}` computed from claim→publish.
  - `consumer_enabled`, `poll_interval_seconds`, `batch_size`,
    `delivery_semantics` (`at-least-once; idempotent apply per event id`).
- The block is tenant-scoped to the caller's `org_id` and contains **counts and
  ages only** — no event payload, actor, account or error text.
- **Verified over HTTP** on 2026-12-15 with a real uvicorn app and the live
  outbox: `OPERATIONAL` with pending events, `DEGRADED` when a pending row aged
  past 300 s, `UNAVAILABLE` with `reason="OperationalError"` while the table was
  removed, and `OPERATIONAL` again after restore. Tenant tokens saw 3 vs 1
  pending rows rather than the global 4; the response did not contain the actor,
  payload value, payload key or raw SQL. Evidence:
  `docs/v3/evidence/2026-12-15-live-broker.md`.
- `aegis_outbox_backlog` and `aegis_outbox_oldest_age_seconds` can be derived
  from the two fields above; the Phase 9 `/metrics` endpoint now exposes the
  following gauges computed on every scrape from live SQL/status reads (zeros
  or `available=0` when a store is disabled/unavailable, never stale values):
  - `aegis_event_ingest_rate_per_minute` (outbox rows created in last 60 s)
  - `aegis_event_outbox_pending`, `aegis_event_outbox_failed`,
    `aegis_event_outbox_dead_letter`
  - `aegis_event_consumer_lag_seconds` (oldest pending event age)
  - `aegis_event_error_rate` ((retrying + dead-letter) / total outbox rows)
  - `aegis_feature_store_available`, `aegis_feature_store_fresh_entities`,
    `aegis_feature_store_stale_entities`,
    `aegis_feature_store_max_freshness_age_seconds`,
    `aegis_feature_store_max_event_lag_seconds`
  - `aegis_neo4j_available`, `aegis_neo4j_projection_lag_seconds`,
    `aegis_neo4j_projected_transactions`
  - `aegis_clickhouse_available`
  Unit/HTTP tests: `tests/test_phase9_metrics.py` (2 passed, SQLite + fake
  optional-store status). Live Prometheus/Grafana stack scraping remains
  unverified because Docker daemon was unavailable; the tenant-scoped HTTP block
  remains the detailed contract.

### State and features *(v3)*
- `aegis_feature_freshness_seconds{entity_type}`.
- `aegis_feature_miss_total{reason}`.
- `aegis_investigation_state_total{state}` and
  `aegis_investigation_stale_total` (open beyond policy window).
- `aegis_projection_lag_seconds{projection}` for Redis/Timescale/ClickHouse/Neo4j.

### Audit *(existing)*
- `aegis_audit_events_total{action,outcome}`.
- `aegis_audit_chain_verify_seconds` and `aegis_audit_chain_valid` gauge.
- `aegis_audit_checkpoint_total{signed}` — `signed=false` when no Ed25519 key is
  configured, matching the honest checkpoint behaviour of the audit fixes.

### System *(existing)*
- Request latency/error by route, active jobs, queue depth, ML service
  reachability and `attempt` count from the fail-fast client.

## 4. Logs and traces

- Structured JSON logs with `org_id`, `request_id`, `job_id`, `event_id` where
  applicable *(existing structured logging; correlation of `event_id` is v3)*.
- PII masked with `AEGIS_PII_MASK_SALT` *(existing)*; unset salt logs a warning
  and uses a per-process random salt.
- No secrets, JWT values, raw account numbers, or full CSV rows in logs.
- OpenTelemetry traces are optional; when no collector is configured the
  exporter is a no-op and the UI does not claim tracing is active.

## 5. Dashboards (minimum viable)

1. **Ingest:** rows/s, rejects, 422 rate, last upload age.
2. **Scoring:** latency quantiles, error rate, model version in use.
3. **Event plane:** outbox backlog and age, consumer lag, dead letters.
4. **Investigation:** open by state, stale count, time-to-triage.
5. **Audit:** chain validity, checkpoint age, signed vs unsigned count.

## 6. Alert thresholds (starting points, not SLO commitments)

| Alert | Threshold | Rationale |
| :--- | :--- | :--- |
| Outbox backlog age | > 5 min | State is visibly behind real time |
| Consumer lag | > 10k events for 10 min | Backpressure or stuck consumer |
| Dead letter rate | > 0 for 5 min | Poison message needs a human |
| Feature freshness | > 2× expected window | Scoring on stale data |
| Chain invalid | any | Integrity incident |
| ML service down | 3 consecutive failures | Degraded scoring |
| Audit checkpoint age | > policy window | Anchoring has stopped |

Thresholds are configuration, documented, and never presented as regulatory
requirements.

## 7. Acceptance for VERIFIED

- [x] Metrics listed above exist and are exercised by an integration test:
  `tests/test_event_outbox_lifecycle.py` checks every `outbox_stats` field and
  `tests/test_api_workflow_functions.py` drives `/system/pipeline-health` and
  asserts the `event_outbox` shape, status and delivery semantics.
- [x] A killed consumer shows `unavailable`/`degraded` with a reason, not zeros.
  The consumer-side recovery is tested (stale `PROCESSING` is reclaimed,
  `stopped_early` releases claims). The HTTP mapping was exercised end to end on
  2026-12-15 against a real uvicorn app and live outbox: `OPERATIONAL`,
  `DEGRADED` (pending row aged past 300 s), `UNAVAILABLE` after the table was
  removed (`reason="OperationalError"`), recovery to `OPERATIONAL`, tenant-scoped
  counts and no payload/actor leakage (6/6 checks). Evidence:
  `docs/v3/evidence/2026-12-15-live-broker.md` and
  `2026-12-15-live-broker-health.json`.
- [x] Dead-letter injection produces a metric and an alert-visible row: retry
  exhaustion writes `event_dead_letter`, sets the row `DEAD_LETTER` and
  `outbox_stats` reports `dead_letter > 0`, which maps to `DEGRADED`.
- [x] Backlog/replay test shows lag rising and then recovering:
  `test_consumer_publishes_idempotently_and_reports_metrics` and the redelivery
  test in `test_event_outbox_lifecycle.py`.
- [x] Evidence run captured under `docs/v3/evidence/` with timestamps:
  `event_outbox_benchmark.{md,json}` includes lifecycle producer cost and a
  consumer drain; `evidence/README.md` indexes it.

