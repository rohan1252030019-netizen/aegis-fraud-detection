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

### Phase 1b - Remaining producer paths (VERIFIED: live Redis/Celery, PostgreSQL, and isolated 9-service Docker Compose stack)

Status: **VERIFIED**. Alert, case and investigation producers and the Celery
consumer are implemented, wired behind flags and covered by tests. Live delivery
through a real Redis broker and a real Celery worker is **VERIFIED** on this
host using Redis 7.0.15 inside WSL2 and an isolated SQLite database: 14/14
broker-backed scenarios and 6/6 HTTP health checks passed, including a mid-batch
crash, stale-lease reclaim, concurrent workers, dead-letter exhaustion and broker
interruption. The PostgreSQL path is also **VERIFIED** on a real PostgreSQL 16.16
server in WSL2 with an isolated verification database: migrations/rollback,
`FOR UPDATE SKIP LOCKED` claiming, stale leases, retry/dead-letter/tenant
semantics, connection-termination recovery and a 13/13 live PostgreSQL +
Redis/Celery scenario suite all passed. The **Docker Compose topology** was
verified on 2026-12-16 in an isolated 9-service project (`aegis_p1b_verify`) on
Docker Desktop (server 29.9.3, Compose 5.7.0): migrations, health checks, a real
beat + worker outbox round trip through Redis, and restart/volume persistence all
passed for **VERIFIED** status on this single-host profile (not a production
deployment).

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
tests in total, all green. The fresh full per-file sweep and every exclusion are
accounted for in the regression paragraph below and in
`docs/v3/evidence/2026-12-15-full-regression.md`.
Benchmark: `docs/v3/evidence/event_outbox_benchmark.md` (+ `.json`).

**Live broker verification: VERIFIED (WSL2 Redis + SQLite).**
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

**PostgreSQL verification: VERIFIED (WSL2, not Compose).** A real PostgreSQL
16.16 server ran in WSL2 Ubuntu 24.04 against the isolated
`aegis_verify_20261215` database (never the primary development database). Two
runner defects were fixed before it worked: `fa92fa8` widens
`alembic_version.version_num` to 128 and commits after `run_sync`, because
PostgreSQL transactional DDL otherwise rolled back all nine migrations and the
stock 32-character version column could not hold `0009_event_outbox`. The
migration round trip (upgrade → `downgrade -1` → upgrade head), schema parity
(22 public tables, no missing columns), lifecycle, 12 concurrent audit writers
and pool recovery passed in `tests/test_postgresql_integration.py` (2 passed,
5.85 s). `pg_suite.py` then confirmed duplicate-insert no-op, tenant isolation,
stale-lease reclaim vs fresh-claim protection, graceful-stop release (5 rows
returned to `PENDING`, attempts unchanged), retry backoff 1→2→3 then dead letter,
unknown-event dead letter, redelivery idempotency (projection 7 → 7) and
connection-termination recovery. Under 2,000 events, 1/2/4 concurrent consumers
published 2,000/2,000 exactly once at the projection level with 0 duplicates,
0 dead letters and 1 projection row; throughput was 60.38 / 163.79 / 160.66
events/s (2 workers is the plateau for this single-process harness). A real
concurrency defect was found and fixed in `fffefe2`: the old read-modify-write
projection increment lost updates under PostgreSQL `SKIP LOCKED`; the atomic upsert
keeps projection events equal to processed events. Four-worker benchmarks at
500 / 1,000 / 5,000 / 10,000 events measured producer 316–447 events/s, consumer
126–145 events/s, peak RSS 73.5–74.7 MB, and queue/execution/end-to-end latency
percentiles; these are event-plane numbers, not financial scoring throughput.

The live PostgreSQL + Redis/Celery run passed **13/13** scenarios: 1/2/4-worker
drains, producer rollback, redelivery, stale lease, unknown-event dead letter,
live retry/backoff recovery (5 failed then 5 published after the window; a
dispatch inside the window claimed 0), tenant scope, worker interruption (36
published + 44 `PROCESSING` → 80/80 after recovery), broker disconnect/reconnect,
database-backend termination recovery (20/20, no loss) and graceful shutdown
(no stuck claims). Delivery remains **at-least-once**, never exactly-once.

**Docker Compose closure: VERIFIED (2026-12-16, single-host Docker Desktop).**
Docker daemon 29.9.3 and Compose 5.7.0 were used in an isolated project
(`aegis_p1b_verify`) with loopback-only remapped ports and temporary generated
secrets; no unrelated containers, networks or volumes were touched. All **9
services** (`postgres`, `migrate`, `redis`, `worker`, `beat`, `api`,
`ml-service`, `web`, `prometheus` with `--profile observability`) started in the
correct order. `migrate` exited 0 with Alembic at `0009_event_outbox` (22 public
tables, all four event tables present); `postgres`, `redis`, `api`, `worker`,
`beat`, `web` reported healthy; API `/health/ready` = `READY` (DB and broker
`CONNECTED`), `/metrics` 200, ML `/health` = `ok` with four loaded datasets, Web
`/login` 200, Prometheus ready with `aegis-api` target up, Redis `PONG`.

A real producer path inside the `api` container (`persist_transactions` +
`new_ingestion_context` + `emit_ingestion_completed`) committed 3 transactions
and 2 `PENDING` outbox rows; the real beat schedule and Celery worker consumed
and published both through Redis in **1.867 s**, with 2 `event_processed` rows,
projection counts `ingestion.batch.persisted=1` / `ingestion.job.completed=1`,
and 0 dead letters. Beat/worker logs show `aegis-consume-event-outbox` and
`aegis.consume_event_outbox` execution. Authenticated
`/api/v1/system/pipeline-health` returned 200, `event_outbox.status=OPERATIONAL`,
`consumer_enabled=true`, `pending=0`, `dead_letter=0`, tenant-scoped counts and
`delivery_semantics="at-least-once; idempotent apply per event id"`.

