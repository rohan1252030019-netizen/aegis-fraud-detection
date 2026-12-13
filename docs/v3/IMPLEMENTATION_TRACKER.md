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

### Phase 1b — Remaining producer paths (PARTIAL)

Ingestion and scoring producers are implemented and tested; alerts, cases and
investigation transitions are not, and the consumer worker is not wired to Celery
yet — the consumer is invoked programmatically (`consume_outbox`).

- [x] Ingestion (batched) — `ingestion.batch.persisted` per committed batch plus
  one `ingestion.job.completed` per job. Bounded batch policy with a measured
  decision: see below.
- [x] Scoring (batched by nature) — `scoring.event.persisted` for realtime
  scores, `scoring.batch.completed` per batch upload.
- [ ] Row-level `transaction.ingested` / `transaction.scored` on the bulk paths —
  deliberately **not** emitted; see the policy note.
- [ ] Alerts, cases and investigation transitions.
- [ ] Consumer worker wiring (Celery beat/worker) behind
  `EVENT_OUTBOX_CONSUMER_ENABLED`.

Flags: `EVENT_OUTBOX_INGESTION_ENABLED`, `EVENT_OUTBOX_SCORING_ENABLED`,
`EVENT_OUTBOX_MAX_EVENTS_PER_JOB` (default 100). All default off and each is
inert unless `EVENT_OUTBOX_ENABLED` is on.

**Batch policy (measured, not assumed).** A 20,000-row ingest through the real
`persist_transactions` path wrote 21 events (20 batch + 1 completion) instead of
20,000. The isolated cost of an outbox write on this host is **~6.4 ms/event and
~585 bytes on disk** (`docs/v3/evidence/event_outbox_benchmark.md`), so a per-row
policy would add roughly **2.4 hours** of event writes alone to the 1.36M-row
ledger. The cap keeps a full re-ingest at 101 events (**~0.6 s** of event writes)
regardless of how low an operator sets the batch size.

The whole-path timing delta (on vs off) is not the number to trust: across 7
interleaved repeats the paired delta ranged from −895 ms to +515 ms, the same
order as this host's run-to-run spread. The isolated measurement is the figure
quoted; both are in the file, including the noisy paired deltas.

Evidence: `tests/test_event_producers.py` (13 passed),
`tests/test_event_outbox_ingestion.py` (9 passed),
`tests/test_event_outbox_recovery.py` (4 passed),
`tests/test_event_outbox_scoring.py` (6 passed), and the earlier
`tests/test_event_outbox.py` (9 passed) — 41 event-plane tests, all green.
Full 60-file per-file sweep: **386 passed, 0 failures**. Three lines were
non-zero on the first pass and are all accounted for: two were the known Windows
asyncio startup hang (re-run standalone green: 13 and 1 passed) and one was the
Z3 guard tripped by a table row in the prior audit report (reworded, 2 passed,
commit `8b01eeb`). Benchmark: `docs/v3/evidence/event_outbox_benchmark.md`.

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
