# AEGIS v3 - Streaming Simulator Guide

The simulator replays deterministic fixture or generated synthetic transactions through
unified ingestion so the real outbox/feature/graph/ML/monitoring path is exercised.
**All simulator data is synthetic/replay only and never customer evidence.** It never
freezes accounts or moves money.

## Flags and API

`SIMULATOR_ENABLED=true` and `UNIFIED_INGESTION_ENABLED=true`; scheduler ticks require
`EVENT_OUTBOX_ENABLED=true` and `EVENT_OUTBOX_CONSUMER_ENABLED=true` (Celery beat task
`aegis.tick_simulators`).

- `POST /api/v1/simulator/runs` body: `name`, `mode` (`historical|accelerated|synthetic|continuous`),
  optional `tps`, `speed`, `batch_size`, `total_events`, `fixture_records` (bounded 5000).
- `GET /api/v1/simulator/status`, `GET /api/v1/simulator/runs[/{run_id}]`.
- `POST /api/v1/simulator/runs/{id}/tick` emits one bounded batch and advances durable
  `cursor`/`emitted_events`.
- `POST /api/v1/simulator/runs/{id}/pause|resume|stop` and `/controls`
  (`tps`, `speed`, `batch_size`). Terminal STOPPED/COMPLETED runs reject controls (409).
- FAILED ticks (e.g. backend failure) preserve the checkpoint, store only the exception
  class in `last_error`, emit `SIMULATOR_RUN_FAILED`, and can be explicitly resumed.

## Modes and time semantics

- `historical`: replays fixture event timestamps as-is.
- `accelerated`: compresses fixture span by `speed` and anchors to run start so event
  time and arrival time (`created_at`) remain distinct.
- `synthetic`/`continuous`: deterministic synthetic transactions paced by `tps`/`speed`.

Runs are tenant-scoped; all starts/ticks/pauses/resumes/stops/controls append audit
events (`SIMULATOR_*`).

## UI

`/simulator` (nav Pipeline & Config) shows status/backpressure/counts, start-run form,
and tenant runs with Tick/Pause/Resume/Stop/Apply controls. Demo mode suppresses live
queries and fabricates no runs.

## Verification (2026-12-18)

- `tests/test_simulator_stream.py` 4 passed; unit UI tests 5 passed.
- Live browser E2E created a real run, paused and stopped it through `/simulator`
  against the real API/PostgreSQL (no demo mode): `web-playwright-live.log` 1 passed.
- Live SQLite laptop benchmark: 200 continuous synthetic events in 8 ticks, 217 outbox
  rows, all published, 0 dead letters (`2026-12-18-v3-event-plane-benchmark.{md,json}`).