Persistence passed across both a graceful `restart` and `down` (without `-v`)
followed by `up -d`: 3 transactions, outbox/projection rows and a Redis key
survived; the same 4 named volumes remained; health and HTTP checks stayed green.
The isolated project was cleaned with `down -v --remove-orphans`; no Aegis
containers or project volumes remain.

Three startup/build defects were found only by running Compose and are fixed in
this closure: API/worker/beat failed under `ENVIRONMENT=production` without
`AEGIS_PII_MASK_SALT` (now required in `docker-compose.yml`, documented in
`.env.example`/README); `Dockerfile.inference` lacked `libgomp1` and runtime
packages (`matplotlib`, `pandera`, `networkx`, `optuna`), now installed and ML
`/health` loads all four datasets; `apps/web` had no `.dockerignore` and sent
~725 MB of build context, now excluded. Earlier failed attempts are recorded.

Evidence: `docs/v3/evidence/2026-12-16-phase1b-compose-closure.md`,
`2026-12-16-compose-phase1b.json`, harness `compose_phase1b.py` with non-secret
`compose_phase1b.override.example.yml`. This is single-host Docker Desktop
verification, not a production deployment or multi-node claim. Timescale, Neo4j
and ClickHouse remain out of scope for Phase 1b.

Fresh regression (2026-12-15/16, commit `fffefe2`): 71 test files swept one fresh
process per file; 61 passed, 396 tests passed, 0 assertions failed, 3 perf tests
deselected. Eight CI-ignored stage/ML files could not import `pandera` under
system Python 3.13; rerun on the ML `.venv` (Python 3.12) gave stage0 4, stage1 1,
stage2 2, stage3 2, stage4 1, stage5 1 and batch scoring 6 passed. Two non-CI
files hit the known Windows asyncio `socketpair` hang during the sweep and passed
standalone: `test_distributed_jobs.py` 5 passed, `test_security_b5.py` 15 passed.
`test_training_serving_parity.py` is CI-ignored; its BAF parity test passed on
`.venv`, but an earlier replay parametrization run hung for >29 minutes and was
terminated. After adding per-parametrization frame teardown cleanup the full
file was re-run on 2026-12-16 (`.venv` Python 3.12.14, CPU-only,
`CUDA_VISIBLE_DEVICES=""`): **6 passed in 47.01 s**, including BAF, all four
replay datasets and the realtime warning check; the earlier hang was not
reproduced (`docs/v3/evidence/2026-12-16-ml-parity-ci.log`). Net from the
2026-12-15/16 sweep: **409 non-CI tests passed** (0 failed, 3 deselected) plus
**25 CI-ignored tests passed**, plus the **6 parity tests** now passing on the
ML Python 3.12 environment. CI was split accordingly: the core job remains
Python 3.13 gateway tests and a new `ml-parity` job runs stage 0-5, batch
scoring and parity on Python 3.12 with CPU PyTorch and `requirements-ml.txt`;
the workflow YAML parses locally (5 jobs) but has not yet been executed on
GitHub from this offline session. Ruff
`E4,E7,E9,F` passed over `apps/api ml scripts tests`. Web: `tsc` clean, `eslint`
0 errors / 15 warnings, `vitest` 9 files / 50 passed, `next build` compiled,
Playwright 18 passed on `localhost:3100` and 18 passed on `127.0.0.1:3101`.

Evidence: `docs/v3/evidence/2026-12-15-live-broker.md` with
`2026-12-15-live-broker-results.json` (14 scenarios),
`2026-12-15-live-broker-health.json` (6 HTTP checks) and
`2026-12-15-live-broker-resource.json` (CPU/RSS/queue depth);
`docs/v3/evidence/2026-12-15-postgresql-verification.md` with raw schema,
semantics, concurrency, interrupt and benchmark JSON;
`docs/v3/evidence/2026-12-15-live-pg-redis-celery.md` with
`2026-12-15-live-pg-redis-celery-results.json` (13 scenarios);
`docs/v3/evidence/2026-12-15-regression-results.json` and
`2026-12-15-full-regression.md`; harness sources under
`docs/v3/evidence/harness/`. Test rerun after the projection fix: lifecycle 22,
outbox 9, ingestion 9, scoring 6, recovery 4 — all passed. Producers 13 and the
API workflow test 1 also passed once the workflow fixture was pinned to
`EXECUTION_BACKEND=local` (commit `a10f9cf`): with live Redis up, `auto` correctly
selected Celery, but that test runs no Celery worker and had waited for a local
completion.


---

## Phase 2 - TimescaleDB time-series store

Status: **VERIFIED** (single-host Docker Desktop, synthetic fixture; shadow
store only - no request-path cutover)

Goal: transactions and entity features as hypertables, with reversible migration
from plain Postgres and an SQLite-compatible fallback for laptop dev.

Acceptance:
- [x] Compose profile uses a Timescale image that also has pgvector, or documents the
  split; existing Postgres profile remains runnable.
- [x] Hypertable for transactions keyed by time and tenant; compression + retention
  policies; continuous aggregate for daily entity features.
- [x] Alembic migration is reversible and guarded so SQLite dev/tests still pass.
- [x] Backfill from existing `transactions` is chunked and resumable.
- [x] Query parity test: same totals/velocity from the old table and the hypertable.

