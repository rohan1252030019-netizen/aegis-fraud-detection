# AEGIS v3 — Event Contracts (v1)

Status: **IMPLEMENTED (Phase 1 + 1b)** — the envelope, registry and producers
documented here are in the code behind flags. Kafka/Redpanda remains a design
option, not a verified transport.
Transport: transactional outbox first; Kafka/Redpanda is an optional transport for
the same bytes. Delivery is at-least-once; consumers dedupe on `event_id`.
Exactly-once delivery is not claimed anywhere.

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
  (`rule|model|graph|threat_memory|ingestion|...`), `summary`, `alert_type`,
  `actor_id` (`system` when no human triggered it).
- `event_id` = UUIDv5 of `(org, alert, audit_event_id or alert_id)`.
- Producer: ingestion pipeline, XRPL ingestor, ML case path — in the transaction
  that persists the alert.
- Consumer use: notification fan-out, case creation proposal.

### `alert.acknowledged` / `alert.resolved` / `alert.dismissed`
- Aggregate: `alert`.
- Payload: `alert_id`, `from_status`, `to_status`, `actor_id`, `reason`,
  `severity`.
- Producer: `PATCH /api/v1/alerts/{alert_id}` through
  `app/services/alert_lifecycle.py`, which writes the state change, exactly one
  `ALERT_*` audit entry and this event in **one** transaction. There is no other
  write path for these transitions.
- `event_id` is keyed on the audit-row id, so ack → resolve on the same alert
  yields three distinct ids while a replay of one audit row inserts nothing.
- Consumer use: triage timers, notification acknowledgement, analytics.

### `alert.risk_updated`
- Aggregate: `alert`.
- Payload: `alert_id`, `previous_risk_score`, `risk_score`,
  `previous_risk_level`, `risk_level`, `actor_id`.
- Emitted only when the analyst re-assessment actually changes the score or
  level. Alerts have no status-history table, so the audit row id is the
  discriminator (falling back to the observed score transition).
- Consumer use: risk trend, escalation policy, analyst-feedback features.

### `case.opened`
- Aggregate: `case`.
- Payload: `case_id`, `case_number`, `account_ids`, `opened_by`, `priority`,
  `reason`, `status`, `source`.
- Producer: ML case service (event and cluster paths), ingestion, XRPL — in the
  creating transaction, with the audit entry that records the creation.
- Consumer use: investigation state machine, audit indexing.

### `case.assigned`
- Payload: `case_id`, `case_number`, `assigned_to`, `previous_assignee`,
  `actor_id`. Only emitted when the assignee changes.

### `case.status_changed`
- Payload: `case_id`, `case_number`, `from_status`, `to_status`, `actor_id`.
- Emitted for every real status change, including the close leg of a reopen.

### `case.reopened`
- Payload: same as `case.status_changed`. Emitted in addition to
  `case.status_changed` when a `CLOSED` case moves to any open status.

### `case.decision_recorded`
- Payload: `case_id`, `case_number`, `decision`
  (`TRUE_POSITIVE|FALSE_POSITIVE`), `from_status`, `to_status`, `account_id`,
  `actor_id`.
- Producer: the feedback route, which writes the decision, the case status, the
  `CASE_DECISION` audit entry and the events in one commit; the Threat Memory
  write happens after that commit.

### `case.evidence.added`
- Aggregate: `case`.
- Payload: `case_id`, `evidence_id`, `kind`, `summary`, `verified` (bool),
  `source_event_ids`.
- **Not yet produced.** Registered design only; the case update path currently
  appends evidence without a dedicated event.

### `investigation.requested`
- Aggregate: `investigation_job` (the job id).
- Payload: `job_id`, `case_id`, `account_id`, `execution_backend`,
  `requested_by`, `idempotency_key`.
- Producer: `create_job_with_outbox` in the transaction that inserts the job.

### `investigation.started`
- Payload: `job_id`, `case_id`, `account_id`, `execution_backend`, `attempt`,
  `worker_id`. Emitted when `claim_job_lease` wins the conditional UPDATE.

### `investigation.completed`
- Payload: `job_id`, `case_id`, `account_id`, `execution_backend`, `attempt`,
  `elapsed_ms`. Emitted by `finalize_job_with_lease` when the lease token still
  matches.

### `investigation.failed`
- Payload: `job_id`, `case_id`, `account_id`, `execution_backend`, `attempt`,
  `failure_type`, `dead_lettered`.
