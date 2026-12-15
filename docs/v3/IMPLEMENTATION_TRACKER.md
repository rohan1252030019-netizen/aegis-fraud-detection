# AEGIS v3 — Implementation Tracker

Legend: `NOT STARTED` · `IN PROGRESS` · `IMPLEMENTED` (code written) · `VERIFIED`
(evidence captured) · `BLOCKED` · `FAILED`

Rule: a phase is only `VERIFIED` when its own acceptance checks run and the evidence
is recorded here. Code without a run is `IMPLEMENTED`, never `VERIFIED`.

---

## 0. Carry-over: audit findings v1 (`fix/audit-findings-v1`)

| # | Finding | Status | Evidence |
| :-- | :--- | :--- | :--- |
| 1 | ML scoring lost `created_by` | VERIFIED | regression test passes; commit `b2e7008` |
| 2 | Raw FastAPI 422 `detail` crashed React | VERIFIED | `formatApiDetail` + 7 vitest tests + 2 Playwright 422 tests; commits `ddccfe1`, `d02730f` |
| 3 | Audit checkpoints claimed “signed” while unsigned | VERIFIED | `signed` flag, unsigned banner/dialog copy, README key setup, 4 tests pass; commits `cc7ccee`, `89118f5` |
| 4 | Stale/non-isolated tests | VERIFIED | threat-memory suite passes; login limiter test pinned to 3/60s; commit `b8e823a` |
| 5 | Drift endpoint 22 s and no cache state | VERIFIED | 22,271 ms → 7 ms; cache invalidated on ingest; UI computing/cached/error; commit `a0c4f74` |
| 6 | `run_local.ps1` omitted ML; offline retries slow | VERIFIED | ML service added; offline reads one attempt ~2.0–2.5 s; commits `716b0ef`, `7801028` |
| 7 | README installed the wrong deps into `.venv` | VERIFIED | two-environment Quickstart; commit `33b1fdb` |
| 8 | Duplicated API base URL | VERIFIED | single `BASE_URL` in `apps/web/src/lib/api.ts`; no hardcoded `:8000` left |
| 9 | `apps/web/.env.local` undocumented / example overrode localhost | VERIFIED | README + corrected `.env.example`; commit `33b1fdb` |

Carry-over branch state: local only, never pushed or merged. `main` was moved by an
external process during the audit; HEAD was restored to `fix/audit-findings-v1` and
fast-forwarded over the external merge so the fixes live on the requested branch.

---

## Phase 0 — Repository audit and guardrails

Status: **VERIFIED**

Acceptance:
- [x] Inventory runtime, routes, services, migrations, models, tests, UI routes.
- [x] Prove which v3 dependencies are absent (Kafka, Timescale, Neo4j, ClickHouse).
- [x] Record constraints (Windows, 6 GB VRAM, 16 GB RAM, Docker unavailable).
- [x] Write `docs/v3/REPOSITORY_AUDIT.md`.
- [x] Write this tracker with acceptance criteria and honest statuses.
- [x] Record the full backend suite result.
- [x] Freeze a baseline for comparison: `main` = `cc7ccee`, `origin/main` =
  `7b60691`, audit work on `fix/audit-findings-v1`. No tag was created and nothing
  was pushed, so the baseline remains recoverable by hash.

Evidence (2026-12-13):
- Backend, one fresh process per file: 56 files, **355 passed, 0 failed**
  (first pass 353/2; the two failures were stale checks fixed in `a1f6bd1` and
  re-run green, `6 passed`). Raw log:
  `%TEMP%\opencode\pytest_perfile_summary.txt`.
- ML subset on `.venv` (Python 3.12, CPU-only): **21 passed**.
- Ruff `E4,E7,E9,F` over `apps/api ml scripts tests`: pass.
- Web: `tsc` clean, `eslint` 0 errors / 15 warnings, `vitest` 9 files / 50 passed,
  `next build` compiled.
- Playwright, production build, demo mode: **18 passed on `localhost:3100`** and
  **18 passed on `127.0.0.1:3101`**, including the wrong-schema CSV 422 specs.
- Known environment limits are recorded in `AUDIT_FIXES_V1_REPORT.md` §5.1
  (Windows loopback flake; Docker and GPU unavailable).

---

## Phase 1 — Event contracts and transactional outbox