Evidence (2026-12-17 local; `2026-12-16T19:48:12Z`-`19:50:36Z`, 144.2 s):
`docs/v3/evidence/2026-12-17-timescale-phase2.md` +
`2026-12-17-timescale-phase2.json`, harness `timescale_phase2.py`.

- **Compose/pgvector:** optional override `docker-compose.timescale.yml` swaps
  only the `postgres` service to `timescale/timescaledb-ha:pg16` with its own
  `timescale_data` volume; base `docker-compose.yml` remains unchanged
  (`pgvector/pgvector:pg16`). The Timescale HA image shipped TimescaleDB
  `2.32.3`, toolkit `1.30.0` and pgvector `1.0.0`; `CREATE EXTENSION vector`
  succeeded inside the same container (`vector=1.0.0`), so no extension split is
  needed.
- **Schema/objects:** Alembic `0010_timescale_timeseries` (guarded) created the
  shadow hypertable `timeseries_transactions` (time dimension `timestamp
  timestamptz`; keyed by `(org_id, transaction_id, timestamp)`; compression
  `segmentby=org_id`, `orderby=timestamp DESC`), compression policy (7 days,
  12 h schedule), retention policy (365 days, 1 day schedule), continuous
  aggregate `timeseries_daily_entity_features` (daily per-org sender count /
  sum / avg / max / min; refresh policy 30-day start offset, 1-hour end offset,
  hourly schedule) and resumable-backfill tables `timeseries_backfill_state` /
  `timeseries_backfill_chunks`. The v2 `transactions` table is unaltered.
- **Reversibility/guards:** on Timescale, upgrade -> 0010 (25 tables) ->
  `downgrade -1` -> 0009 (22 tables, 0 policy jobs, 0 continuous aggregates,
  0 `timeseries_*` tables, 8/8 OLTP rows preserved) -> upgrade head passed. On
  the unchanged base `pgvector/pgvector:pg16` profile (Timescale unavailable),
  upgrade head stamped 0010 as a no-op with 22 tables and no `timeseries_*`
  tables, and downgrade/re-upgrade passed. On SQLite, migration
  head -> 0009 -> head creates no Timescale objects and `timescale_status` /
  backfill / parity fail closed with `TimescaleUnavailable`.
- **Backfill:** `scripts/timescale_backfill.py` (service
  `app/services/timescale.py`) copied tenant A's 7 rows in resumable chunks:
  chunk size 2, max 2 chunks -> `IN_PROGRESS` 4 rows / 2 chunks; resume ->
  `COMPLETED` 7 rows / 4 chunks total with per-chunk SHA-256 checksums recorded;
  idempotent rerun -> 0 chunks processed / 7 rows; tenant B hypertable rows = 0.
- **Parity:** totals match (7 tx, total `1486.740000`, avg `212.391429`, max
  `999.990000`, min `1.000000`), hourly sender velocity matches (6 buckets),
  daily entity features match (5 entity-day rows), and the refreshed daily
  continuous aggregate matches OLTP-derived features (5 rows).
- **Tests:** live `pytest tests/test_timescale_timeseries.py` -> 3 passed in
  7.85 s; local targeted run with `.venv` Python 3.12 (`test_timescale_timeseries`,
  `test_event_outbox`, `test_ja3_signal`) -> 14 passed, 1 skipped in 63.23 s;
  Ruff clean on changed Python files.
- **Flags/limits:** `TIMESCALE_ENABLED=false`, `TIMESCALE_READS_ENABLED=false`
  and `TIMESCALE_BACKFILL_CHUNK_SIZE=5000` added; the API request path is not
  routed to the hypertable, ingestion does not live dual-write, and cutover /
  production-volume benchmarks were not exercised. The shadow store is populated
  by the backfill CLI. Downgrade drops shadow-table data (back up first).
  Harness startup race (Timescale HA init server briefly healthy) was fixed with
  a 10 s stability wait; first-attempt failure and fixes are recorded in the
  evidence file.

---

## Phase 3 - Streaming ingestion and Redis feature store

Status: **VERIFIED** (single-host isolated Redis 7.4.9, synthetic data; shadow
online store only - scoring not cut over to online reads)

Goal: continuous events update online entity state in Redis; batch CSV remains.

Acceptance:
- [x] Feature keys per `(org, entity)` with TTL, atomic updates, and versioned schema.
- [x] Consumer applies transaction events to velocity/pass-through/device/geo features.
- [x] Feature freshness and lag exposed; stale state never silently used as fresh.
- [x] Idempotent by event id; replays do not double-count.
- [x] Existing batch pipeline still produces identical scores on the same input.

Evidence (2026-12-17 local; `2026-12-16T20:16:56Z`-`20:17:41Z`, 44.9 s):
`docs/v3/evidence/2026-12-17-redis-features-phase3.md` +
`2026-12-17-redis-features-phase3.json`, harness `redis_features_phase3.py`.

- **Namespace/schema/atomicity:** `app/services/feature_store.py` stores each
  entity in `aegis:feat:{org_id}:{entity_id}:v1` with `schema_version=1`,
  `updated_at`/`last_event_at`, TTL (`REDIS_FEATURE_TTL_SECONDS=604800`) and
  auxiliary window/device/country keys. A single Lua script checks the event-id
  marker, prunes and updates 1 h/24 h sender-outbound and receiver-inbound
  sorted sets, cumulative counters, pass-through ratio, device/country/location
  state, refreshes TTLs and writes the marker atomically. Live test: 24
  concurrent distinct events on one sender/receiver pair produced lost-update-free
  totals (`tx_count_total=25`, `velocity_count_1h=25`, amounts `130.0`).
