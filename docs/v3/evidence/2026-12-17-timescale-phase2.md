# Phase 2 - TimescaleDB time-series store verification

- Date: 2026-12-17 local (run window `2026-12-16T19:48:12Z` to
  `2026-12-16T19:50:36Z`, 144.2 s)
- Branch / commit: `fix/audit-findings-v1`, Phase 2 commit (parent `30b4144`);
  local only, not pushed or merged
- Host: Windows laptop reference profile (Intel i5-12450H, 16 GB RAM), Docker
  Desktop Linux engine 29.9.3, Compose 5.7.0
- Data: synthetic, 7 transactions for tenant A across 3 UTC days / 3 accounts and
  1 transaction for tenant B; no customer data, no secrets in this directory
- Profiles / flags verified: default flags `TIMESCALE_ENABLED=false`,
  `TIMESCALE_READS_ENABLED=false`; optional Compose override
  `docker-compose.timescale.yml`; base `docker-compose.yml` unchanged
- Raw report: `2026-12-17-timescale-phase2.json`
- Reproducer: `harness/timescale_phase2.py`

Exact command (caller supplies a temp env file containing `DB_USER`,
`DB_PASSWORD`, `DB_NAME`; the temp file is never committed):

```powershell
python docs/v3/evidence/harness/timescale_phase2.py `
  --env-file <temp-env-file> `
  --report docs/v3/evidence/2026-12-17-timescale-phase2.json
```

The harness also runs `scripts/migrate_database.py`, `scripts/timescale_backfill.py`
and `pytest tests/test_timescale_timeseries.py` against each isolated database.

## 1. Timescale override profile (`aegis_p2_verify`, loopback `127.0.0.1:55433`)

Compose files: `docker-compose.yml` + `docker-compose.timescale.yml` + a temp
loopback-only port override. The override swaps the `postgres` service image to
`timescale/timescaledb-ha:pg16` and gives it its own `timescale_data` volume
(`/home/postgres/pgdata`). The base `postgres` service remains
`pgvector/pgvector:pg16` and is untouched.

- Server: PostgreSQL `16.16 (Ubuntu 16.16-1.pgdg22.04+1)`.
- The Timescale HA image ships **both** extensions: `timescaledb=2.32.3`,
  `timescaledb_toolkit=1.30.0`, and `vector` available `1.0.0`. The harness ran
  `CREATE EXTENSION IF NOT EXISTS vector` successfully and read back
  `vector=1.0.0`; there is no extension split on this profile.
- The image initialises with a temporary server during init scripts; the harness
  now requires the container health to stay `healthy` for 10 s before running
  migrations (see section 5).

### Migration `0010_timescale_timeseries` (upgrade)

- `python scripts/migrate_database.py --target head` exited 0; Alembic version
  `0010_timescale_timeseries`; 25 public tables (the 22 existing v2/Phase-1
  tables plus three Phase 2 tables). `transactions` is unaltered and remains
  the source of truth.
- Hypertable `timeseries_transactions`: 1 time dimension
  (`timestamp`, `timestamp with time zone`), compression enabled; the table is
  keyed by tenant + transaction + time (`PRIMARY KEY (org_id, transaction_id,
  timestamp)`) with `(org_id, timestamp DESC)` and
  `(org_id, sender_account_id, timestamp DESC)` indexes.
- Compression settings: `segmentby = org_id`, `orderby = timestamp DESC`.
- Policy jobs: `policy_compression` on `timeseries_transactions` (compress after
  7 days, schedule 12 h), `policy_retention` on `timeseries_transactions`
  (drop after 365 days, schedule 1 day), and
  `policy_refresh_continuous_aggregate` on
  `timeseries_daily_entity_features` (start offset 30 days, end offset 1 hour,
  schedule 1 hour).
- Continuous aggregate `timeseries_daily_entity_features`
  (`materialized_only=true`): daily `count`, `sum`, `avg`, `max`, `min` of
  `amount` per `(org_id, sender_account_id)` bucket.