Status: **VERIFIED** (code, migration round-trip, and focused tests; full suite green)

Goal: one versioned envelope for every state change, persisted in the existing DB
and replayable without Kafka.

Acceptance:
- [x] `EventEnvelope` (id, type, version, occurred_at, org_id, entity, correlation,
  causation, payload) with Pydantic validation, UTC enforcement, size and
  secret-key rejection.
- [x] Reversible Alembic migration `0009` for `event_outbox`, `event_processed`,
  `event_projection`, `event_dead_letter`; upgrade + downgrade tested on SQLite.
- [x] A producer path writes an outbox row in the same transaction as the domain
  write: `append_event` (audit) emits `audit.event.appended`; a rollback removes
  both the audit entry and the event.
- [x] A replay consumer reads the outbox and rebuilds a projection idempotently
  (duplicate delivery increments the duplicate count, not the projection).
- [x] No existing route response or table is changed; all flags default off.
- [x] Tests: envelope round-trip, transaction rollback leaves no event, duplicate
  event id is a no-op, duplicate delivery is idempotent, unknown version is
  dead-lettered while the consumer continues, tenant-scoped repeatable rebuild.

Evidence: commit `af5eccd`; `tests/test_event_outbox.py` — 9 passed (also re-run
inside the full 56-file sweep, exit 0). Flags: `EVENT_OUTBOX_ENABLED`,
`EVENT_OUTBOX_CONSUMER_ENABLED` (both default `false`).

### Phase 1b — Remaining producer paths (PARTIAL: live broker VERIFIED on WSL2 Redis + SQLite; Postgres/Compose paths BLOCKED)

Status: **PARTIAL**. Alert, case and investigation producers and the Celery
consumer are implemented, wired behind flags and covered by tests. Live delivery
through a real Redis broker and a real Celery worker is **VERIFIED** on this
host using Redis 7.0.15 inside WSL2 and an isolated SQLite database: 14/14
broker-backed scenarios and 6/6 HTTP health checks passed, including a mid-batch
crash, stale-lease reclaim, concurrent workers, dead-letter exhaustion and broker
interruption. The PostgreSQL `FOR UPDATE SKIP LOCKED` claim, the Docker Compose
Redis service and Timescale remain **BLOCKED** (Docker daemon unavailable, no
admin), so the phase is not promoted to fully `VERIFIED`.

- [x] Ingestion (batched) — `ingestion.batch.persisted` per committed batch plus
  one `ingestion.job.completed` per job. Bounded batch policy with a measured
  decision: see below.
- [x] Scoring (batched by nature) — `scoring.event.persisted` for realtime
  scores, `scoring.batch.completed` per batch upload.
- [x] Alerts — `alert.raised` at every creation site (ingestion pipeline, XRPL,
  ML case path); `alert.acknowledged` / `alert.resolved` / `alert.dismissed` and
  `alert.risk_updated` through one write path, `PATCH /api/v1/alerts/{alert_id}`
  (`app/services/alert_lifecycle.py`), which commits state + exactly one audit
  entry + the event together. There was no prior mutation path for alerts.
- [x] Cases — `case.opened` (ML event path, cluster path, ingestion, XRPL),
  `case.assigned`, `case.status_changed`, `case.reopened` (CLOSED→open) and
  `case.decision_recorded`; the feedback route now writes decision + status +
  audit + events in one commit and moves the Threat Memory write after the
  commit, instead of committing state before its audit entry.
- [x] Investigation transitions — `investigation.requested`, `started`,
  `completed`, `failed`, `cancelled`, `interrupted` wired into the existing
  `job_store` lease/attempt transitions; recovery actions are keyed so running
  recovery twice does not duplicate an event.
- [x] Consumer — Celery task `aegis.consume_event_outbox`, beat-scheduled only
  when enabled, one bounded batch per tick, conditional claim + lease, stale
  `PROCESSING` reclaim, exponential backoff, dead letter after
  `EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS`, graceful-shutdown release of unprocessed
  claims (with the attempt budget refunded), optional tenant scope. Delivery is
  **at-least-once**; exactly-once is not claimed.
- [x] Observability — `/api/v1/system/pipeline-health` now carries an
  `event_outbox` block (pending/processing/published/failed/live retry pressure,
  dead letters, oldest pending and processing age, attempts/retries, processing
  latency, consumer config, delivery semantics), tenant-scoped and counts-only.