- **Producer/consumer:** `emit_transaction_ingested` (deterministic UUID-v5 id
  from `(org_id, transaction_id)`) added in `app/events/producers.py`;
  `persist_transactions` emits one `transaction.ingested` event per inserted row
  only when `EVENT_OUTBOX_ENABLED=true` and
  `EVENT_OUTBOX_TRANSACTION_ENABLED=true` (same transaction as rows; rollback
  removes both; default ingestion keeps bounded batch events). Outbox consumer
  `_apply_event` applies the Redis projection only when
  `REDIS_FEATURES_ENABLED=true`; a Redis failure propagates so the consumer
  rolls back `event_processed` and retries with backoff (verified with a closed
  port: `failed=1`, 0 processed rows, row back to `PENDING`).
- **Features:** live tests verified velocity 1 h vs 24 h windows (2 h-old event
  counts in 24 h/cumulative but not 1 h), 24 h pass-through ratio (`0.8`, then
  `1.2`), cumulative totals, device novelty (`is_new_device` true then false,
  `device_count` 2), country/location switching (`country_count=2`,
  `geo_changed=true`, `location_switch_count=1`, `last_country`, last
  device/ip/channel) and receiver inflow/outflow features; `last_event_at` does
  not move backwards.
- **Freshness/lag/stale:** reads return explicit
  `FRESH|STALE|MISSING|SCHEMA_MISMATCH|UNAVAILABLE` with
  `freshness_age_seconds`, `event_lag_seconds`, `ttl_seconds`,
  `observed_schema_version` and `usable_for_scoring` (true only when fresh and
  `REDIS_FEATURES_READS_ENABLED=true`). An aged key returned `STALE` with
  `usable_for_scoring=false` even with reads enabled; `schema_version=999`
  returned `SCHEMA_MISMATCH` with no features; unavailable/disabled returns
  `UNAVAILABLE`/`DISABLED` and never raises into health. Exposed via
  `/system/pipeline-health` `services.feature_store` (counts, max age, max lag,
  degraded on stale/mismatch, `DISABLED` when off), tenant-scoped
  `GET /api/v1/system/feature-store/entities/{entity_id}` (503 when unavailable)
  and `scripts/redis_features.py status|read|clear` (bounded `SCAN`, clear
  requires `--yes`).
- **Idempotency/replay:** duplicate event ids and envelope replays returned
  `DUPLICATE` with unchanged count/amount; consumer redelivery and
  `rebuild_projection` replay kept counters at 2 events / `101.0`; deterministic
  producer retries inserted no second outbox row; re-persisting the same file
  skipped duplicates and emitted no events.
- **Tests/regression:** isolated harness (`redis:7-alpine` 7.4.9 on
  `127.0.0.1:56379`, removed afterwards, `DBSIZE=0` after pytest and CLI) ran
  `pytest tests/test_redis_feature_store.py` -> 14 passed in 25.32 s (0 skipped;
  6 SQLite/no-Redis + 8 live Redis). CLI smoke: disabled `DISABLED`, empty
  `OPERATIONAL` 0 keys, idempotent seed `APPLIED`->`DUPLICATE` (amount 120.5),
  read `FRESH` (age 2.066 s, lag 2.088 s, TTL 3597 s), clear refused without
  `--yes` and deleted 9 keys with it, read after clear `MISSING`. Batch scoring
  identity: real `AegisPipelineOrchestrator.run_account_investigation` on a fixed
  synthetic fixture with Phase 3 flags off vs on (closed Redis port) produced
  byte-identical stable scores/evidence; `test_event_outbox.py`,
  `test_event_producers.py`, `test_event_outbox_ingestion.py` -> 31 passed in
  102.79 s; `test_api_workflow_functions.py` -> 1 passed in 29.05 s (includes
  `feature_store` health block); Ruff and `py_compile` clean. No DB migration.
- **Flags/limits:** `EVENT_OUTBOX_TRANSACTION_ENABLED=false`,
  `REDIS_FEATURES_ENABLED=false`, `REDIS_FEATURES_READS_ENABLED=false`,
  `REDIS_FEATURE_TTL_SECONDS=604800`, `REDIS_FEATURE_STALE_SECONDS=300`,
  `REDIS_FEATURE_IDEMPOTENCY_TTL_SECONDS=604800`,
  `REDIS_FEATURE_KEY_PREFIX=aegis:feat`. Online features are shadow/diagnostic:
  scoring still uses batch-computed features and was not cut over to Redis.
  Single-host standalone Redis on synthetic data only; no Sentinel/Cluster,
  persistence/restart drill or production-volume benchmark. Per-transaction
  streaming is off by default and not benchmarked at 1.36M rows. Redis
  idempotency markers expire after the configured TTL (SQL `event_processed`
  remains the durable ledger); clear the tenant namespace before a full rebuild
  older than the marker retention. Velocity windows use Redis processing time
  against event timestamps.

---

## Phase 4 - Neo4j graph projection

Status: **IMPLEMENTED (unit/fake verified); live Neo4j runtime BLOCKED**

Goal: durable account/device/beneficiary graph, synchronized from events, with the
existing in-process graph checks preserved as a fallback.

Acceptance:
- [x] Nodes/relationships for accounts, devices, beneficiaries, transactions
  (`NEO4J` projection Cypher, tenant-namespaced keys, checkpoints) - verified
  against the in-memory fake driver.
- [x] Projection consumer is idempotent and tenant-scoped - fake-driver tests
  cover duplicate replay, tenant isolation, backfill, correction and rebuild.
- [x] Fan-in/fan-out/cycle queries return the same findings as the v2 detector on
  a fixed fixture - fixture parity and per-account cycle bounds tested on fake.
