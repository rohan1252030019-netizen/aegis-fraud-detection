# AEGIS (`v2.0.0`) — Runtime, Reliability & DR Validation Summary (INCURSION 2027)

---

## 1. Seven-Service Docker Compose Verification ([compose_runtime_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/compose_runtime_report.json))

- **Services Verified:** `migrate` (`Exited (0)`), `postgres` (`16.16`, `healthy`), `redis` (`healthy`), `api` (`healthy`, `/health/ready` `200`), `worker` (`healthy`, Celery inspect ping), `beat` (`healthy`), `web` (`healthy`, `/login` `200`).
- **Host vs Container Prediction Parity (`PASS`):**
  - Host (`Windows Python 3.13.14`) vs Container (`Linux Python 3.13.18`) on `champion_supervised_v2`, `behavioral_isolation_forest`, `temporal_transformer`:
  - `max_abs_diff_sklearn_prob = 0.0`, `max_abs_diff_shap_contrib = 0.0`, `max_abs_diff_behavioral = 0.0`, `max_abs_diff_transformer = 0.0`, `inconsistent_version_warnings = []`.
- **Distributed Job Semantics (`5/5` PASS):** Outbox dispatch -> Celery completion, duplicate delivery idempotency (`SKIPPED_OR_UNCLAIMABLE`), lease expiry recovery & stale-worker fencing (`False`), cancellation race protection (`CANCELLED`), and concurrent audit hash-chain appends (`events=9 -> 11`, `VERIFIED`).
- **Crash & Restart Recovery:** Survived `worker SIGKILL` (`attempt_count=2`, `COMPLETED`), `redis` restart outbox drain (`COMPLETED`), and graceful full restart across persistent volumes.

---

## 2. Phase 11 Endurance & Mid-Load Crash Recovery ([reliability_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/reliability_report.json))

Executed against the rebuilt hardened `7`-service stack (`duration = 150.56s`):

- **Repeated Multipart Uploads:** `3` CSV batches (`180` rows), **`0` errors**, `p50=843.56 ms`, `p95=1321.57 ms`.
- **Concurrent API Burst (`concurrency=8`, `30` requests):** **`0` errors (`0.0%`)**, `p50=602.58 ms`, `p95=772.93 ms`, `p99=778.08 ms`.
- **Celery Queue Under Mid-Load `SIGKILL`:** Submitted `8` investigations (`submit_p95=88.64 ms`), executed `docker compose kill -s SIGKILL worker` + `up -d worker` mid-queue -> **`8/8 (100%) COMPLETED`**, **`0` failed/incomplete**, post-load audit chain **`VERIFIED`**.
- **Container Resource Footprint Under Load:** `aegis_web=53.33 MiB`, `aegis_api=340.9 MiB`, `aegis_worker=529.5 MiB`, `aegis_beat=322.4 MiB`, `aegis_postgres=84.65 MiB` (`active:1, idle:8` PG connections), `aegis_redis=5.63 MiB`.

---

## 3. Real Browser E2E Suite ([playwright_e2e_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/playwright_e2e_report.json))

- **Result:** **`11/11 PASS`** on headless Chromium against live `Next.js 16.5` + `FastAPI` + `PostgreSQL 16` (`console_errors = 0`, `page_errors = 0`, `unexpected_5xx = 0`).
- **Flows Verified:** Unauthenticated redirect & bad login error banner, `VIEWER` `403` RBAC enforcement, `ADMIN` dashboard, 500-row + `CRITICAL` CSV ingestion, `/transactions`/`/accounts`/`/alerts`/`/health` data rendering, case investigation launch + SHAP + `Confirm Mule` reload persistence, `/graph` SVG topology (`22` SVG elements), `/models` `Approve` DB transition (`200 OK`), `/audit` `Seal Checkpoint` & `Re-Verify Chain`, mobile responsive viewport (`390x844`, `0px` horizontal overflow), and token-clear redirect to `/login`.

---

## 4. Clean PostgreSQL 16 Disaster Recovery ([dr_recovery_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/dr_recovery_report.json))

- **Backup:** `pg_dump` + models + Threat Memory + anchors -> `23` SHA-256 verified files in **`0.466s`**.
- **Isolated Restore (`aegis_dr_test`) + Verification RTO:** **`13.11s`** (`alembic_head=0003_threat_memory_table`, exact row parity across 7 tables, `verify_chain()=VERIFIED`, `champion_artifact=VERIFIED`, live API tenant isolation `404` confirmed).