- [x] Row-level `transaction.ingested` / `transaction.scored` on bulk paths —
  deliberately **not** emitted; see the policy note.

Flags: `EVENT_OUTBOX_INGESTION_ENABLED`, `EVENT_OUTBOX_SCORING_ENABLED`,
`EVENT_OUTBOX_ALERT_ENABLED`, `EVENT_OUTBOX_CASE_ENABLED`,
`EVENT_OUTBOX_INVESTIGATION_ENABLED`, `EVENT_OUTBOX_MAX_EVENTS_PER_JOB` (100),
`EVENT_OUTBOX_WORKER_ENABLED`, `EVENT_OUTBOX_POLL_INTERVAL_SECONDS` (10),
`EVENT_OUTBOX_WORKER_BATCH_SIZE` (100), `EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS` (8),
`EVENT_OUTBOX_RETRY_BASE_SECONDS` (5), `EVENT_OUTBOX_RETRY_MAX_SECONDS` (300),
`EVENT_OUTBOX_WORKER_ORG_ID` (empty = all tenants). All default off and each is
inert unless `EVENT_OUTBOX_ENABLED` is on.

**Event identity (dedup without losing real transitions).** Actor-driven alert
and case events are keyed on the audit-row id of the mutation that produced
them; machine-driven investigation events are keyed on
`(job_id, transition, attempt)`. A retry of one mutation reuses the id and
inserts nothing; a genuine second transition (ack then resolve, close then
reopen, attempt 1 then attempt 2) gets a distinct id. `case.reopened` is an
additional event beside the `CLOSED→OPEN` `case.status_changed`, not a rename.