- [x] Feature-flagged; absence of Neo4j degrades to the current path, never 500 -
  `NEO4J_PROJECTION_ENABLED=false` fail-closed; unavailable graph falls back to
  in-process SQL detector with degraded marker.
- [ ] Live Neo4j server verification (real driver, constraints, real Cypher,
  production-volume backfill) - **blocked**: Docker Desktop daemon unavailable.

Evidence:
- `apps/api/app/services/neo4j_graph.py`, `scripts/neo4j_graph.py`
  (`status|backfill|findings|rebuild|correct|clear`), `events/outbox.py` hook,
  `api/v1/analytics_graph.py` read preference/fallback, `api/v1/system_health.py`
  `neo4j_graph` block, `tests/test_neo4j_graph.py` (**8 passed**, SQLite/fake),
  `tests/test_reconciliation.py` (count-only report + sanitized unavailable),
  `docker-compose.yml` optional `analytics` profile `neo4j` service (not started).
- Live runtime evidence: none (existing evidence in `docs/v3/evidence/` predates
  Phase 4).

Remaining: run `tests/test_neo4j_graph.py` and a real projection/backfill/findings
smoke against an isolated Neo4j 5.26 container when Docker Desktop is available;
record raw evidence under `docs/v3/evidence/`.

---

## Phase 5 - ClickHouse analytics projection

Status: **IMPLEMENTED (unit/fake verified); live ClickHouse runtime BLOCKED**

Goal: high-volume analytical reads (trends, cohorts, alert funnels) without loading
the OLTP database.

Acceptance:
- [x] Event and score tables with tenant/time ordering keys
  (`ReplacingMergeTree`, `(org_id, event_type, occurred_at, event_id)` and
  `(org_id, dataset, occurred_at, score_id)`), `FINAL` reads.
- [x] Idempotent inserts (dedupe by event id) and a replay/backfill path
  (`scripts/clickhouse_analytics.py --status|--schema|--backfill`; pre-insert
  event-id filtering and bounded `(occurred_at, event_id)` pages).
- [x] Analytics endpoints are flag-gated and return `503` with a clear reason when
  ClickHouse is absent (`CLICKHOUSE_ENABLED` + `CLICKHOUSE_READS_ENABLED`).
- [x] Parity test for aggregates between SQL outbox and ClickHouse on a fixture -
  fake-backend parity test plus reconciliation event-id/mismatch tests.
- [ ] Live ClickHouse 24.8 server verification (real DDL/HTTP/insert/backfill) -
  **blocked**: Docker Desktop daemon unavailable.

Evidence:
- `apps/api/app/services/clickhouse_analytics.py`,
  `apps/api/app/api/v1/analytics_clickhouse.py`, `scripts/clickhouse_analytics.py`,
  `events/outbox.py` hook, health `clickhouse` block,
  `tests/test_clickhouse_analytics.py` (**5 passed**, fake backend),
  `tests/test_reconciliation.py` (event-id parity/mismatch/unavailable/truncated),
  optional `docker-compose.yml` `analytics` profile `clickhouse` service.

Remaining: live DDL/backfill/read smoke against isolated ClickHouse; record raw
evidence. TimescaleDB remains a separate shadow store with no automatic cutover.

---

## Phase 6 - Stateful investigation engine

Status: **IMPLEMENTED (SQLite/API verified); live PostgreSQL/Compose unverified**

Goal: investigations that accumulate evidence across events and time, not one-shot
jobs.

Acceptance:
- [x] Entity state machine with explicit transitions and audit entries
  (`UNASSESSED -> NORMAL/MONITORED/SUSPICIOUS/HIGH_RISK/UNDER_INVESTIGATION/REVIEWED`
  with reversible transitions and `MULE_MONITORING_*` audit actions).
- [x] Evidence timeline is append-only and references event ids
  (`mule_evidence` unique per org/entity/event/type; no update/delete path).
- [x] Case linkage survives restarts; leases prevent double processing (expired
  lease reclaim; reload/case linkage tests).
- [x] No automatic freeze/close/money movement; every transition is analyst- or
  policy-explicit and reversible (policy assessment only suggests review states).
- [x] Tests for restart recovery, duplicate events, and tenant isolation.
- [x] Migration `0011_mule_monitoring` reversible round-trip on SQLite.
- [ ] Live PostgreSQL migration/API/worker runtime verification - **blocked**:
  Docker/PostgreSQL runtime unavailable.

Evidence: `apps/api/app/models/monitoring.py`,
`apps/api/app/services/mule_monitoring.py`, `apps/api/app/api/v1/monitoring.py`,
`apps/api/alembic/versions/0011_mule_monitoring.py`,
`tests/test_mule_monitoring.py` (**7 passed**), `tests/test_live_monitoring.py`
(snapshot/timeline reads monitoring evidence).

Remaining: run migration 0011 + API/worker tests on isolated PostgreSQL; verify
monitoring routes/UI in a live stack.

---

## Phase 7 - Live monitoring UI

Status: **IMPLEMENTED (Vitest + demo-mode Playwright + build verified); live-stack browser E2E unverified**

Goal: show stream health, lag, entity timelines, and investigation state honestly.

Acceptance:
- [x] Live/stream route with connection state, last event time, consumer lag -
  `/live-monitoring` page with snapshot polling, bounded SSE via header JWT,
  explicit connecting/streaming/reconnecting/polling fallback states.
- [x] Entity timeline fed by the event store, with empty/stale/error states -
  `GET /api/v1/live/entities/{entity_id}/timeline`, entity lookup form,
  empty/stale/error/DISABLED states; tenant-scoped whitelisted summaries only.
- [x] Demo mode remains explicit; no synthetic data presented as live - demo
  notice, queries suppressed, Playwright asserts no fabricated live telemetry.
