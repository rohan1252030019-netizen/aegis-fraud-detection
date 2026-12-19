# Phase 1b Docker Compose closure - 2026-12-16

Status: **PASS** (Compose gate closed; Phase 1b promoted to `VERIFIED`)

Commit at run: `e46d49f` plus the uncommitted Phase 1b closure changes recorded
in the commit that adds this file (Compose PII-salt requirement, inference image
runtime dependencies, web `.dockerignore`, ML parity test cleanup, CI Python
3.12 ML parity job, docs/evidence updates).

## Environment

- Host: Windows, Intel i5-12450H, 16 GB RAM, RTX 4050 6 GB (CPU-only containers).
- Docker Engine `29.9.3` (Docker Desktop Linux engine), Docker Compose `5.7.0`.
- Isolated Compose project: `aegis_p1b_verify`; no unrelated containers, networks
  or volumes were modified. Pre-existing containers (Supabase/FlagOps/etc.) were
  left untouched and host port 8000 was deliberately avoided.
- Loopback ports: Postgres `55432`, Redis `56379`, ML `58080`, API `58000`,
  Web `53000`, Prometheus `59090`.
- Stack built from the repository `docker-compose.yml` with
  `--profile observability`; secrets generated into a temporary env file outside
  the repository. The non-secret override is reproduced in
  `harness/compose_phase1b.override.example.yml`.
- Event-plane override flags: `EVENT_OUTBOX_ENABLED=true`,
  `EVENT_OUTBOX_CONSUMER_ENABLED=true`,
  `EVENT_OUTBOX_INGESTION_ENABLED=true`, scoring/alert/case/investigation flags
  `true`, `EVENT_OUTBOX_WORKER_ENABLED=true`,
  `EVENT_OUTBOX_POLL_INTERVAL_SECONDS=2`, `EVENT_OUTBOX_WORKER_BATCH_SIZE=100`
  on API, worker and beat.

## Command

```powershell
python docs\v3\evidence\harness\compose_phase1b.py `
  --env-file <temp>\compose.env `
  --override-file <temp>\compose.override.yml `
  --output <temp>\compose-phase1b.json