**Batch policy (measured, not assumed).** A 20,000-row ingest through the real
`persist_transactions` path wrote 21 events (20 batch + 1 completion) instead of
20,000. Isolated outbox-write cost on this host measured **6.4–18.4 ms/event and
~585 bytes on disk** across runs (`docs/v3/evidence/event_outbox_benchmark.md`;
the final run measured **8.66 ms/event**; the spread is host noise), so a per-row
policy would add roughly **2.4–7.0 hours** of event writes to the 1.36M-row
ledger (~3.3 h at the final run's cost). The cap keeps a full re-ingest at 101
events (**~0.6–1.9 s** of event writes) regardless of how low an operator sets
the batch size. The whole-path on/off delta is not the figure to trust: final-run
paired deltas ranged from −154 ms to +2,017 ms, the same order as this host's
run-to-run spread (median +1,399 ms). Both are in the evidence file.

**Benchmark (this host, SQLite, commit `e2ea88b`).** 50 transitions per kind,
each in its own transaction with its audit entry: alert ack/resolve
**34.5 ms**, case status change with reopen **52.4 ms**, investigation
requested+started+completed **160.5 ms** per triplet. The run produced 377 outbox
rows and the consumer drained them at **25.1 events/s** with **39.4 ms** average
and **207.3 ms** worst-case idempotent apply, 0 dead letters. These are laptop
SQLite numbers (commit per event), not a cluster.

Evidence: `tests/test_event_outbox_lifecycle.py` (22 passed) covers flags
off → no events, rollback, ack→resolve distinct ids, replay dedupe, risk
reassessment, tenant rejection, case reopen, investigation requested/started/
completed, retry→dead-letter attempts, cancellation, stale-lease and local-orphan
recovery, consumer idempotency/redelivery, backoff→dead letter, stale `PROCESSING`
reclaim, graceful shutdown release with attempt refund, tenant-scoped drain,
oldest-first ordering, beat registration and the registered Celery task wrapper.
Prior event-plane tests: `test_event_producers.py` (13),
`test_event_outbox_ingestion.py` (9), `test_event_outbox_recovery.py` (4),
`test_event_outbox_scoring.py` (6), `test_event_outbox.py` (9) — 63 event-plane
tests in total, all green. Full 61-file per-file sweep: **409 passed, 0 failed,
3 deselected** (two files hit the known Windows asyncio `socketpair` hang inside
the sweep; both were rerun standalone and passed — 22 and 6). Total excludes the
10 CI-ignored files that require services not present on this host.
Benchmark: `docs/v3/evidence/event_outbox_benchmark.md` (+ `.json`).

**Live broker verification: VERIFIED (WSL2 Redis + SQLite); Postgres path BLOCKED.**
Redis 7.0.15 ran inside WSL2 Ubuntu 24.04, loopback-only
(`127.0.0.1:6379/1`), with a real Celery 5.6.3 solo worker and beat. The live
suite passed **14/14** scenarios: broker roundtrip, bounded batches, 500-event
throughput and P50/P95/P99 latency, duplicate idempotency, two-worker
concurrency (800/800 exactly), retry/backoff recovery, dead-letter exhaustion,
stale-lease reclaim, active-lease protection, mid-batch crash/restart (84
`PROCESSING` rows recovered in 1.51 s), graceful shutdown/restart (7.631 s), tenant
isolation, transactional rollback and broker interruption/reconnect. The
endpoint was also driven over real HTTP: 6/6 checks covered `OPERATIONAL`,
`DEGRADED` (pending older than 300 s), `UNAVAILABLE` (query failure, only the
exception class name), recovery, tenant-scoped counts and absence of payload/actor
leakage. Measured drain: 40.5 events/s end-to-end for a 500-event burst
(P50 7,722.9 ms, P95 12,083.0 ms, P99 12,312.3 ms), 57.33 events/s in the
dedicated 500-event resource run, 0 dead letters, peak worker RSS 755.6 MB and
peak queue depth 4. Two reliability fixes came out of this run and are committed
in `e5fb4c3`: an atomic SQLite `UPDATE … RETURNING` claim (the old
SELECT-then-UPDATE let two workers over-claim and under-drain) and a Windows
selector event loop for the solo worker (the Proactor self-pipe reset with
`WinError 64` and stopped consumption).

**Still BLOCKED.** PostgreSQL `FOR UPDATE SKIP LOCKED` concurrency, the Docker
Compose Redis service and the Timescale/Neo4j/ClickHouse chapters cannot run
while Docker Desktop's `com.docker.service` is stopped and cannot be started
without elevation. WSL2 Redis is a real broker but an isolated local fallback,
not the Compose topology. These gaps are why the phase stays `PARTIAL`.

Evidence: `docs/v3/evidence/2026-12-15-live-broker.md` with
`2026-12-15-live-broker-results.json` (14 scenarios),
`2026-12-15-live-broker-health.json` (6 HTTP checks) and
`2026-12-15-live-broker-resource.json` (CPU/RSS/queue depth). Test rerun after
the fixes: lifecycle 22, outbox 9, ingestion 9, scoring 6, recovery 4 — all
passed; Ruff clean. Producers 13 and the API workflow test 1 also passed once the
workflow fixture was pinned to `EXECUTION_BACKEND=local` (commit `a10f9cf`):
with live Redis up, `auto` correctly selected Celery, but that test runs no
Celery worker and had waited for a local completion.


---

## Phase 2 — TimescaleDB time-series store

Status: **NOT STARTED**

Goal: transactions and entity features as hypertables, with reversible migration
from plain Postgres and an SQLite-compatible fallback for laptop dev.

Acceptance:
- [ ] Compose profile uses a Timescale image that also has pgvector, or documents the
  split; existing Postgres profile remains runnable.
- [ ] Hypertable for transactions keyed by time and tenant; compression + retention
  policies; continuous aggregate for daily entity features.
- [ ] Alembic migration is reversible and guarded so SQLite dev/tests still pass.
- [ ] Backfill from existing `transactions` is chunked and resumable.
- [ ] Query parity test: same totals/velocity from the old table and the hypertable.

---

## Phase 3 — Streaming ingestion and Redis feature store

Status: **NOT STARTED**

Goal: continuous events update online entity state in Redis; batch CSV remains.

Acceptance:
- [ ] Feature keys per `(org, entity)` with TTL, atomic updates, and versioned schema.
- [ ] Consumer applies transaction events to velocity/pass-through/device/geo features.
- [ ] Feature freshness and lag exposed; stale state never silently used as fresh.
- [ ] Idempotent by event id; replays do not double-count.
- [ ] Existing batch pipeline still produces identical scores on the same input.

---

## Phase 4 — Neo4j graph projection

Status: **NOT STARTED**

Goal: durable account/device/beneficiary graph, synchronized from events, with the
existing in-process graph checks preserved as a fallback.

Acceptance:
- [ ] Nodes/relationships for accounts, devices, beneficiaries, transactions.
- [ ] Projection consumer is idempotent and tenant-scoped.
- [ ] Fan-in/fan-out/cycle queries return the same findings as the v2 detector on a
  fixed fixture.
- [ ] Feature-flagged; absence of Neo4j degrades to the current path, never 500.

---

## Phase 5 — ClickHouse analytics projection

Status: **NOT STARTED**

Goal: high-volume analytical reads (trends, cohorts, alert funnels) without loading
the OLTP database.

Acceptance:
- [ ] Event and score tables with tenant/time ordering keys.
- [ ] Idempotent inserts (dedupe by event id) and a replay/backfill path.
- [ ] Analytics endpoints are flag-gated and return `503` with a clear reason when
  ClickHouse is absent.
- [ ] Parity test for one aggregate between SQL and ClickHouse on a fixture.

---

## Phase 6 — Stateful investigation engine

Status: **NOT STARTED**

Goal: investigations that accumulate evidence across events and time, not one-shot
jobs.

Acceptance:
- [ ] Entity state machine with explicit transitions and audit entries.
- [ ] Evidence timeline is append-only and references event ids.
- [ ] Case linkage survives restarts; leases prevent double processing.
- [ ] No automatic freeze/close/money movement; every transition is analyst- or
  policy-explicit and reversible.
- [ ] Tests for restart recovery, duplicate events, and tenant isolation.

---

## Phase 7 — Live monitoring UI

Status: **NOT STARTED**

Goal: show stream health, lag, entity timelines, and investigation state honestly.

Acceptance:
- [ ] Live/stream route with connection state, last event time, consumer lag.
- [ ] Entity timeline fed by the event store, with empty/stale/error states.
- [ ] Demo mode remains explicit; no synthetic data presented as live.
- [ ] 422/error formatting reuses `formatApiDetail`; Playwright covers crash paths.

---

## Phase 8 — Security and tenancy for the event plane

Status: **NOT STARTED**

Goal: the controls that protect HTTP also protect events and projections.

Acceptance:
- [ ] Every event carries and is validated against `org_id`; cross-tenant reads are
  impossible in tests.
- [ ] Service-to-service authentication for producers/consumers (no shared ambient
  trust), secrets never in repo or logs.
- [ ] Schema validation rejects unknown/incompatible versions with a dead-letter path.
- [ ] Audit events are emitted for replay, projection rebuild, and admin actions.
- [ ] Threat model documented; no compliance certification claimed.

---

## Phase 9 — Observability, benchmarks, and failure drills

Status: **NOT STARTED**

Goal: measurable claims only.

Acceptance:
- [ ] Metrics: ingest rate, consumer lag, feature freshness, projection lag, error rate.
- [ ] Reproducible benchmark script (hardware, dataset, warm/cold, p50/p95) with raw
  output committed under `docs/v3/evidence/`.
- [ ] Failure drills: broker down, Redis down, Neo4j down, ClickHouse down, replay
  storm; each degrades explicitly and recovers.
- [ ] No metric is copied from a prior report or fabricated.

---

## Phase 10 — Release and readiness verdict

Status: **NOT STARTED**

Acceptance:
- [ ] All prior phases either VERIFIED or explicitly BLOCKED with a reason.
- [ ] Windows / RTX 4050 6 GB / 16 GB runbook tested in the supported profile.
- [ ] Rollback plan for every migration and flag.
- [ ] Final evidence-based verdict; “not ready” is an acceptable outcome.

---

## Known blockers / decisions needed

1. **Docker is not running in this environment.** Timescale, Kafka, Neo4j and
   ClickHouse cannot be verified live until Docker Desktop is started or remote
   endpoints are provided. Implementation can proceed with contract tests and
   flag-gated adapters, but those phases cannot reach `VERIFIED` without a runtime.
2. **Laptop profile.** Running all four new services simultaneously on 16 GB is not
   realistic. The plan must define a minimal profile (e.g. SQLite/Postgres + outbox +
   Redis) and optional profiles for Kafka/Neo4j/ClickHouse.
3. **Scope.** v3 is a multi-phase build, not a single change. Each phase lands behind
   a flag with its own migration and tests; no phase replaces the working v2 path.