- [x] 422/error formatting reuses `formatApiDetail`; Playwright covers route
  crash paths - stream/HTTP errors formatted via `formatApiDetail`/`getErrorMessage`;
  Playwright covers `/live-monitoring` demo path and smoke route; Vitest covers
  error/stale/empty/timeline states.
- [ ] Live-stack browser E2E (real API + SSE stream in browser against Postgres)
  - **blocked**: live stack unavailable; Playwright config runs demo mode only.

Evidence:
- Backend: `apps/api/app/services/live_monitoring.py`,
  `apps/api/app/api/v1/live_monitoring.py`, `tests/test_live_monitoring.py`
  (**4 passed**: disabled, tenant snapshot/no raw payload, timeline, API auth/
  tenant/SSE/error).
- Frontend: `apps/web/src/app/(dashboard)/live-monitoring/page.tsx`,
  `src/hooks/useLiveMonitoringStream.ts`, `src/lib/liveStream.ts`, nav/hooks/types;
  `apps/web/tests/unit/liveMonitoring.test.tsx` + `liveMonitoringStream.test.ts`
  (**12 passed**); full `npm test` **11 files / 62 tests passed**;
  `npx tsc --noEmit` clean; `npm run lint` **0 errors / 15 pre-existing warnings**;
  `npm run build` succeeded (route `/live-monitoring` static);
  Playwright `live-monitoring.spec.ts` + smoke `/live-monitoring` **2 passed**.

Remaining: live-stack Playwright run with real backend/SSE and feature flag on;
visual audit on 16 GB laptop profile. No investigation-state actions are surfaced
as automatic.

---

## Phase 8 - Security and tenancy for the event plane

Status: **IMPLEMENTED (unit/API verified); live runtime/security hardening unverified**

Goal: the controls that protect HTTP also protect events and projections.

Acceptance:
- [x] Every event carries and is validated against `org_id`; cross-tenant reads
  are impossible in tests - unified ingestion binds from service context,
  rejects/dead-letters mismatched `org_id`, tenant-scoped read APIs/tests.
- [x] Service-to-service authentication for producers/consumers (no shared ambient
  trust), secrets never in repo or logs - `aegis_sk_` one-time secret, salted
  HMAC-SHA256 keyed by `SECRET_KEY`, header credentials, scopes
  `ingest:write|events:read|events:consume`, expiry/rotation/revocation, admin
  routes, per-client rate limit.
- [x] Schema validation rejects unknown/incompatible versions with a dead-letter
  path - envelope registry validation + dead-letter with payload SHA-256 only.
- [x] Audit events are emitted for replay, projection rebuild, and admin actions -
  `PROJECTION_REBUILT`, `ANALYTICS_BACKFILL_REPLAYED`, `SERVICE_CLIENT_*`,
  `UNIFIED_INGESTION_*` audit actions tested.
- [x] Threat model documented; no compliance certification claimed -
  `docs/v3/THREAT_MODEL.md`.
- [ ] Live multi-service runtime verification and independent security review -
  **blocked** by unavailable Docker/live backends; dependency audit and full
  repository secret scan not run in this session.

Evidence:
- `apps/api/app/models/service_client.py`,
  `apps/api/app/services/service_auth.py`,
  `apps/api/app/services/unified_ingestion.py`,
  `apps/api/app/api/v1/service_clients.py`, `apps/api/app/api/v1/ingestion.py`,
  `apps/api/app/core/service_dependencies.py`,
  `apps/api/alembic/versions/0012_service_clients.py`,
  `tests/test_service_ingestion_security.py` (**8 passed**), `docs/v3/THREAT_MODEL.md`.
- Flags and env examples updated (`.env.example`, config); all default false.
  XRPL continuous events are additionally flag-gated by
  `XRPL_CONTINUOUS_EVENTS_ENABLED` and emit source `xrpl`; regression
  `tests/test_xrpl_continuous_events.py` **3 passed**, `test_xrpl_connector.py`
  **5 passed**, `test_event_outbox_ingestion.py` **9 passed**,
  `test_event_producers.py` **13 passed**.

---

## Phase 9 - Observability, benchmarks, and failure drills

Status: **IMPLEMENTED (fake-backed drills, SQLite metrics, real SQLite laptop benchmark); live infra drills unverified**

Goal: measurable claims only.

Acceptance:
- [x] Metrics: ingest rate, consumer lag, feature freshness, projection lag, error
  rate - added Prometheus gauges in `core/observability.py` and computed live in
  `/metrics`: `aegis_event_ingest_rate_per_minute`,
  `aegis_event_consumer_lag_seconds`, `aegis_event_outbox_pending|failed|dead_letter`,
  `aegis_event_error_rate`, `aegis_feature_store_*`,
  `aegis_neo4j_projection_lag_seconds`, `aegis_clickhouse_available`.
  `tests/test_phase9_metrics.py` **2 passed**.
- [x] Reproducible benchmark script (hardware, dataset, warm/cold, p50/p95) with
  raw output under `docs/v3/evidence/` - `scripts/benchmark_v3_event_plane.py`;
  real run 2026-12-18 on synthetic SQLite laptop profile produced
  `docs/v3/evidence/2026-12-18-v3-event-plane-benchmark.{md,json}` (warm/cold
  unified ingestion, simulator ticks, consumer single/batch drains, p50/p95,
  hardware/RAM/Python/SQLite). Synthetic dataset labelled; no fabricated metrics.
