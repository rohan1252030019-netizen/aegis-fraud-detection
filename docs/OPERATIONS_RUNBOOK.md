# AEGIS Operations & Site Reliability Runbook

## 1. Service Architecture & Operational Ports

| Service | Port | Description | Health Endpoint |
|---|---|---|---|
| FastAPI Gateway | `8000` | Core API, Auth, Ingestion, Cases | `/health/live`, `/health/ready` |
| Celery Worker Fleet | N/A | Distributed investigation pipeline execution | Celery heartbeat / PG lease |
| Celery Beat | N/A | Periodic tasks (audit checkpoints, stale lease cleanup) | Process supervisor |
| Next.js Web Console | `3000` | Investigator web UI | `/api/health` |
| Prometheus | `9090` | Time-series metrics collection | `/-/ready` |
| Redis | `6379` | Task broker and distributed rate limiting | `PING` |
| PostgreSQL | `5432` | Authoritative system state store | `pg_isready` |

---

## 2. Health & Readiness Probes

AEGIS implements Kubernetes/Docker-standard triad health endpoints:
- **Liveness Probe (`GET /health/live`):** Returns `200 {"status": "alive"}` immediately. Used to detect process deadlocks.
- **Readiness Probe (`GET /health/ready`):** Validates database connectivity, broker reachability, and worker availability. If a dependency is down, returns `503 Service Unavailable`.
- **Startup Probe (`GET /health/startup`):** Validates schema version, model artifact hashes, and startup recovery status.
- **Prometheus Metrics (`GET /metrics`):** Exposes OpenMetrics-compliant counters and histograms.

---

## 3. Alert Triaging & Response Playbooks

### Alert 1: `HighInvestigationQueueLatency` or Stale Leases
- **Symptom:** Investigations remain in `PENDING` or `RUNNING` for extended periods. `investigation_jobs` show expired `lease_expires_at`.
- **Root Cause:** Celery worker crash, Redis broker disconnect, or heavy account graph loading.
- **Action:**
  1. Inspect worker processes:
     ```bash
     docker compose ps worker
     docker compose logs --tail=100 worker
     ```
  2. Scale worker fleet if queue is backing up:
     ```bash
     docker compose up -d --scale worker=4
     ```
  3. If workers are dead, the background lease cleaner or API startup automatically transitions expired leases to `INTERRUPTED`.

### Alert 2: `AuditHashChainTampered` or Signature Verification Failure
- **Symptom:** `/audit/verify` returns `valid: false` with `error_type: HASH_MISMATCH`, `GAP_DETECTED`, or `SIGNATURE_INVALID`.
- **Root Cause:** Direct unauthenticated database modification (`UPDATE/DELETE` on `audit_events`), data corruption, or key mismatch.
- **Severity:** P0 Security Incident.
- **Action:**
  1. Freeze investigate operations:
     ```bash
     # Rotate API to maintenance or read-only mode
     ```
  2. Identify the tampered sequence range using the verification script:
     ```bash
     python scripts/verify_audit_manifest.py --manifest latest_manifest.json
     ```
  3. Cross-reference database WAL logs and query audit logs to identify the origin of the modification.
  4. Notify Security Officer and prepare incident report.

### Alert 3: `RateLimitSaturated`
- **Symptom:** Spike in `429 Too Many Requests` on `/auth/login` or `/auth/refresh`.
- **Root Cause:** Credential stuffing attack or misconfigured frontend polling loop.
- **Action:**
  1. Inspect correlation IDs and client IP distribution in structured JSON logs:
     ```bash
     grep '"status_code":429' /var/log/aegis/api.log | jq .client_ip | sort | uniq -c
     ```
  2. Apply network-level block if single IP address is flooding the gateway.

---

## 4. Operational Maintenance Procedures

### 4.1. Ed25519 Signing Key Rotation
1. Generate a new Ed25519 keypair:
   ```bash
   python -c "from cryptography.hazmat.primitives.asymmetric import ed25519; k=ed25519.Ed25519PrivateKey.generate(); print('PRIV:', k.private_bytes_raw().hex()); print('PUB:', k.public_key().public_bytes_raw().hex())"
   ```
2. Add the current public key to `AUDIT_SIGNING_PUBLIC_KEY_MAP` under its key ID (e.g., `key-2026-q4`).
3. Set `AUDIT_SIGNING_PRIVATE_KEY` to the new private key and update `AUDIT_SIGNING_KEY_ID` to `key-2027-q1`.
4. Trigger manual checkpoint seal to close out the previous key's chain segment:
   ```bash
   curl -X POST http://127.0.0.1:8000/api/v1/audit/checkpoints -H "Authorization: Bearer $TOKEN"
   ```

### 4.2. Database Migration Deployment
Always execute additive migrations before rolling out new API containers:
```bash
# 1. Run Alembic upgrade
python scripts/migrate_database.py

# 2. Check current revision
cd apps/api && alembic current
```

### 4.3. Transactional Outbox & Dead Letter Queue (DLQ) Maintenance
If tasks in `job_outbox` enter `FAILED` status:
1. Query failed outbox entries:
   ```sql
   SELECT id, job_id, retry_count, last_error FROM job_outbox WHERE status = 'FAILED';
   ```
2. Once the underlying worker or broker issue is resolved, re-queue failed tasks:
   ```sql
   UPDATE job_outbox SET status = 'PENDING', retry_count = 0 WHERE status = 'FAILED';
   ```
