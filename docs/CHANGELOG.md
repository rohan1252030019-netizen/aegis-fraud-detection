# AEGIS Engineering Changelog

All notable changes, architectural upgrades, and bug fixes across the production readiness and enterprise engineering phases are documented below.

## [v2.0.0-PROD-UPGRADE] - 2026-11-30

### Phase 0: Audit & Critical Bug Fixes
- **Audit:** Conducted comprehensive repository audit documented in `docs/PRODUCTION_READINESS_AUDIT.md`.
- **Fixed:** Resolved 6 `F821 NameError` crashes in `scripts/evaluate_public.py` where undefined `max_rows` was referenced instead of `args.max_rows`.
- **Fixed:** Cleaned all 87 baseline `ruff` lint errors across API and scripts.
- **Fixed:** Corrected undefined `updated_at` column in `organizations` table.
- **Fixed:** Corrected `assess_account` signature in behavioral anomaly detector test harnesses.

### Phase 1: PostgreSQL Production Database & Alembic Migrations
- **Alembic Engine:** Created `apps/api/alembic.ini`, `apps/api/alembic/env.py`, baseline migration `0001_baseline_schema.py`, and production hardening migration `0002_production_hardening.py`.
- **Automatic Stamping:** Updated `scripts/migrate_database.py` with automatic version stamping for existing databases.
- **Connection Reliability:** Implemented asyncpg connection pooling, timeouts, and transaction boundary rollbacks in `apps/api/app/db/database.py`.
- **Verification:** Verified live against PostgreSQL 16 on WSL2 (`test_postgres_migration_and_schema_parity` and `test_postgres_full_lifecycle_and_concurrent_audit` passing).

### Phase 2: Distributed Investigation Engine & Transactional Outbox
- **Bounded Ingestion:** Created `apps/api/app/services/transaction_loader.py` enforcing bounded 1-hop and 2-hop subgraph queries (`INVESTIGATION_MAX_TX_ROWS=25000`) preventing memory exhaustion.
- **Job State Machine:** Upgraded `apps/api/app/services/job_store.py` with comprehensive state transitions (`PENDING`, `QUEUED`, `RUNNING`, `RETRYING`, `COMPLETED`, `FAILED`, `CANCEL_REQUESTED`, `CANCELLED`, `INTERRUPTED`).
- **Worker Leases & Heartbeats:** Added atomic conditional lease updates and heartbeats preventing duplicate execution and job theft.
- **Transactional Outbox:** Added `job_outbox` table ensuring zero job loss during broker outages.
- **Celery Integration:** Added `apps/api/app/worker/celery_app.py` and `apps/api/app/worker/tasks.py` with seamless in-process leased worker fallback for local development.

### Phase 3: Cryptographically Verifiable Audit Trail
- **Canonical Schema v2:** Implemented strict key-sorted, UTF-8 normalized canonical event serialization with recursive redaction of sensitive credentials and keys.
- **PostgreSQL Concurrency:** Added `pg_advisory_xact_lock` for serializing audit sequence numbers under high concurrency.
- **Ed25519 Signatures:** Added asymmetric signing with external key management (`apps/api/app/services/audit_crypto.py`).
- **Checkpoints & Anchoring:** Added signed periodic checkpoints (`audit_checkpoints` table) and external anchoring adapters (local filesystem WORM and S3 Object Lock in `apps/api/app/services/audit_anchor.py`).
- **Auditor Script:** Created offline verification tool `scripts/verify_audit_manifest.py`.

### Phase 4–8: Scientific ML Validation, Baselines, Calibration & MLOps
- **Provenance & Anti-Leakage:** Created `ml/evaluation/provenance.py` implementing temporal and entity-disjoint splitting.
- **Calibration Contract:** Hardened `ml/fusion/evidence.py` to output `score_type="UNVALIDATED_RISK_INDEX"` and `calibration_status="UNAVAILABLE"` in live serving until validated bank calibrators exist.
- **Multi-Model Baselines:** Implemented 3-seed multi-model benchmarks in `ml/evaluation/scientific_validation.py` comparing LogisticRegression, RandomForest, XGBoost, and IsolationForest across full ablations.
- **XAI Fidelity:** Built `ml/explainability/fidelity.py` testing SHAP additivity, progressive feature deletion, insertion, and stability.
- **Drift Monitoring & MLOps:** Added Population Stability Index (PSI) and 2-sample Kolmogorov-Smirnov (KS) drift detection in `ml/drift.py`. Added model lifecycle table `model_lifecycle_records` and approval/rollback APIs in `ml/lifecycle.py`.

### Phase 9–10: Security Hardening & Enterprise Observability
- **Rate Limiting:** Added Redis-backed distributed rate limiter with in-memory fallback in `apps/api/app/core/rate_limit.py`.
- **RBAC User Management:** Added `/api/v1/auth/users` endpoints for tenant administrator user provisioning.
- **Upload Hardening:** Enforced directory traversal validation (`validate_upload_filename`) rejecting path separators in multipart file uploads.
- **Global 403 Audit:** Added automatic audit event logging for unauthorized resource access attempts (`AUTHZ_DENIED`).
- **Security Headers:** Added HTTP response security headers (CSP, HSTS, X-Frame-Options, X-Content-Type-Options) and 270 MB request body limit guard.
- **Observability:** Added Prometheus metrics endpoint (`GET /metrics`), structured JSON logging with correlation IDs, and separate `/health/live`, `/health/ready`, and `/health/startup` probes.

### Phase 11–13: Containerization, Disaster Recovery & Load Testing
- **Docker Hardening:** Updated `docker/api/Dockerfile` with non-root `aegis` user, pinned requirements, config copies, and container healthchecks.
- **Docker Compose:** Updated `docker-compose.yml` with postgres, redis, migrate, api, worker, beat, web, and prometheus services.
- **Backup & Restore:** Created `scripts/backup_restore.py` supporting full logical backups with SHA-256 archive manifests.
- **Load Testing:** Executed concurrency load testing via `scripts/load_test.py` recording 420 requests with 0 errors (`451.19 RPS` on liveness probe, `9.07 ms` p50).

### Phase 14–15: Frontend Upgrades & CI/CD Pipeline
- **Sanitization:** Added CSV formula injection protection (`'=','+','-','@'`) and HTML sanitization in `apps/web/src/lib/sanitize.ts`.
- **Dynamic Dashboard:** Removed hardcoded `1.9k / 24 / 18 / 14` risk badges; wired dynamic risk tier aggregation.
- **Audit UI:** Built full `/audit` management page supporting real-time chain verification, checkpoint creation, and manifest export.
- **MLOps UI:** Added live PSI/KS drift indicators and approval/rollback buttons to `/models`.
- **CI/CD Pipeline:** Created `.github/workflows/ci.yml` running linting, TypeScript compilation, Next.js build, and backend test suites.
