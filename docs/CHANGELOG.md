# AEGIS Engineering Changelog

All notable changes, architectural upgrades, and bug fixes across the production readiness and enterprise engineering phases are documented below.

## [v2.0.0-CONSOLE] - 2026-12-09

Reworked the Next.js console (`apps/web`) so its visual language matches the product's actual guarantee: an honest, fail-closed AML/mule detection console where analyst trust comes first. Frontend-only; no backend contract changed and no new capability claimed.

### Design system and risk model
- Added `src/lib/risk.ts` as the single source of truth for risk tiers (`LOW/MODERATE/ELEVATED/HIGH/CRITICAL`), alert severities (`LOW/MEDIUM/HIGH/CRITICAL`), `ABSTAIN_HUMAN_REVIEW`, and evidence-fusion states (`MISSING/UNAVAILABLE/NEUTRAL/NEGATIVE/POSITIVE/LOW_CONFIDENCE`). Unknown values normalise to `UNKNOWN`, never to `LOW`.
- Added a token layer (`--risk-*`, `--rail-*` CSS variables plus Tailwind `risk.*`/`rail.*`), `shadow-xs`, fade/zoom keyframes, and a reduced-motion guard.
- Added `RiskBadge`/`RiskBadgeCompact` and `SeverityBadge`; alert `MEDIUM` is mapped to the `MODERATE` risk tier for display only.
- Added currency-aware `formatCurrency` (ISO fiat, crypto codes, XRPL drops) that renders a missing amount as an em dash, never `0`.

### Shell, routing and data layer
- Next.js 16 shell: root metadata/viewport/theme-color/OG, local Geist font via `next/font`, `app/loading.tsx`, `app/error.tsx`, `app/not-found.tsx`, and dashboard-level `loading`/`error`.
- Rewrote `Sidebar`, `Navbar`, `QuickFindDialog` and `(dashboard)/layout.tsx`. Nav is role-filtered from `src/lib/nav.ts`; sign-out now uses the router and clears the cache.
- Added a persistent, non-dismissable `UNVALIDATED_RISK_INDEX` disclosure in the dashboard layout.
- Adopted `@tanstack/react-query`. Every query key includes `orgId`, so a tenant switch can never serve another organisation's cache. Identity is refreshed from `GET /auth/me` and cached; role/org are server-authoritative.
- Typed API surface for `/auth/me`, `/auth/logout`, `/system/pipeline-health`, `/models`, `/models/drift`, `/audit/verify`, `/audit/checkpoints`, `/audit/events`, `/cases/investigations`. Demo fixtures live in `src/lib/demoMocks.ts`.
- Added `DataTable` + `usePagination` primitives. Alerts use backend pagination; accounts/transactions pass server-side filters.
- `src/proxy.ts` (Next 16 replacement for `middleware.ts`) gates on a non-HttpOnly marker cookie only to avoid a blank-client flash. Real authorization stays in FastAPI; HttpOnly hardening is documented as a backend follow-up.

### Pages
- Rewrote dashboard, alerts, accounts, transactions, models, audit, health and graph.
- Split `/cases` into `CaseList`, `InvestigationStageTrace`, `EvidenceFusionPanel` and `DossierExportDialog`, and extracted the six export builders to `src/lib/dossierExports.ts` (pure, unit-tested). The 300 ms job polling and all six export formats are preserved; exports stay disabled in demo mode.
- `/cases` now surfaces `ABSTAIN_HUMAN_REVIEW` prominently and labels missing layers "Signal missing".
- Restyled `/login` onto the token system and wired it through `writeAuthSession` (token + identity cache + marker cookie).
- Graph: added D3 simulation teardown, `ResizeObserver`, a bounded-node disclosure, an honest `risk_score` missing state, and a token-driven legend.
- Data import: removed the hardcoded "Execution Verified" badge and the green-check "Automated Checks Triggered" list; the client-side column check is labelled an explicit pre-flight, not server validation.

### Tests and tooling
- Added Vitest + Testing Library unit tests: risk model, status helpers, dossier export builders, currency helpers, badges.
- Added a Playwright Chromium smoke suite (`tests/e2e`) covering every route in demo mode plus RBAC reflection (VIEWER cannot mutate the model registry or read the audit chain; role/org visible). `scripts/run_playwright_e2e.py` is unchanged and still owns the full live-stack E2E run.
- Replaced `next lint` with a flat ESLint config (`eslint.config.mjs`), added `test`/`test:e2e` scripts, and removed the unused `zustand` and `date-fns` dependencies.
- Enabled `noImplicitAny` in `tsconfig.json` as the first step toward `strict: true`.
- `npx tsc --noEmit`, `npm run lint` (0 errors), `npm run build`, `npm test` (32 tests) and `npm run test:e2e` (16 tests) all pass.

### Honesty and documentation
- `docs/CLAIMS_REGISTER.md`: new "Console (web UI) claims" section (U1-U10) with status and evidence for every user-visible assertion.
- `docs/KNOWN_LIMITATIONS.md`: new "Web Console Limitations" section (cosmetic session gate, window-scoped alert filters, bounded graph, no calibrated probability, client-side draft exports, progressive `strict`).
- `docs/AEGIS_PROJECT_DOCUMENTATION.md`: frontend stack corrected from Next.js 14 to Next.js 16 (React 19, Turbopack, TanStack Query).
- `docs/WEB_CONSOLE_REFACTOR_REPORT.md`: PR description, phase record and self-review checklist against the non-negotiable rules.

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
