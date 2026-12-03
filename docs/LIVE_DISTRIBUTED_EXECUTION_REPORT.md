# AEGIS Live Docker Compose & Distributed Runtime Verification Report

**Docker Stack Execution Status:** **PASS** (Built, migrated, started, and verified live against containerized PostgreSQL 16 + Redis 7 + Celery Worker + Celery Beat + FastAPI + Next.js 14)  
**Primary Script / Evidence:** `scripts/verify_live_distributed_runtime.py`, `docker-compose.yml`, `tests/test_postgresql_integration.py`, `tests/test_distributed_jobs.py`

---

## 1. Real Bugs Discovered & Fixed During Live Container Verification

Running the actual `docker compose up -d` stack uncovered **three real production-container defects** that local in-process host tests had never hit:

1. **`apps/api/app/core/config.py` & `apps/api/alembic/env.py` (`IndexError: 4`):** Inside `docker/api/Dockerfile`, `apps/api/` is copied directly to `/app/` (`/app/app/core/config.py`), giving only 3 parent directories instead of 5 on the host repository tree (`parents[4]` raised `IndexError` in `aegis_migrate`). Resolved cleanly with container-aware root detection.
2. **`scripts/migrate_database.py` (`CommandError: Path doesn't exist: /app/apps/api/alembic`):** `API_DIR` assumed host nesting `apps/api/alembic`. Fixed to resolve `ROOT / "apps" / "api"` on host and `ROOT` when running inside `/app`.
3. **`apps/api/app/worker/tasks.py` (`RuntimeError: Event loop is closed` in Celery prefork workers):** Periodic `sweep_outbox_and_leases_task` and sequential `asyncio.run(...)` calls left pooled `asyncpg` connections bound to closed event loops on the shared SQLAlchemy `engine`. Resolved via `_run_and_dispose()` / `_sweep_async()` disposing `engine` connections inside a `finally:` block before each `asyncio.run(...)` loop closes. Subsequent Beat -> Worker sweeps ran with `0.03s–0.10s` latency and zero loop errors.

---

## 2. Container Stack Verification (`docker compose`)

| Check | Command / Action | Observed Outcome | Status |
|---|---|---|---|
| **Compose Configuration** | `docker compose config --quiet` | Exit code `0`. | PASS |
| **Multi-Service Build** | `docker compose build` | Built `aegis-api`, `aegis-worker`, `aegis-beat`, `aegis-migrate`, `aegis-web` cleanly (`python:3.11-slim` + `node:20-alpine`). | PASS |
| **PostgreSQL 16 & Redis 7 Boot** | `docker compose up -d` | `aegis_postgres` (`16.16`), `aegis_redis` (`7-alpine`) healthy; `aegis_migrate` applied `0001_baseline` -> `0002_production_hardening` -> `0003_threat_memory_table` creating 16 tables cleanly. | PASS |
| **API & Web Probes** | `GET :8000/health/live`, `GET :8000/health/ready`, `GET :3000/login` | `/health/live -> {"status":"LIVE"}`, `/health/ready -> {"status":"READY","database":{"status":"CONNECTED","latency_ms":4.1},"broker":{"status":"CONNECTED"},"model_registry":{"status":"HEALTHY","models_total":6}}`, `/login -> HTTP 200`. | PASS |
| **Beat & Worker Runtime Warning Notes** | `docker compose ps` + container logs | (1) `aegis_beat` shows `(unhealthy)` in `docker compose ps` solely because it shares `docker/api/Dockerfile`'s HTTP port `8000` `HEALTHCHECK` despite not serving HTTP; Beat scheduler and Celery worker process tasks normally. (2) Container `scikit-learn==1.7.2` prints `InconsistentVersionWarning` unpickling artifacts serialized on host `scikit-learn 1.9.0`. | PARTIAL (Operational; Healthcheck & Pin Align Recommended) |

---

## 3. Live Distributed Concurrency & Failure Matrix

Executed directly inside the live `aegis_api` + `aegis_worker` + `aegis_redis` + `aegis_postgres` Compose network via `scripts/verify_live_distributed_runtime.py`:

| Verification Case | Mechanism Exercised | Observed Result | Status |
|---|---|---|---|
| **1. Outbox -> Live Celery Worker Execution** | Inserted job + outbox inside PG tx -> flushed via `dispatch_pending_outbox(_enqueue_celery_task)` -> executed by live `aegis_worker`. | `JOB_STATUS_COMPLETED`, `Investigation` row count == `1`. | PASS |
| **2. Duplicate Task Delivery Idempotency** | Re-sent `run_investigation_task` for completed `job1`. | Worker returned `outcome="SKIPPED_OR_UNCLAIMABLE"`, zero duplicate investigation rows created. | PASS |
| **3. Lease Expiry & Stale Worker Fencing** | Claimed lease as `worker-old`, expired `lease_expires_at` in PG, ran `recover_stale_distributed_jobs()`, attempted `finalize_job_with_lease` with stale token, cleared backoff and reclaimed as `worker-new`. | Recovery requeued job; stale finalization returned `False`; `worker-new` acquired distinct `lease_token`. | PASS |
| **4. Cancellation Race Protection** | Claimed lease -> called `mark_cancelled()` -> simulated worker finishing -> called `finalize_job_with_lease(status=COMPLETED)`. | Job transitioned strictly to `CANCELLED` with `result=None`; never resurrected to `COMPLETED`. | PASS |
| **5. Concurrent Audit Hash-Chain Writes** | `asyncio.gather` 8 parallel `append_event()` commits against live PG 16 -> ran `verify_chain()`. | `status == "VERIFIED"`, `events == 9`. | PASS |
| **6. Worker Restart Recovery** | Executed `docker compose restart worker` -> observed Beat sweep dispatch residual pending outbox items to restarted `celery@ab6f6bd779a9` -> verified `reload_active_models()`. | Restarted worker cleanly consumed Beat sweeps (`0.03s–0.10s`); `champion_supervised_v2` `VERIFIED`. | PASS |
| **7. Logical PostgreSQL Backup** | Executed `docker compose exec -T postgres pg_dump -U aegis aegis` + SQLite/Artifact SHA-256 restore suite (`tests/test_backup_and_load.py`). | Valid PG 16 SQL dump stream verified; checksum-verified restore suite green. | PASS |

**Additional Note (Multi-Node / Network Partition Scenarios):** Host-process worker crashes (`SIGKILL` under load), broker restart during in-flight delivery, and S3 Object Lock outage recovery are covered via deterministic in-process simulations (`tests/test_distributed_jobs.py`, `tests/test_audit_anchoring_hardening.py`) alongside the Compose single-host verification above; true multi-host split-brain testing remains `NOT APPLICABLE` on a single-laptop Docker Desktop setup.
