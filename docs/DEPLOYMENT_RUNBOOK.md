# AEGIS Production Deployment & Operations Runbook (`v2.0.0-rc.1`)

## 1. Release Pin & Runtime Prerequisites

- **Release Version:** `2.0.0-rc.1` (`VERSION`, `apps/api/pyproject.toml`, `apps/web/package.json`, `Settings.APP_VERSION`)
- **Container Base & Aligned ML Runtime:** `python:3.13-slim`, `numpy==2.5.1`, `pandas==3.0.3`, `scikit-learn==1.9.0`, `xgboost==3.4.1`, `shap==0.52.0`, `joblib==1.5.3`, `torch==2.11.0+cpu` (`apps/api/requirements.txt`, `docker/api/Dockerfile`).
- **Node Frontend Runtime:** `node:20-alpine` (`docker/web/Dockerfile`), Next.js `14.2.35`, `images: { unoptimized: true }`.
- **Artifact Compatibility Guard:** `ml/model_store.py` enforces SHA-256 checksum parity **and** `dependencies.scikit_learn` major.minor + `numpy` major compatibility before loading `.joblib`/`.pt` artifacts. Mismatched artifacts fail safe to `INCOMPATIBLE_RUNTIME` (`degraded=True`).

---

## 2. Required Production Environment Variables

`ENVIRONMENT=production` enforces fail-closed startup validation (`apps/api/app/core/config.py`):

| Variable | Requirement | Example / Notes |
|---|---|---|
| `ENVIRONMENT` | `production` | Rejects default `SECRET_KEY` and SQLite DSN unless explicitly overridden. |
| `DEBUG` | `false` | Disables interactive dev error tracebacks. |
| `SECRET_KEY` | Unique `>= 32` chars CSPRNG | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `DB_USER`, `DB_PASSWORD`, `DB_NAME` | Non-default credentials | Used by Compose `postgres`, `migrate`, `api`, `worker`, `beat`. |
| `DATABASE_URL` | `postgresql+asyncpg://...` | PostgreSQL 16 + `pgvector` recommended (`pgvector/pgvector:pg16`). |
| `REDIS_HOST`, `REDIS_PORT`, `EXECUTION_BACKEND` | `redis`, `6379`, `celery` | Required for distributed Celery workers & Redis login rate limiting. |
| `ALLOWED_ORIGINS` | Exact origin allowlist | e.g. `https://aegis.internal` or `http://localhost:3000`. |
| `SHARED_IP_ALLOWLIST` | Required before enabling `F16` on live traffic when tenants share public egress IPs | Comma-separated public IPv4 addresses/CIDRs for corporate office NAT, VPN concentrators, or shared public Wi-Fi. Private RFC1918 and carrier CGNAT (`100.64.0.0/10`) are skipped automatically; allowlisted public IPs never raise `SHARED_IP_FARM`. |
| `AEGIS_PII_MASK_SALT` | Required in production | `>= 32`-char secret used for stable cross-process PII log masking. Production fails fast when unset; dev/test falls back to a random per-process salt. |
| `NEXT_PUBLIC_DEMO_MODE` | `false` | Disables synthetic demo shortcuts in UI. |
| `AUDIT_ANCHOR_BACKEND` | `local_file` (dev/pilot) / `object_lock_s3` (GA) | `local_file` writes JSONL checkpoints to `AUDIT_ANCHOR_PATH` (`/app/audit_anchors`). Provision S3 Object Lock (`COMPLIANCE`) for regulated GA (`docs/OWNER_ACTIONS.md`). |
| `AUDIT_SIGNING_PRIVATE_KEY_PEM`, `AUDIT_SIGNING_KEY_ID` | External KMS/Vault injected | Never store private keys inside `.env` committed to Git or DB. |

### 2A. Pre-deploy checklist: public office NAT

Before pointing production traffic at AEGIS, confirm the `F16` shared-IP rule cannot flag legitimate shared egress:

1. Inventory every public egress IP/CIDR used by corporate offices, VPN concentrators, and shared public Wi-Fi.
2. Add them to `SHARED_IP_ALLOWLIST` (comma-separated) and restart the API/worker so `Settings` reloads.
3. Verify with `python -m pytest tests/test_p0_fraud_cases.py -k shared_ip -q` (`test_tc04_shared_ip_farm_and_office_nat_exclusions`).
4. Keep `SHARED_IP_SKIP_PRIVATE_AND_CGNAT=true` (default) so RFC1918 and `100.64.0.0/10` never raise `SHARED_IP_FARM`.

