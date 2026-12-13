# AEGIS v3 — Observability

Status: **DESIGN + current-state inventory**. Metrics marked *(existing)* are
emitted today; *(v3)* are required before the corresponding phase can be called
VERIFIED.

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

### Event plane *(v3)*
- `aegis_outbox_backlog` (gauge) and `aegis_outbox_oldest_age_seconds`.
- `aegis_consumer_lag{consumer,partition}`.
- `aegis_dead_letter_total{event_type,reason}`.
- `aegis_event_duplicate_total{consumer}` — proves idempotency is exercised.
- `aegis_event_processing_ms{event_type}` histogram.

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

- [ ] Metrics listed above exist and are exercised by an integration test.
- [ ] A killed consumer shows `unavailable`/`degraded` with a reason, not zeros.
- [ ] Dead-letter injection produces a metric and an alert-visible row.
- [ ] Backlog/replay test shows lag rising and then recovering.
- [ ] Evidence run captured under `docs/v3/evidence/` with timestamps.
