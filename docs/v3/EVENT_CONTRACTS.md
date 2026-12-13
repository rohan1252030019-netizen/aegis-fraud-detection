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

## Batch producers (Phase 1b)

Ingestion and batch scoring emit **aggregate** events, not one event per row. The
local ledger holds 1.36M transactions; at the measured ~6 ms per outbox write,
one event per row would cost about 2.3 hours of pure event overhead per full
re-ingest. Events are therefore proportional to committed batches, with a hard
per-job cap.

### `ingestion.batch.persisted`
- Aggregate: `ingestion_job` (the job id).
- Payload: `job_id`, `batch_index`, `rows_inserted`,
  `rows_skipped_existing`, `rows_skipped_duplicate_in_file`, `rows_truncated`,
  `batch_size`, `source` (`csv_stream|dataframe`), `actor_id`, `filename`.
- `event_id` = UUIDv5 of `(org_id, job_id, batch_index)`, so a producer retry or a
  replayed job inserts nothing new.
- Producer: `persist_transactions` when `EVENT_OUTBOX_INGESTION_ENABLED` is on,
  in the same transaction as the rows it describes.
- Consumer use: batch-level progress, per-tenant throughput, Timescale/ClickHouse
  bulk writes keyed by `(job_id, batch_index)`.

### `ingestion.job.completed`
- Aggregate: `ingestion_job`.
- Payload: `job_id`, `transactions_inserted`, `transactions_skipped_existing`,
  `transactions_skipped_duplicate_in_file`, `transactions_truncated`,
  `accounts_created`, `accounts_updated`, `accounts_analyzed`, `analysis_errors`,
  `batches_total`, `events_emitted`, `events_suppressed`, `source`, `actor_id`,
  `quality_grade`, `filename`.
- Exactly one per job; `event_id` is derived from `(org_id, job_id)`, so a retried
  job reuses the same row. Written in the same transaction as the
  `DATA_INGESTION` audit entry when an actor is present.
- `events_suppressed > 0` is the signal that the cap was reached: the summary
  still carries the true `batches_total` and row totals.

### `scoring.event.persisted`
- Aggregate: `ml_scored_event` (the persisted row id).
- Payload: `scored_event_id`, `dataset`, `mode`, `score`, `risk_band`,
  `model_name`, `model_version`, `flagged`, `threshold`, `actor_id`.
- Producer: realtime `/score`. On the auto-case path it shares the transaction
  with the score row and the case; otherwise it shares the background
  persistence transaction. Either way an event exists only if the row committed.
- `event_id` = UUIDv5 of `(org_id, scored_event_id)`.

### `scoring.batch.completed`
- Aggregate: `scoring_batch` (the upload's SHA-256).
- Payload: `batch_key`, `dataset`, `row_count`, `flagged_count`, `model_name`,
  `model_version`, `threshold`, `actor_id`.
- One event per batch upload, emitted with the persisted flagged events. A
  byte-identical retry maps to the same `event_id` and is dropped.

### Deduplication rule for natural keys

Batch and completion events use deterministic ids, so the deduplication rule is
**first writer wins**: a retried or re-run job reuses the same `event_id`, the
insert is a no-op, and the event recorded for that key keeps the counts from the
attempt whose transaction committed first. That is intentional — after a
mid-job failure the rows from committed batches are already in the ledger, so the
original batch counts remain accurate, while the retry reports its own work as
`rows_skipped_existing` in a fresh job's events.

### Status of the per-row types

`transaction.ingested` and `transaction.scored` remain registered for the
row-level path (API single-transaction ingest, streaming). The batch producers
above deliberately do **not** emit them, and `ingestion.batch.persisted` carries
counts only — no transaction contents, no PII.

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
