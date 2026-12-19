# AEGIS v3 Phases 4-9 unit/fake-backend evidence (2026-12-18)

**Branch:** `fix/audit-findings-v1` (baseline `296ef8d`, uncommitted working tree)  
**Environment:** Windows 11, Python 3.12.14 (`.venv`), SQLite 3.53.1, Node 24.17.0 /
npm 11.13.0, Next.js 16.5.0; ~15.7 GiB RAM total.  
**Scope:** Isolated SQLite / fake-backend / demo-mode checks only. **No live Neo4j,
ClickHouse, Kafka/Redpanda, PostgreSQL, Redis or TimescaleDB runtime was contacted**
(Docker Desktop daemon was unavailable). No licensed/customer dataset was used.

Each Python command was run as a separate, bounded pytest process:

`.\.venv\Scripts\python.exe -m pytest <file> -q --no-header -p no:cacheprovider --tb=short`

Raw logs are in `docs/v3/evidence/logs-2026-12-18/`.

## Backend suites (all passed)

| Suite | Result | Raw log |
| :--- | :--- | :--- |
| `tests/test_neo4j_graph.py` | 8 passed | `test_neo4j_graph.log` |
| `tests/test_clickhouse_analytics.py` | 5 passed | `test_clickhouse_analytics.log` |
| `tests/test_mule_monitoring.py` | 7 passed | `test_mule_monitoring.log` |
| `tests/test_service_ingestion_security.py` | 8 passed | `test_service_ingestion_security.log` |
| `tests/test_simulator_stream.py` | 4 passed | `test_simulator_stream.log` |
| `tests/test_continuous_ml.py` | 4 passed | `test_continuous_ml.log` |
| `tests/test_kafka_transport.py` | 6 passed | `test_kafka_transport.log` |
| `tests/test_live_monitoring.py` | 4 passed | `test_live_monitoring.log` |
| `tests/test_xrpl_continuous_events.py` | 3 passed | `test_xrpl_continuous_events.log` |
| `tests/test_reconciliation.py` | 5 passed | `test_reconciliation.log` |
| `tests/test_phase9_metrics.py` | 2 passed | `test_phase9_metrics.log` |
| `tests/test_phase9_failure_drills.py` | 5 passed | `test_phase9_failure_drills.log` |
| `tests/test_timescale_timeseries.py` | 2 passed, 1 skipped (live Timescale URL unset) | `test_timescale_timeseries.log` |

Regression suites run after the new changes:

| Suite | Result | Raw log |
| :--- | :--- | :--- |
| `tests/test_event_outbox.py` | 9 passed | `test_event_outbox.log` |
| `tests/test_event_outbox_ingestion.py` | 9 passed | `test_event_outbox_ingestion.log` |
| `tests/test_event_outbox_lifecycle.py` | 22 passed | `test_event_outbox_lifecycle.log` |
| `tests/test_event_outbox_recovery.py` | 4 passed | `test_event_outbox_recovery.log` |
| `tests/test_event_outbox_scoring.py` | 6 passed | `test_event_outbox_scoring.log` |
| `tests/test_event_producers.py` | 13 passed | `test_event_producers.log` |
| `tests/test_xrpl_connector.py` | 5 passed | `test_xrpl_connector.log` |
| `tests/test_security_and_observability.py` | 2 passed | `test_security_and_observability.log` |
| `tests/test_api_workflow_functions.py` | 1 passed | `test_api_workflow_functions.log` |

Migration tests originally upgraded to Alembic `head` and asserted their own
revision; after adding `0013_simulator_runs` and `0014_continuous_ml` they were
updated to target their own revision explicitly (`0010`, `0011`, `0012`, `0014`)
so they remain isolated and future-proof. They all pass on SQLite; the live
PostgreSQL migration path for 0011-0014 is **not** verified here.

## Frontend checks (`apps/web`)

| Command | Result | Raw log |
| :--- | :--- | :--- |
| `npx tsc --noEmit` | exit 0 (no output) | — |
| `npm run lint` | exit 0; 0 errors, 15 pre-existing warnings (none in new live-monitoring files) | `web-lint.log` |
| `npm test -- --reporter=dot` | 11 files / 62 tests passed (12 new live-monitoring tests) | `web-vitest.log` |
| `npm run build` | success; route `/live-monitoring` generated | `web-build.log` |
| `npx playwright test --reporter=line` | 20 passed (demo mode; includes new live-monitoring route/spec) | `web-playwright.log` |

Live-stack browser E2E with real JWT/SSE/PostgreSQL was not run; Playwright uses
`NEXT_PUBLIC_DEMO_MODE=true` with demo mocks, and the live-monitoring page
explicitly suppresses live queries and displays a demo notice in that mode.

## Phase 9 benchmark (real SQLite laptop-profile run)

- Script: `scripts/benchmark_v3_event_plane.py`
- Command: `.\.venv\Scripts\python.exe scripts\benchmark_v3_event_plane.py --repeat 7 --events 200 --batch-size 25 --single-samples 40`
- Raw output: `docs/v3/evidence/2026-12-18-v3-event-plane-benchmark.json` and `.md`
- Dataset: deterministic synthetic transactions generated in-script (**not**
  customer or licensed data). Hardware/dataset/warm-cold/p50/p95 are recorded in
  the output; metrics are host-specific SQLite laptop-profile measurements, not
  capacity claims for Postgres/Neo4j/ClickHouse/Kafka.

## Explicit limitations

- Docker Desktop daemon unavailable: no live Neo4j 5.26, ClickHouse 24.8,
  Redpanda/Kafka, PostgreSQL 16 or Redis 7 verification; optional Compose profiles
  (`analytics`, `streaming`) were not started.
- GitHub-hosted CI, external WORM/S3 Object Lock, licensed datasets and a live
  XRPL Testnet run were not available.
- No compliance certification, production-readiness or autonomous-action claim is made.
