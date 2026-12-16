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

1. **Docker daemon lifecycle on this host.** Docker Desktop was started for the
   Phase 1b Compose closure (engine 29.9.3, Compose 5.7.0) and Compose is now
   verified for the Phase 1b stack. `com.docker.service` itself may still report
   Stopped while the Desktop backend runs, and the daemon is not guaranteed to be
   running after a reboot; start Docker Desktop before any later Compose-based
   phase. Timescale, Neo4j and ClickHouse are not yet implemented or verified;
   implementation can proceed with contract tests and flag-gated adapters, but
   those phases still need a running runtime (local Docker or a remote endpoint)
   to reach `VERIFIED`.
2. **Laptop profile.** Running all four new services simultaneously on 16 GB is not
   realistic. The plan must define a minimal profile (e.g. SQLite/Postgres + outbox +
   Redis) and optional profiles for Kafka/Neo4j/ClickHouse.
3. **Scope.** v3 is a multi-phase build, not a single change. Each phase lands behind
   a flag with its own migration and tests; no phase replaces the working v2 path.
