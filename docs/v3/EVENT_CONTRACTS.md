# AEGIS v3 — Event Contracts (v1)

Status: **DESIGN** — schemas below are the contract to implement in Phase 1.
Transport: transactional outbox first; Kafka/Redpanda is an optional transport for
the same bytes. Delivery is at-least-once; consumers dedupe on `event_id`.

## Envelope

```json
{
  "event_id": "6f1c2a7e-5b0d-4f6a-9c2d-2f9a1b7e8c10",
  "event_type": "transaction.scored",
  "event_version": 1,
  "occurred_at": "2026-12-13T00:00:00.000000Z",
  "org_id": "cbfa3ad3-4f53-48b9-83ed-007189d07081",
  "aggregate_type": "account",
  "aggregate_id": "ACC_00042",
  "correlation_id": "req-7d1",
  "causation_id": "6f1c2a7e-5b0d-4f6a-9c2d-2f9a1b7e8c10",
  "producer": "aegis-api",
  "payload": {}
}
```

Rules enforced on construction and again on consumption:

1. `occurred_at` is timezone-aware and normalized to UTC.
2. `org_id`, `event_type`, `aggregate_id`, `producer` are non-empty.
3. `event_version >= 1`; unknown `(event_type, version)` pairs are dead-lettered.
4. `payload` is a JSON object; no secrets, tokens, raw PII, or file bytes.
5. `event_id` is stable across retries. A duplicate insert is a no-op.

## v1 event types

### `transaction.ingested`
- Aggregate: `account` (sender).
- Payload: `transaction_id`, `sender_account_id`, `receiver_account_id`,
  `amount`, `currency`, `occurred_at`, `source` (`csv|api|simulator`),
  `ingestion_job_id`.
- Producer: gateway ingestion.
- Consumer use: online velocity/pass-through features; Timescale/ClickHouse writes.

### `transaction.scored`
- Aggregate: `account`.
- Payload: `transaction_id`, `dataset`, `mode` (`realtime|batch`), `score`,
  `risk_band`, `model_name`, `model_version`, `scored_by` (user id, nullable),
  `top_factors` (bounded list).
- Producer: gateway ML routes.
- Consumer use: alerting, case auto-link (policy-gated), analytics.

### `alert.raised`
- Aggregate: `alert`.
- Payload: `alert_id`, `account_id`, `severity`, `risk_score`, `source`
  (`rule|model|graph|threat_memory`), `summary`.
- Consumer use: notification fan-out, case creation proposal.

### `case.opened`
- Aggregate: `case`.
- Payload: `case_id`, `case_number`, `account_ids`, `opened_by`, `priority`,
  `reason`.
- Consumer use: investigation state machine, audit indexing.

### `case.evidence.added`
- Aggregate: `case`.
- Payload: `case_id`, `evidence_id`, `kind`, `summary`, `verified` (bool),
  `source_event_ids`.
- Consumer use: timeline and dossier assembly.

### `investigation.state_changed`
- Aggregate: `investigation`.
- Payload: `investigation_id`, `case_id`, `from_state`, `to_state`, `actor`
  (`user:<id>` or `policy:<id>`), `reason`, `evidence_ids`.
- Consumer use: UI timeline, audit, stale-investigation alerts.

### `audit.event.appended`
- Aggregate: `audit_event`.
- Payload: `audit_event_id`, `action`, `entity_type`, `entity_id`, `outcome`,
  `actor_email`, `chain_seq`.
- Producer: audit service, only for org-scoped events.
- Consumer use: external anchor/WORM replication.

### `projection.rebuild.requested`
- Aggregate: `projection`.
- Payload: `projection` (`redis|timescale|clickhouse|neo4j`), `org_id`,
  `from`, `to`, `requested_by`.
- Consumer use: bounded, audited rebuild; idempotent.

## Compatibility

- Additive fields are allowed within a version; renames/removals bump the version.
- Consumers ignore unknown fields but reject unknown required semantics.
- A new version runs in parallel with the old one until the backfill and shadow
  read pass; the old version is retired only after the rollback window.

## Dead letter

```json
{
  "event_id": "…",
  "event_type": "…",
  "event_version": 1,
  "org_id": "…",
  "received_at": "…",
  "error": "Unknown event_version 2 for transaction.scored",
  "payload_sha256": "…"
}
```

Dead letters are queryable, tenant-scoped, and never auto-replayed. Replay is an
audited admin action that creates new attempts with the original `event_id`.