---

## 3. Docker Compose Deployment & Healthchecks

> **Host Port 5432 Notice (Windows/WSL2 Dev Hosts):** Compose binds PostgreSQL 16 to `127.0.0.1:5432`. If local WSL PostgreSQL is active on port `5432`, stop it first (`wsl -d Ubuntu-24.04 -u root service postgresql stop`) before running `docker compose up -d`. Do **not** delete named Docker volumes (`postgres_data`, `redis_data`, `audit_anchors`, `uploads_data`) during upgrades.

```powershell
# 1. Validate compose syntax & required env interpolation
$env:ENVIRONMENT="production"
$env:DEBUG="false"
$env:DB_USER="aegis"
$env:DB_PASSWORD="<strong-pg-password>"
$env:DB_NAME="aegis"
$env:SECRET_KEY="<unique-48-char-secret>"
docker compose config --quiet

# 2. Build all images cleanly (.dockerignore excludes local audit_anchors/DBs)
docker compose build

# 3. Start Postgres/Redis -> run Alembic migrate (exits 0) -> start API/Worker/Beat/Web
docker compose up -d
docker compose ps -a
```

### Expected Service Healthcheck Matrix

| Service | Container | Healthcheck Mechanism | Expected Ready State |
|---|---|---|---|
| `postgres` | `aegis_postgres` | `pg_isready -U aegis -d aegis` | `running (healthy)` |
| `redis` | `aegis_redis` | `redis-cli ping` | `running (healthy)` |
| `migrate` | `aegis_migrate` | One-shot Alembic upgrade to `head` (`healthcheck: disable: true`) | `exited (0)` |
| `api` | `aegis_api` | `curl -fsS http://localhost:8000/health/ready` | `running (healthy)` |
| `worker` | `aegis_worker` | `celery -A app.worker.celery_app inspect ping -d celery@$(hostname) --timeout=5` | `running (healthy)` |
| `beat` | `aegis_beat` | Python `/proc/*/cmdline` (`celery beat`) check + Redis `ping()` | `running (healthy)` |
| `web` | `aegis_web` | Node `fetch('http://127.0.0.1:3000/login')` HTTP 200 | `running (healthy)` |

---

## 4. Rollout Verification, Recovery & Rollback

### 4A. Automated Stack Verification Suite
Run against the live Compose stack to validate HTTP readiness, zero-warning `0.0` cross-env model parity, distributed outbox execution, duplicate-delivery idempotency, live worker `SIGKILL` recovery, Redis restart outbox recovery, and post-restart persistence:

```powershell
python scripts/verify_compose_stack.py
```

### 4B. Backup & Verified Restore
```powershell
# Create timestamped backup + SHA-256 manifest before upgrade/migration
python scripts/backup_restore.py backup --output-dir ./backups --pg-url "$DATABASE_URL"

# Restore with SHA-256 verification
python scripts/backup_restore.py restore --bundle-dir ./backups/aegis_backup_<stamp> `
  --models-dir ./ml/models --anchors-dir ./apps/api/audit_anchors
```

### 4C. Application & Model Rollback
1. **Model Lifecycle Rollback:** Activate the prior verified model version via `/api/v1/models/{model_key}/rollback`; `pipeline_orchestrator.py` reloads the active verified bundle cleanly in-place. Never replace `ml/models/*.joblib` without updating its sidecar `*_meta.json` manifest (including `"dependencies"`).
2. **Schema Rollback:** Stop `api`, `worker`, and `beat` (`docker compose stop api worker beat`), run `python scripts/migrate_database.py --downgrade -1` inside the migration image, redeploy prior release container tag, and bring services back up (`docker compose up -d`).

---

## 5. Offline Cryptographic Audit Verification

```powershell
python scripts/verify_audit_manifest.py `
  --manifest aegis-audit-manifest.json `
  --trusted-keys /secure/trusted_pub_keys.json `
  --revoked-keys "" `
  --anchor-dir /app/audit_anchors
```
