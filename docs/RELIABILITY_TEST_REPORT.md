# AEGIS — Endurance, Distributed Runtime & Cross-Environment Reliability Report

**Version:** `2.0.0-rc.1` -> Gate B Verification  
**Result:** **PASS**  
**Machine-Readable Evidence:**
- [compose_runtime_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/compose_runtime_report.json)
- [reliability_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/reliability_report.json)

---

## 1. Seven-Service Docker Compose Stack & Parity

Executed cleanly via [verify_compose_stack.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/scripts/verify_compose_stack.py) and [verify_live_distributed_runtime.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/scripts/verify_live_distributed_runtime.py) against rebuilt images (`PyJWT 2.15.1` API/Worker/Beat/Migrate + `Next.js 16.5.0` Web + `PostgreSQL 16` + `Redis 7`):

- **Service Healthchecks (`7/7`):** `migrate` (`exited`, code `0`), `postgres` (`running`, `healthy`, PG `16.16`), `redis` (`running`, `healthy`), `api` (`running`, `healthy`, `/health/ready` HTTP `200`), `worker` (`running`, `healthy`), `beat` (`running`, `healthy`), `web` (`running`, `healthy`, `/login` HTTP `200`).
- **Host vs. Container Model Prediction Parity (`PASS`):**
  - Host Python `3.13.14` vs. Container Python `3.13.18` on `champion_supervised_v2`, `behavioral_isolation_forest`, `temporal_transformer`:
  - `max_abs_diff_sklearn_prob = 0.0`
  - `max_abs_diff_shap_contrib = 0.0`
  - `max_abs_diff_behavioral = 0.0`
  - `max_abs_diff_transformer = 0.0`
  - `inconsistent_version_warnings = []`
- **Distributed Runtime Semantics (`5/5` PASS):**
  - Outbox dispatch -> live Celery worker completion (`COMPLETED`)
  - Duplicate task delivery idempotency (`SKIPPED_OR_UNCLAIMABLE`, 0 duplicate rows)
  - Lease expiry recovery & stale-worker fencing (`finalize_job_with_lease` -> `False`)
  - Cooperative cancellation (`CANCEL_REQUESTED` -> `CANCELLED`)
  - Concurrent tenant-isolated audit writes (`VERIFIED`, `9` -> `11` events across failure restarts)

---

## 2. Bounded Endurance & Fault-Injection Results ([verify_endurance_reliability.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/scripts/verify_endurance_reliability.py))

Total bounded endurance runtime: **`149.16s`**.

| Workload | Scope | Errors | p50 (ms) | p95 (ms) | p99 (ms) | Outcome |
|---|---|---:|---:|---:|---:|---|
| Repeated Multipart CSV Uploads | `3` batches (`180` tx rows) | `0` (`0.0%`) | 851.21 | 1519.75 | 1519.75 | `PASS` |
| Concurrent Read API Burst (`8` threads) | `30` requests (`/analytics/overview`, `/accounts`, `/alerts`, `/models`, `/audit/verify`, `/health/ready`) | `0` (`0.0%`) | 568.25 | 775.89 | 780.55 | `PASS` |
| Celery Queue + Mid-Load `SIGKILL` | `8` concurrent investigation jobs (`worker` killed + restarted mid-flight) | `0` incomplete | — | 135.16 (submit) | — | **`8/8 COMPLETED` (`PASS`)** |
| Post-Load Audit Integrity | Tenant SHA-256 hash chain (`GET /api/v1/audit/verify`) | `0` breaks | — | — | — | **`VERIFIED` (`PASS`)** |

---

## 3. Container Resource & Database Connection Footprint (`docker stats`)

Captured under active endurance stack load:

| Container | CPU % | Memory Usage | PIDs |
|---|---:|---|---:|
| `aegis_postgres` | 0.01% | `74.78 MiB` | 14 |
| `aegis_redis` | 0.42% | `8.32 MiB` | 6 |
| `aegis_api` | 0.11% | `393.2 MiB` | 34 |
| `aegis_worker` | 0.07% | `528.5 MiB` | 8 |
| `aegis_beat` | 0.00% | `368.2 MiB` | 28 |
| `aegis_web` | 0.00% | `115.0 MiB` | 22 |

PostgreSQL connection pool states under load: `active: 1`, `idle: 8` (no leaked or exhausted connections).