- [x] Failure drills: broker down, Redis down, Neo4j down, ClickHouse down, replay
  storm; each degrades explicitly and recovers - `tests/test_phase9_failure_drills.py`
  **5 passed** with fakes/failing callables, asserting PENDING/no published row,
  rollback of `event_processed`, sanitized error, retry recovery; replay storm
  15 duplicates/0 published/audited rebuild.
- [x] Tenant reconciliation CLI/report: `apps/api/app/services/reconciliation.py`
  + `scripts/reconcile_v3.py` with explicit `OK|MISMATCH|INCOMPLETE|ERROR`,
  per-store `OK|MISMATCH|UNAVAILABLE|INCOMPLETE|DISABLED`, sanitized CLI errors;
  `tests/test_reconciliation.py` **5 passed**.
- [ ] Failure drills against live Kafka/Redis/Neo4j/ClickHouse services and
  production-volume benchmark - **blocked**: Docker/live backends unavailable;
  live Redis/Neo4j/ClickHouse/Kafka evidence not produced.

---

## Phase 10 - Release and readiness verdict

Status: **PARTIAL / release verdict NOT READY for full v3 runtime (blocked on live infrastructure verification)**

Acceptance:
- [x] All prior phases either VERIFIED or explicitly BLOCKED with a reason -
  Phases 0-3 retain recorded evidence; Phases 4-9 are implemented with
  SQLite/fake/unit verification and explicit live-runtime blockers (Docker daemon
  unavailable). No unverified runtime claim is labelled VERIFIED.
- [ ] Windows / RTX 4050 6 GB / 16 GB runbook tested in the supported profile -
  the SQLite/CPU laptop profile was exercised (focused suites, Vitest, Playwright
  demo, Next build, benchmark on 15.71 GiB RAM host); the GPU/RTX 4050 path and
  full optional-service Compose profile were not run.
- [x] Rollback plan for every migration and flag - `docs/v3/RELEASE_AND_ROLLBACK.md`
  updated for migrations 0011-0014 and all new flags (disable flag; optional
  projections are derived/rebuildable; downgrade additive tables only after
  backup).
- [x] Final evidence-based verdict written - `docs/v3/UPGRADE_STATUS_AUDIT.md`
  contains the previous-vs-current 21-component re-audit with honest verdicts,
  test/evidence references and blockers.

---

---

## 2026-12-18 live runtime verification closure

Docker Desktop was started and isolated disposable services were run sequentially
(PostgreSQL 16.14, TimescaleDB 2.32.3, Redis 7.4.9, Neo4j 5-community, ClickHouse 24.8,
Redpanda 24.2.7) and removed afterwards; unrelated containers were untouched. Live evidence
is under `docs/v3/evidence/2026-12-18-*` and the independent updated re-audit/verdict is
`docs/v3/FINAL_COMPLETION_REPORT.md` (development readiness on isolated stack: verified;
staging/production readiness: NOT READY due external blockers).

| Phase | Updated status | Live evidence |
| :--- | :--- | :--- |
| 4 Neo4j | VERIFIED live (unit + real server) | `live-neo4j-integration.log` 2 passed, pipeline + failure fallback/backfill |
| 5 ClickHouse | PARTIAL (live projection/backfill verified; broader endpoints remain) | `live-clickhouse-integration.log` 1 passed, failure drill backfill/reconciliation |
| 6 Mule monitoring | VERIFIED live (backend/API + risk-history UI) | pipeline monitoring states/evidence; risk history live Playwright |
| 7 Live monitoring UI | VERIFIED live (no demo/mocks) | `web-playwright-live.log` 1 passed; screenshots |
| 8 Security/tenancy | VERIFIED live locally; staging hardening pending | pipeline isolation tests, secret scan 0 findings, pip-audit/npm audit 0 known vulnerabilities in API/venv (torch CUDA skipped) |
| 9 Observability/reconciliation/drills | VERIFIED live on disposable stack | failure drills, ML outage, API restart, reconciliation mismatch/rebuild JSON |
| 10 Release readiness | Development verified; staging NOT READY | `RELEASE_READINESS.md`, `FINAL_COMPLETION_REPORT.md`; staging/backup/WORM/CI/XRPL Testnet/licensed data/GPU remain blocked |

Post-live implementation fixes: unified ingestion persists Transaction/Account rows in the
same transaction as the outbox event; continuous ML maps payloads to dataset schemas;
Redis schema v2 rolling windows/statistics/counterparty/reactivation/completeness + offline
parity CLI; account risk-history endpoint/UI; `/simulator` UI; Kafka async `partitions_for`
fix; `filelock==4.3.0` / `setuptools==84.1.0` pins. New docs:
`ARCHITECTURE.md`, `API_REFERENCE.md`, `DEPLOYMENT_GUIDE.md`, `STREAMING_PIPELINE.md`,
`FEATURE_ENGINE.md`, `NEO4J_GRAPH_MODEL.md`, `CLICKHOUSE_ANALYTICS.md`, `SIMULATOR_GUIDE.md`,
`DATABASE_MIGRATION.md`, `DISASTER_RECOVERY.md`, `BENCHMARK_RESULTS.md`,
`KNOWN_LIMITATIONS.md`, `RELEASE_READINESS.md`, `FINAL_COMPLETION_REPORT.md`.

---

## Known blockers / decisions needed

1. **Docker daemon lifecycle on this host.** Docker Desktop was not running at first in
   this session (`docker info` failed; local service ports closed); it was started for live
   verification and disposable services were run and removed. Compose optional profiles
   (`analytics`: Neo4j + ClickHouse; `streaming`: Redpanda) are configured and services were
   verified individually, but the full `docker compose --profile ... up` lifecycle was not
   exhaustively run. Optional Compose profiles require explicit
   `NEO4J_PASSWORD`/`CLICKHOUSE_PASSWORD` env values (no committed default); `.env.example`
   leaves them blank. Start Docker Desktop or provide isolated/staging endpoints for
   staging verification and backup/restore/WORM checks.