```

The harness drives the real Compose project end to end. Raw report:
`2026-12-16-compose-phase1b.json`. Container logs were inspected separately and
then the isolated project was removed with
`docker compose -p aegis_p1b_verify ... down -v --remove-orphans`.

## Results (2026-12-16T18:59:31Z - 19:01:18Z, 107 s)

| Gate | Result |
| :--- | :--- |
| Topology | `docker compose config --services` = 9 services: `postgres`, `migrate`, `ml-service`, `redis`, `api`, `prometheus`, `web`, `worker`, `beat` |
| Migrations | `migrate` exited 0; Alembic at `0009_event_outbox`; 22 public tables; event tables `event_outbox`, `event_processed`, `event_projection`, `event_dead_letter` present |
| Health | `postgres`, `redis`, `api`, `worker`, `beat`, `web` healthy; `ml-service` and `prometheus` running (no Compose healthcheck defined) |
| HTTP | API `/health/ready` 200 `READY` (DB `CONNECTED`, broker `CONNECTED`); API `/metrics` 200 with `aegis_` metrics; ML `/health` 200 `ok` with 4 loaded datasets (`baf`, `ibm_aml`, `ieee_cis`, `paysim`); Web `/login` 200; Prometheus `/-/ready` 200 and `aegis-api` target `up` |
| Redis | `redis-cli ping` = `PONG` |
| Outbox round trip | Producer script inside the `api` container called the real `persist_transactions` (3 rows, batch size 100) with `new_ingestion_context` and `emit_ingestion_completed`; committed 2 `PENDING` rows (`ingestion.batch.persisted`, `ingestion.job.completed`); real beat + Celery worker consumed and published both in **1.867 s**; `event_processed` = 2; projection counts `ingestion.batch.persisted` = 1 and `ingestion.job.completed` = 1; 0 dead letters |
| Celery logs | Beat logged `aegis-consume-event-outbox` schedule and due-task sends; worker logged task receive and success for `aegis.consume_event_outbox` |
| Authenticated health | `POST /api/v1/auth/login` then `GET /api/v1/system/pipeline-health` as the isolated tenant admin: 200, `event_outbox.status=OPERATIONAL`, `consumer_enabled=true`, `delivery_semantics="at-least-once; idempotent apply per event id"`, `pending=0`, `processing=0`, `dead_letter=0`, tenant-scoped published count; third row was the audit event appended by the login itself |
| Restart persistence | `restart postgres redis api worker beat web`: stack healthy again; 3 transactions, event projection, 3 processed outbox rows and a Redis test key all survived; pipeline-health `OPERATIONAL`; login appended and drained another event (published 4) |
| Recreate persistence | `down` (no `-v`) then `up -d`: all 9 services recovered; same 4 named volumes (`audit_anchors`, `postgres_data`, `redis_data`, `uploads_data`); 3 transactions, event projection rows and Redis key still present; HTTP checks repeated green; pipeline-health `OPERATIONAL` |
| Cleanup | `down -v --remove-orphans` removed all 9 containers, the project network and all 4 project volumes; no `aegis_*` containers or `aegis_p1b_verify` volumes remain |

## Defects found and fixed during the Compose gate

These were real defects that only surfaced when the stack actually ran; earlier
SQLite/WSL2 verification could not see them.

1. **API/worker/beat crashed on startup** with
   `RuntimeError: AEGIS_PII_MASK_SALT must be set...` because Compose sets
   `ENVIRONMENT=production`. Compose now requires `AEGIS_PII_MASK_SALT`
   (`${AEGIS_PII_MASK_SALT:?...}`) for API, worker, beat and migrate; `.env.example`
   and README document it.
2. **`Dockerfile.inference` could not import the inference app**: missing
   `matplotlib`, `pandera`, `networkx`, `optuna`; missing GNU OpenMP
   (`libgomp1`) causing `OSError: libgomp.so.1` when LightGBM loaded. The image
   now installs `libgomp1` and the pinned runtime packages; ML health loads all
   four datasets.
3. **Web build context uploaded ~725 MB** because `apps/web` had no
   `.dockerignore` (`.next`, `node_modules`, test results included). Added
   `apps/web/.dockerignore`; a rebuild in the isolated project was fast.

## Earlier failed attempts (kept for the record)

- Initial `up -d --build` was intentionally interrupted once when the web build
  context transfer reached ~725 MB and the missing `.dockerignore` was found.
- After adding the PII salt, API/worker/beat started healthy, but `ml-service`
  restart-looped; logs showed the missing packages and `libgomp1` above; fixed
  in three rebuilds of `ml-service` until `/health` reported `ok`.
- First harness run failed because `ROOT` was computed as `docs/` instead of the
  repo root; second failed on an incorrect import path for `Transaction`; third
  failed because it asserted `pending == 0` immediately after login, which
  itself appends an audit outbox event. The harness now polls pipeline-health
  until the consumer drains login-triggered events. The passing run above is the
  final, unedited report.

## ML parity and CI split (same session)

- `tests/test_training_serving_parity.py` teardown now drops `app`, `feat_copy`
  and `sample_df` and runs `gc.collect()` per parametrization so the full IBM AML
  replay frames are released on 16 GB Windows hosts.
- Re-run on `.venv` Python 3.12.14, CPU-only (`CUDA_VISIBLE_DEVICES=""`):
  `6 passed in 47.01s` (elapsed 54 s). Raw log: `2026-12-16-ml-parity-ci.log`.
  This includes BAF, all four replay datasets and the realtime warning check;
  the earlier >29 min hang was not reproduced.
- `.github/workflows/ci.yml`: the core job is documented as the Python 3.13
  gateway suite; a new `ml-parity` job on Python 3.12 installs CPU PyTorch plus
  `requirements-ml.txt` and runs stage 0-5, batch scoring and the parity tests
  instead of silently ignoring them. The YAML parses locally and lists 5 jobs,
  but the GitHub-hosted workflow was **not executed** from this offline session.
- `requirements-ml.txt` is root `requirements.txt` minus Windows-only `pywin32`
  and CUDA `torch`; CI installs `torch==2.11.0+cpu` first. Latest host `.venv`
  package versions differ from some pins; CI has not yet confirmed a clean
  install.

## Caveats

- This verifies the single-host Docker Desktop Linux engine on this laptop, not
  a multi-node or production deployment. No production-readiness or compliance
  claim is made.
- The Compose outbox round trip used the real API/service/producer code path
  inside the API container and the real beat/worker containers through Redis;
  it did not run a full browser upload or model scoring in the ML container.
- `ml-service` and `prometheus` have no Compose healthcheck; they were verified
  by HTTP readiness endpoints.