- One event per failed attempt: a retry that later dead-letters produces two
  distinct events (`failed:1` and `failed:2`), which is the retry history, not a
  duplicate.

### `investigation.cancelled`
- Payload: `job_id`, `case_id`, `account_id`, `execution_backend`, `reason`,
  `actor_id`. Emitted once, by `mark_cancelled` or by a claim that observes a
  pre-start cancellation; the deterministic id makes a second emission a no-op.
  When a worker observes a cancellation that was requested earlier through the
  route, `actor_id` is `system`: the requesting human is recorded in the audit
  entry, not fabricated on the worker event.

### `investigation.interrupted`
- Payload: `job_id`, `case_id`, `account_id`, `execution_backend`, `reason`,
  `recovery_action` (`requeued|dead_lettered|cancelled|marked_interrupted`),
  `attempt`.
- Producer: stale-lease recovery and local orphan recovery. Each recovery action
  for an attempt has its own id, so running recovery twice does not duplicate.

### `investigation.state_changed`
- Aggregate: `investigation`.
- Payload: `investigation_id`, `case_id`, `from_state`, `to_state`, `actor`
  (`user:<id>` or `policy:<id>`), `reason`, `evidence_ids`.
- **Not yet produced.** The six concrete investigation events above are the
  implemented contract; this generic form is kept for the Phase 2 state machine.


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

## Consumer semantics (Phase 1b)

The consumer runs as the Celery task `aegis.consume_event_outbox`, scheduled by
beat only when both `EVENT_OUTBOX_ENABLED` and `EVENT_OUTBOX_WORKER_ENABLED` are
true. Each tick claims **one bounded batch** (`EVENT_OUTBOX_WORKER_BATCH_SIZE`,
default 100) and drains it; this is a poll, not a long-running loop.

- **Claiming:** PostgreSQL claims with `SELECT … FOR UPDATE SKIP LOCKED`; SQLite
  has no such lock, so it claims with a single atomic
  `UPDATE … RETURNING` (never SELECT-then-UPDATE, which lets two workers pick the
  same rows). Both paths mark rows `PROCESSING`, increment `attempts` and set the
  lease in the same statement, so two consumers cannot apply the same row
  concurrently. The live two-worker run claimed and published exactly 800/800
  events with zero duplicate applies.
- **Stale recovery:** a `PROCESSING` row whose claim is older than the lease is
  reclaimable. A worker that died mid-event therefore loses no event; it may be
  delivered twice, which the idempotent apply absorbs.
- **Retries:** failures set the row back to `PENDING` with
  `attempts = attempts + 1`, an exponential `available_at` delay
  (`EVENT_OUTBOX_RETRY_BASE_SECONDS` doubling to
  `EVENT_OUTBOX_RETRY_MAX_SECONDS`) and the last error; the consumer skips rows
  whose `available_at` is in the future.
- **Dead letter:** after `EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS` (default 8) the row
  moves to `event_dead_letter` with the error and payload hash, and the batch
  continues. Dead letters are never replayed automatically.
- **Idempotency:** `event_processed` is keyed on `event_id`; redelivery
  increments the duplicate count and does not re-apply the projection.
- **Graceful shutdown:** Celery's `worker_shutdown` flips a flag; the current
  event finishes, remaining claimed rows are released back to `PENDING`, and the
  task returns with `stopped_early = true`.
- **Tenancy:** an optional `EVENT_OUTBOX_WORKER_ORG_ID` restricts a worker to one
  tenant; projections and dead letters carry `org_id`, and health metrics are
  tenant-scoped.
- **Ordering:** per aggregate by `occurred_at`; not global.
- **Delivery:** at-least-once. Exactly-once is not claimed.

Flags: `EVENT_OUTBOX_WORKER_ENABLED` (Celery beat/worker),
`EVENT_OUTBOX_POLL_INTERVAL_SECONDS` (default 10),
`EVENT_OUTBOX_WORKER_BATCH_SIZE` (default 100),
`EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS` (default 8),
`EVENT_OUTBOX_RETRY_BASE_SECONDS` (default 5), `EVENT_OUTBOX_RETRY_MAX_SECONDS`
(default 300). The older `EVENT_OUTBOX_CONSUMER_ENABLED`,
`EVENT_OUTBOX_BATCH_SIZE` and `EVENT_OUTBOX_LEASE_SECONDS` settings are declared
but currently unread; the worker block above is authoritative.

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