2. **Laptop profile.** Running all optional services simultaneously on 16 GB is
   not realistic. The default Compose profile remains Postgres + Redis + ML +
   API/worker/beat + web + prometheus; Neo4j/ClickHouse/Redpanda are opt-in
   profiles, and all v3 feature flags default `false`. Validated in this session:
   SQLite/CPU profile only, not the optional-service stack.
3. **Scope / branch state.** v3 remains a multi-phase build on
   `fix/audit-findings-v1`; work is uncommitted, not pushed, and not merged to
   `main`. TimescaleDB remains a shadow store with no automatic authoritative
   cutover. No compliance certification, no autonomous account freeze/payment,
   and no synthetic data presented as live/customer evidence.

---

## Final Hardening Phase (2026-12-18) - Closure Re-Audit

**Final verdict:** `CONDITIONAL STAGING READY` (local candidate verified for isolated staging
after host prerequisites; production NOT READY; no banking-grade claim). See
`FINAL_HARDENING_TRACKER.md` (H-01..H-16), `FINAL_RELEASE_READINESS.md`,
`STAGING_RELEASE_GATE.md`, `STAGING_DEPLOYMENT_GUIDE.md` and `KNOWN_LIMITATIONS.md`.

### Closed in final phase

- **Kafka application consumer group (H-01 PASS):** business consumer, retries/sanitized DLQ,
  manual offsets, lag metric/status, rebalance listener, worker task, CLI, config flags,
  optional `Dockerfile.kafka`/`kafka-consumer` service; unit 4 passed + live Redpanda 1 passed;
  broker interruption/restart recovery PASS.
- **Redis features v3 + AOF (H-02 PASS):** currency/cold-start/derived features + parity;
  live 15 passed; AOF restart persistence PASS.
- **ClickHouse analytics (H-04 PASS):** 9 endpoints total (added throughput, volume,
  risk distribution, alert trends, investigation summary, projection health); unit + live CH
  parity tests passed.
- **Alert/case/evidence + functional audit (H-03/H-05/H-16 PASS):** continuous ML alert dedup,
  deep escalation idempotency, case/evidence tests; live browser audit of production Next.js
  standalone + real FastAPI across 14/14 routes and 6/6 interactions with 0 page/console
  errors and 0 unexpected 5xx (`2026-12-18-live-dashboard-audit.json`).
- **Model validation (H-06 PASS_WITH_FINDINGS):** 13 tabular artifacts re-scored, 0 failed,
  0 hard label/ID leakage, parity max 4.9e-7; PaySim balance-feature/stale-metadata findings
  and composite not-recomputed declared; no real-bank validation.
- **Database integrity/backup restore (H-07 PASS):** PostgreSQL 16 constraints/FK/unique/
  tenant/audit chain verified; real `pg_dump -Fc` + `pg_restore` 0 rows lost, digests/Alembic/
  chain hashes identical. TimescaleDB remains shadow-only.
- **Docker profiles (H-08 PASS_WITH_HOST_LIMIT):** base + all named profiles config valid;
  healthchecks/resource limits/grace periods; fixed Neo4j `NEO4J_PASSWORD` strict-config
  crash and 1 GB limit restart loop; `graph` profile lifecycle start/healthy/query/restart/down
  verified; other heavy optional lifecycles not run (~1.9 GB free RAM).
- **GPU (H-09 PASS):** real RTX 4050 CUDA vs CPU: XGBoost 2.34x, GNN 1.20x, transformer 3.77x;
  parity <=5.07e-6; VRAM <=24 MB peak reserved.
- **Security (H-10 PASS_WITH_GAPS):** Bandit/ruff SAST 0, secret scan 0, pip-audit 0, npm prod
  audit 0, SBOMs; 21 dev-tool npm advisories and no container scan/pentest remain.
- **Recovery (H-11 PASS):** 4/4 new drills (PostgreSQL outage/restart, Redpanda interruption/
  consumer restart, outbox crash lease recovery, Ollama fallback + SSRF block) plus prior drills.
- **XRPL (H-12 PASS):** live read-only Testnet RPC poll/cursor/dedupe/unified ingestion/outbox/
  WebSocket/stream/reconnect; fixed cursor range clamp bug + unit test (XRPL tests 9 passed).
- **Performance (H-13 PASS_WITH_LIMITS):** sustained 10 & 25 TPS, 50/100/250 not sustained
  (producer plateau ~32-33 TPS) but all drained with 0 loss; 1000 TPS not supported/claimed.
- **CI/docs (H-14/H-15):** workflows updated and local equivalents passed; all required v3
  reports created; working tree remains uncommitted.

### Local CI-equivalent results

- Backend focused suites: **83 passed, 11 skipped** in 251.64 s
  (`logs-2026-12-18/local-ci-backend-tests.log`; skips are live-service env-gated tests
  verified separately in their live logs).
- Ruff `E4,E7,E9,F` across `apps/api`, `ml`, `scripts`, `tests`: **All checks passed** after
  removing 21 unused imports/variables (15 safe auto-fixes + 6 manual fixes); Ruff `S`
  (`--ignore S110,S112`) on `apps/api/app ml`: **All checks passed**.
- Frontend: ESLint **0 errors / 15 pre-existing warnings**; Vitest **13 files / 69 tests
  passed**; `tsc --noEmit` **exit 0** (`logs-2026-12-18/local-ci-web-{lint,vitest,tsc}.log`).
- Hosted GitHub Actions: not executed (unavailable in this session).

