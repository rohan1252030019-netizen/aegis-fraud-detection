# AEGIS API Reference (v1)

Base URL: `http://<host>:8000/api/v1`  
Authentication: HTTP Bearer Token (`Authorization: Bearer <token>`) on all routes except `/auth/login` and `/health/*`.  
Tenant Scoping: All data mutations, investigations, cases, and audit queries are strictly isolated to the caller's `org_id`.

---

## 1. Authentication & User Management

### `POST /auth/login`
Authenticates a user and issues access/refresh tokens.
- **Request:** Form data (`username`, `password`).
- **Response `200`:**
  ```json
  {
    "access_token": "eyJhbGciOi...",
    "refresh_token": "eyJhbGciOi...",
    "token_type": "bearer",
    "user": {"id": "uuid", "email": "analyst@bank.com", "full_name": "A. Analyst", "role": "INVESTIGATOR"},
    "org_id": "uuid"
  }
  ```
- **Errors:** `401 Unauthorized` (invalid credentials), `429 Too Many Requests` (rate limit exceeded: 5 attempts/minute).

### `POST /auth/refresh`
Rotates a refresh token. The presented token is immediately revoked in `revoked_tokens` to prevent replay.
- **Request:** `{"refresh_token": "eyJhbGciOi..."}`
- **Response `200`:** `{"access_token": "...", "refresh_token": "..."}`
- **Errors:** `401 Unauthorized` (token expired or revoked), `429 Too Many Requests`.

### `POST /auth/logout`
Revokes the caller's active session and refresh token.
- **Request:** `{"refresh_token": "..."}` (optional).
- **Response `200`:** `{"status": "logged_out"}`

### `GET /auth/me`
Returns details of the currently authenticated user.

### `GET /auth/users`
Lists all users within the caller's organization.
- **Authorization:** `ADMIN` role only.
- **Response `200`:** Array of user objects.

### `POST /auth/users`
Provisions a new user in the caller's organization.
- **Authorization:** `ADMIN` role only.
- **Request:** `{"email": "new.user@bank.com", "password": "StrongPassword123!", "full_name": "Jane Doe", "role": "ANALYST"}`
- **Response `201`:** Created user object.

---

## 2. Ingestion & Accounts

### `POST /upload`
Uploads a transaction batch (CSV or JSON, max 250 MB).
- **Headers:** `Content-Type: multipart/form-data`
- **Security:** Filename is validated against directory traversal; body size is enforced by gateway middleware.
- **Response `200`:**
  ```json
  {
    "metrics": {
      "transactions_processed": 1000,
      "transactions_inserted": 1000,
      "accounts_created": 120,
      "accounts_analyzed": 120
    },
    "data_quality": {"status": "VALID", "missing_values": 0}
  }
  ```

### `GET /accounts`
Paginated search over accounts within the tenant.
- **Query Params:** `page`, `page_size`, `risk_level`, `classification`, `search`.

### `GET /accounts/{account_id}`
Retrieves detailed account profile, aggregate transaction stats, and risk tier.

### `GET /transactions`
Paginated query over ingested transactions.
- **Query Params:** `page`, `page_size`, `account_id`, `min_amount`, `max_amount`.

---

## 3. Cases & Distributed Investigations

### `POST /cases/{case_id}/investigate/{account_id}`
Dispatches a background investigation job across the multi-layer fraud detection pipeline.
- **Execution:** Persists job to `investigation_jobs` and `job_outbox`, then dispatches to Celery worker (or local leased threadpool).
- **Response `202 Accepted`:**
  ```json
  {
    "job_id": "job-uuid",
    "status": "QUEUED",
    "case_id": "case-uuid",
    "account_id": "ACC-12345"
  }
  ```

### `GET /cases/{case_id}/investigations/{job_id}`
Polls status and stage-by-stage progress of an investigation job.
- **Response `200`:**
  ```json
  {
    "job_id": "job-uuid",
    "status": "COMPLETED",
    "progress_percent": 100,
    "current_stage": "COMPLETE",
    "stage_trace": [
      {"stage": "LOAD_SUBGRAPH", "status": "COMPLETED", "duration_ms": 12.4},
      {"stage": "TEMPORAL_ANALYSIS", "status": "COMPLETED", "duration_ms": 5.1},
      {"stage": "BEHAVIORAL_ANOMALY", "status": "COMPLETED", "duration_ms": 18.2},
      {"stage": "GRAPH_CORRELATION", "status": "COMPLETED", "duration_ms": 8.0},
      {"stage": "EVIDENCE_FUSION", "status": "COMPLETED", "duration_ms": 2.1}
    ],
    "result": {
      "composite_score": 78.4,
      "score_type": "UNVALIDATED_RISK_INDEX",
      "calibration_status": "UNAVAILABLE",
      "verdict": "SUSPICIOUS_MULE"
    }
  }
  ```

### `POST /cases/investigations/{job_id}/cancel`
Requests cooperative cancellation of a pending or running investigation job.
- **Response `200`:** `{"job_id": "job-uuid", "status": "CANCEL_REQUESTED"}`

---

## 4. Cryptographic Audit Trail

### `POST /audit/verify`
Performs end-to-end cryptographic verification of the tenant's SHA-256 audit chain.
- **Authorization:** `ANALYST`, `INVESTIGATOR`, `ADMIN` (Blocked for `VIEWER`).
- **Response `200`:**
  ```json
  {
    "org_id": "org-uuid",
    "total_events": 45,
    "valid": true,
    "details": "All 45 audit records match canonical sequence and hash invariants."
  }
  ```

### `GET /audit/events`
Returns paginated audit trail events for compliance reporting.
- **Authorization:** Non-`VIEWER` roles.
- **Query Params:** `page`, `page_size`, `event_type`.

### `POST /audit/checkpoints`
Seals the current audit chain state into an Ed25519-signed checkpoint and anchors it.
- **Authorization:** `ADMIN` role only.
- **Response `201`:**
  ```json
  {
    "checkpoint_id": "chk-uuid",
    "sequence_end": 45,
    "head_hash": "a1b2c3d4...",
    "signature": "3f8e...",
    "key_id": "key-2026-prod"
  }
  ```

### `GET /audit/manifest`
Exports a signed audit manifest for offline verification with `scripts/verify_audit_manifest.py`.

---

## 5. MLOps & Model Lifecycle

### `GET /models`
Lists all registered ML models, artifact SHA-256 hashes, status (`ACTIVE`, `SHADOW`, `ARCHIVED`), and drift metrics.

### `POST /models/sync`
Scans artifact directory, validates SHA-256 checksums, and synchronizes the registry.

### `POST /models/{model_id}/approve`
Approves a validated model for deployment (`ADMIN` only).

### `POST /models/{model_id}/activate`
Promotes an approved model to active serving status (`ADMIN` only).

### `POST /models/{model_id}/rollback`
Rolls back active model to the previously active validated version (`ADMIN` only).

### `GET /models/{model_id}/drift`
Computes real-time Population Stability Index (PSI) and 2-sample Kolmogorov-Smirnov (KS) test against baseline features.

---

## 6. Observability & Health

### `GET /health/live`
Fast liveness probe returning `200 {"status": "alive"}`.

### `GET /health/ready`
Readiness probe verifying PostgreSQL connection, Redis connection, and worker lease status. Returns `503` if unready.

### `GET /health/startup`
Startup probe verifying database migrations, model artifact integrity, and recovery.

### `GET /metrics`
Prometheus OpenMetrics endpoint exposing HTTP request counts, investigation latencies, outbox depths, and queue sizes.