- Backfill checkpoint tables `timeseries_backfill_state` and
  `timeseries_backfill_chunks` created.

### Reversibility and data preservation

- With 8 OLTP `transactions` rows present (7 tenant A + 1 tenant B),
  `python scripts/migrate_database.py --downgrade -1` exited 0:
  Alembic version `0009_event_outbox`, 22 tables, no `timeseries_*` tables,
  no hypertables, no continuous aggregates, **0 remaining policy jobs**, and
  **8/8 `transactions` rows preserved**.
- `python scripts/migrate_database.py --target head` then exited 0 and recreated
  the three tables, hypertable, policies and continuous aggregate at
  `0010_timescale_timeseries`.

### Live tests and backfill / query parity

- `pytest tests/test_timescale_timeseries.py` against the live database:
  **3 passed in 7.85 s** (SQLite guarded-no-op migration round-trip, SQLite
  fail-closed helpers, and the live Timescale test which itself covers chunks,
  resume, idempotency, tenancy, parity, continuous aggregate and the live
  downgrade/re-upgrade round-trip).
- Backfill CLI on tenant A's 7 synthetic rows (tenant B's 1 row must not leak):

| Step | Command flags | Result |
| :--- | :--- | :--- |
| Partial | `--org-id <A> --chunk-size 2 --max-chunks 2 --restart` | `IN_PROGRESS`, 4 rows copied, 2 chunks; parity `false` as expected with only 4/7 rows shadowed |
| Resume | `--org-id <A> --chunk-size 2` | `COMPLETED`, 7 rows copied, 2 more chunks (chunks 3-4); parity `true` |
| Idempotent rerun | `--org-id <A> --chunk-size 2` | `COMPLETED`, 0 chunks processed, 7 rows copied; no duplicates |
| Verify | `--org-id <A> --verify-parity` | parity `true`, continuous aggregate `match=true` |

- Chunk log (4 chunks, per-chunk row count + SHA-256 checksum recorded in
  `timeseries_backfill_chunks`):
  `1|rows=2|checksum=f9a36113575f`, `2|rows=2|checksum=2b8d162deb43`,
  `3|rows=2|checksum=67ea0e3cfb99`, `4|rows=1|checksum=b9ef77be7970`;
  last chunk full checksum `b9ef77be79702da09068ca2496c05521beed77289a79882fed00eda4585b5929`.
- Query parity (OLTP `transactions` vs `timeseries_transactions`) for tenant A:
  - totals match: 7 tx, total `1486.740000`, avg `212.391429`, max `999.990000`,
    min `1.000000` on both;
  - hourly sender velocity matches: 6 buckets on both;
  - daily entity features match: 5 entity-day rows on both;
  - refreshed daily continuous aggregate matches OLTP-derived features:
    `match=true`, 5 aggregate rows.
- Tenant isolation: `timeseries_transactions` rows for tenant B = **0** after
  tenant A's backfill; the backfill state key is per-tenant
  (`transactions:<org_id>`).
- `scripts/timescale_backfill.py --status-only` reported `available=true`,
  `extension_version=2.32.3`, hypertable/compression/retention/continuous
  aggregate all `true`, with both feature flags still `false`.

## 2. Base Postgres profile (`aegis_p2_plain`, loopback `127.0.0.1:55434`)

Compose files: base `docker-compose.yml` only + temp loopback port override (no
Timescale override).

- Image `pgvector/pgvector:pg16`, PostgreSQL `16.16 (Debian 16.16-1.pgdg12+1)`.
- Available extensions in this image: `vector` only; `timescaledb` is not
  available/installable.
- `migrate_database.py --target head` exited 0 and stamped
  `0010_timescale_timeseries` with **22 tables, 0 `timeseries_*` tables** - the
  guarded no-op path, so the existing core Postgres profile keeps working.
