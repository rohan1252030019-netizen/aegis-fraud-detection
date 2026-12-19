# Phase 1b closure — fresh full regression

Commit: `fffefe2` (code + migrations under test; evidence docs added after)
Dates: sweep 2026-12-15, reruns/CI-ignored ML files 2026-12-16
Hardware: Intel Core i5-12450H, 16 GB RAM, Windows 11, CPU only (no CUDA)
Python: system **3.13.14** (backend/event-plane/PostgreSQL); ML `.venv` **3.12.14**
Node: **24.17.0**
Database: SQLite for the suite; isolated PostgreSQL 16.16 for the PostgreSQL integration file
Broker: Redis 7.0.15 + Celery 5.6.3 in WSL2 for the separate live suite

Command shape (one fresh process per file, Windows asyncio isolation):

```powershell
$env:PYTHONPATH="<root>;<root>\apps\api"
$env:CUDA_VISIBLE_DEVICES=""
$env:PYTHONDONTWRITEBYTECODE="1"
$env:AEGIS_TEST_POSTGRES_URL="postgresql+asyncpg://.../aegis_verify_20261215?ssl=disable"
python -u -m pytest <file> -q --tb=short --timeout=900 -p no:cacheprovider
```

The sweep ran all **71** `tests/test_*.py` files, including the ten files listed
as ignored by the CI core job, so the exclusions are measured rather than assumed.
Raw structured output: `2026-12-15-regression-results.json`. Selected raw logs:
`logs-2026-12-15/`.

## Raw sweep totals

| Metric | Value |
| :--- | ---: |
| Test files | 71 |
| Files passed | 61 |
| Files failed/errored | 10 |
| Tests passed | 396 |
| Assertion failures | 0 |
| Collection errors | 8 |
| Skipped | 0 |
| Deselected (`perf` marker) | 3 |
| Sweep wall time | 3,232.6 s (53 m 53 s) |

The 3 deselected tests are the repository's perf smoke markers:
`tests/test_tc_full_matrix.py` (2) and the wide-CSV parameter of
`tests/test_upload_background_job.py` (1), excluded by `pytest.ini`'s
`-m "not perf"` default. They were not run.

## Failures and their disposition

| File | Raw result | Cause | Follow-up | Final |
| :--- | :--- | :--- | :--- | :--- |
| `test_batch_scoring.py` | collection error | `ModuleNotFoundError: pandera` in system 3.13 | `.venv` 3.12 run | **6 passed** (33.78 s) |
| `test_stage0_utils.py` | collection error | `pandera` absent | `.venv` run | **4 passed** (27.36 s) |
| `test_stage1_baf.py` | collection error | `pandera` absent | `.venv` run | **1 passed** (2.77 s) |
| `test_stage2_paysim.py` | collection error | `pandera` absent | `.venv` run | **2 passed** (7.74 s) |
| `test_stage3_ieee_cis.py` | collection error | `pandera` absent | `.venv` run | **2 passed** (4.91 s) |
| `test_stage4_ibm_aml.py` | collection error | `pandera` absent | `.venv` run | **1 passed** (51.46 s) |
| `test_stage5_api.py` | collection error | `pandera` absent | `.venv` run | **1 passed** (31.05 s) |
| `test_training_serving_parity.py` | collection error | `pandera` absent | `.venv` run | **partial**: BAF parity passed; replay parametrizations hung >29 min, terminated; direct realtime test not reached (5 tests uncompleted) |
| `test_distributed_jobs.py` | terminated after 325 s | known Windows asyncio `socketpair` hang (no CPU progress) | standalone rerun | **5 passed** (65.80 s) |
| `test_security_b5.py` | timed out after 929 s | same Windows `socketpair` hang in `_fallback_socketpair` → `accept` | standalone rerun | **15 passed** (26.93 s) |

All eight `pandera` files are in the CI core job's ignore list. The CI job also
ignores `test_postgresql_integration.py` and
`test_data_download_and_verify.py`; both ran successfully in this sweep
(**2 passed** and **5 passed**) because PostgreSQL/data fixtures were available.

## Accounting

- **Non-CI files:** raw sweep 389 passed (396 minus the 7 CI-ignored tests that
  ran) + 20 standalone rerun tests = **409 passed, 0 failed, 3 perf deselected**.
  This matches the prior baseline's 409 non-CI tests, now re-established on this
  commit rather than reused.
- **CI-ignored files:** 7 passed in the sweep (PostgreSQL 2, data download 5),
  17 passed on `.venv` (batch scoring 6 + stage0–5 11), and 1 BAF parity test
  passed on `.venv` = **25 passed**. The remaining 5 training/serving replay
  checks were not completed because the `.venv` run hung; this is the only
  unclosed regression item and it is a CI-ignored file.
- **Overall:** 434 passed, 0 assertion failures, 3 deselected, 5 CI-ignored
  tests uncompleted. No failure is attributed to the event-outbox or PostgreSQL
  changes.

## Static analysis

`ruff check --select E4,E7,E9,F apps/api ml scripts tests` → **All checks
passed** (`logs-2026-12-15/ruff-final.txt`).

## Web (`apps/web`, Node 24)

| Check | Command | Result |
| :--- | :--- | :--- |
| Types | `npx tsc --noEmit` | exit 0, no diagnostics |
| Lint | `npm run lint` | 0 errors, 15 warnings (pre-existing React hook advisories) |
| Unit | `npx vitest run` | 9 files, **50 passed** |
| Build | `npm run build` (`NEXT_PUBLIC_DEMO_MODE=true`) | compiled successfully, 19 static pages + proxy |
| Playwright | production `next start`, `localhost:3100` | **18 passed** (11.3 s) |
| Playwright | production `next start`, `127.0.0.1:3101` | **18 passed** (17.0 s) |

The Playwright suite includes the wrong-schema CSV 422 specs (array-shaped
FastAPI detail and object-shaped ML detail) and asserts no page crash. Both
servers were stopped after the runs; ports 3100/3101 were free afterwards.

## PostgreSQL and live broker (separate evidence)

- `tests/test_postgresql_integration.py`: **2 passed** in the sweep (15.29 s in
  the sweep; 5.85 s in the focused run).
- PostgreSQL schema/semantics/concurrency/bench/interrupt harness: see
  `2026-12-15-postgresql-verification.md`.
- Live PostgreSQL + Redis/Celery: **13/13** scenarios, 0 failed, 516.51 s; see
  `2026-12-15-live-pg-redis-celery.md`.
- SQLite event-plane benchmarks are recorded separately in
  `2026-12-15-sqlite-bench.json`; they are not mixed with PostgreSQL results.

## Caveats

- One host, CPU only. The sweep used one pytest process per file to avoid the
  known Windows Proactor/Selector `socketpair` reset; two files still hit it and
  were rerun standalone, where they passed.
- The `.venv` does not have `pytest-timeout`, so CI-ignored `.venv` reruns were
  executed without the `--timeout` flag. The training/serving replay file was
  manually terminated after >29 minutes; its log contains only the one passing
  BAF test.
- System Python 3.13 lacks `pandera`/`lightgbm`, which is why the eight CI-ignored
  stage/ML files error at collection there. This is an environment dependency gap,
  not an assertion failure; the `.venv` covers those files.
- Docker Compose remains unverified (`com.docker.service` stopped, daemon pipe
  absent, elevation not approved). Nothing in this regression is a Compose result.
- No test DB/volume was deleted, no credentials were added to evidence, and no
  historical totals were reused: the raw JSON and logs above are the fresh run.