- `--downgrade -1` to `0009_event_outbox` and re-upgrade to
  `0010_timescale_timeseries` both exited 0.

## 3. SQLite dev/test guard

- `tests/test_timescale_timeseries.py` runs migration head -> downgrade 0009 ->
  head on SQLite (asserting no `timeseries_*` tables and intact v2 tables) plus
  fail-closed `TimescaleUnavailable` checks; passes without Docker or any
  `AEGIS_TEST_TIMESCALE_URL`.
- Targeted local regression with the ML `.venv` (Python 3.12):
  `pytest tests/test_timescale_timeseries.py tests/test_event_outbox.py
  tests/test_ja3_signal.py` -> **14 passed, 1 skipped in 63.23 s** (live test
  skipped without `AEGIS_TEST_TIMESCALE_URL`).
- `ruff check` passed on all new/modified Python files.

## 4. Cleanup

Both isolated projects were removed with
`docker compose -p <project> ... down -v --remove-orphans`. The harness reports
`exit_code=0`, `project_containers_remaining=false` for both; no `aegis_*`
containers or `aegis_p2*` volumes remain. Unrelated pre-existing containers were
not touched.

## 5. Defects, failed attempts and fixes

- **First harness attempt failed** during the fresh migration with an Alembic
  error while creating a baseline table. The Timescale HA image starts a
  temporary init server that can report `healthy` before the final cluster
  restarts. The harness originally proceeded on the first `healthy` poll; a
  second identical run passed (127.3 s) and the harness was then hardened to
  require 10 s of continuous `healthy` status before any migration. The final
  run above (144.2 s) used the hardened harness and passed. The raw log of the
  first failed attempt was overwritten by the second run's output and is not
  claimed as preserved; the failure was a harness startup race in the image
  init, not reproduced after hardening.
- **`autocommit_block()` inside the async Alembic migration context failed**;
  a transaction-rollback probe and the successful full run showed TimescaleDB
  2.32 / PG 16.16 accepts the hypertable/cagg/policy DDL inside Alembic's
  PostgreSQL transaction, so the migration uses plain `op.execute(...)` and
  `env.py` was left unchanged.
- **Live test caught a backfill SQL bug**: the `INSERT` used a literal
  `"timestamp"` in `VALUES` instead of the `:timestamp` bind parameter. Fixed
  in `app/services/timescale.py`; the live test then passed.
- **Live test caught a continuous-aggregate refresh constraint**:
  `CALL refresh_continuous_aggregate(...)` cannot run inside a transaction.
  `refresh_daily_entity_features` now commits and runs the `CALL` on a separate
  AUTOCOMMIT connection from the session's `AsyncEngine`.
- The live pytest was restructured so Alembic's own `asyncio.run` (downgrade /
  re-upgrade) runs outside the test's event loop, and all seeded/database work
  for a phase shares one event loop.

## 6. Caveats / not claimed

- This is single-host Docker Desktop verification on a 7-row synthetic fixture,
  not a production-volume, compression-ratio, retention or benchmark claim.
  Compression/retention policies were verified as configured jobs; no aged
  chunks were compressed or dropped during this run.
- `TIMESCALE_ENABLED` and `TIMESCALE_READS_ENABLED` exist and default to
  `false`, and `scripts/timescale_backfill.py` / `app/services/timescale.py`
  are the only consumers. The v2 API request path is **not** routed to the
  hypertable, ingestion does not live dual-write to it, and a read cutover was
  **not** exercised; the shadow store is populated by the resumable backfill.
- Downgrade drops the shadow tables and their data (the OLTP `transactions`
  table is preserved); operators must take a backup before running it in any
  non-synthetic environment.
- The base `pgvector/pgvector:pg16` profile was verified for Postgres service
  startup + migrations here; the full 9-service stack on that base profile was
  verified separately in Phase 1b and was not re-run for Phase 2.
- GitHub-hosted CI was not run from this offline session.
