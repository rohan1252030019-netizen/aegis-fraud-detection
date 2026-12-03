# AEGIS — Final Upgrade Report

**Date:** 2026-11-30  
**Scope:** full audit, critical bug fixes, and genuine upgrades to detection, explainability, data handling, security and documentation.  
**Baseline:** 164 passing tests at audit start.  
**Result:** **203 passing tests**, no existing test weakened or removed.

---

## 1. Executive Summary

The audit found that several components were **not doing what the documentation and UI implied**:

- SHAP never returned genuine attributions; a `numpy` scalar-conversion error silently forced a heuristic fallback on every run.
- A fresh SQLite database could not be created because models used PostgreSQL-only types.
- `DATABASE_URL` was ignored, so PostgreSQL deployment was impossible.
- Uploads silently truncated at 2,000 rows and 25 analysed accounts.
- The risk timeline fabricated a curve (`+18` for large amounts).
- System health claimed an immutable ledger and a hardcoded `CONNECTED` database.
- Password hashing was completely broken with the installed `bcrypt`.
- Refresh tokens could be replayed indefinitely.
- Fusion counted a missing contextual engine as measured zero risk.

All of these are fixed. The platform now labels what it does not know instead of inventing it. No dataset was downloaded, no synthetic result was presented as real, and no model metadata was fabricated.

---

## 2. What Changed

### 2.1 Explainability — genuine SHAP (AUD-01)

- `_single_scalar()` handles SHAP's array-valued `expected_value`.
- Feature count and order are validated before attribution.
- Additivity is verified against the model's `score_samples` output.
- Status is `VERIFIED` only when the reconstruction matches; otherwise `HEURISTIC_FALLBACK` with an explicit reason.
- Raw path-length output, decision function and additivity error are exposed.

Live evidence: base `11.3705946`, SHAP sum `-3.8860914`, reconstructed `-0.59021332` equals `score_samples`; additivity error `0.0`.

### 2.2 Model registry (AUD-02)

- `ml/registry.py` builds a live snapshot from artifact and manifest hashes.
- `scripts/build_model_registry.py` regenerates `ml/models/model_registry.json`.
- Behavioural model: `DEPLOYED / VERIFIED`.
- Transformer: `UNAVAILABLE / MISSING_METADATA` (no manifest for the shipped `.pt`).

### 2.3 Transformer workflow (AUD-03)

- Account-level train/validation/test splits.
- Early stopping, temperature scaling and F1 threshold selection.
- ROC-AUC, PR-AUC, Brier and ECE metrics.
- Documented promotion gate; `PROMOTED` is required before fusion.
- Fusion additionally requires `AEGIS_ENABLE_TRANSFORMER_FUSION=true`.
- `scripts/train_transformer.py` refuses to train without grounded label JSON.

### 2.4 Database portability (AUD-04, AUD-05)

- `app/db/types.py`: `GUID = Uuid`, `JSONType = JSON().with_variant(JSONB(), "postgresql")`.
- `app/db/database.py`: URL normalisation, relative SQLite path resolution, dialect-specific pooling, real `check_database()`, credential-free descriptions.
- `config.py` loads the repo `.env` first.
- `scripts/migrate_database.py` creates only missing tables and is safe to re-run.

### 2.5 Ingestion honesty (AUD-06)

- Chunked inserts; in-file and database deduplication; idempotent re-upload.
- Aggregates computed only from inserted rows.
- `MAX_INGEST_ROWS` and `MAX_ANALYZED_ACCOUNTS` configurable; default `0` means no explicit cap.
- Every response reports inserted, skipped, truncated, errors and warnings.
- Filename validation rejects separators, `..` and null bytes.

### 2.6 Grounded timeline (AUD-07)

- New `investigations` table persists real engine scores, model versions, evidence and trace.
- `/cases/{id}/timeline` reads persisted history and returns real deltas.
- With no history it returns `insufficient_data: true` and a reason.

### 2.7 Honest system health (AUD-08)

- Live database round-trip.
- Artifact re-verification and registry health.
- Transformer provenance reported truthfully.
- Verification mode `RuleBasedLedgerGrounded`, `immutable_ledger: false`.
- Degraded-service list and actual LLM provider state.

### 2.8 Authentication and security (AUD-09, AUD-10)

- Native `bcrypt` replaces the incompatible `passlib` path; explicit 72-byte policy.
- Access and refresh tokens carry a `jti`.
- Refresh rotates and revokes the presented token; replay is rejected.
- `/logout` revokes the access token and an optional refresh token.
- `get_current_auth` rejects revoked JTIs.
- Login brute-force limiter: 5 attempts / 60 s per client+email, configurable.
- `tests/test_auth_security.py` covers bcrypt limits, rotation, revocation and throttling.

### 2.9 Fusion coverage and uncertainty (AUD-11)

- `available_layers` marks genuinely unavailable engines as missing.
- Weights are renormalised over available layers; coverage is reported.
- Per-layer contributions, missing layers and engine disagreement are returned.
- Degraded behavioural detection is excluded rather than scored as zero.
- Contextual layer is reported missing (no feature source is wired).
- Output explicitly states it is a risk index, not a calibrated probability.

### 2.10 Frontend honesty

- New **Evidence Fusion** panel shows per-layer contributions, coverage, missing layers, raw weighted score, disagreement and calibration status.
- SHAP panel shows `explanation_status`, additivity verification and fallback reason.
- Fabricated export defaults (`"CRITICAL"`, `"Mule Syndicate Aggregator"`, `"TreeExplainer (XGBoost/LightGBM)"`, `"Llama 3 8B"`, `"5 checks passed"`) replaced with `not reported`.
- SHAP contribution signs are now correct; impact text says "Raises/Lowers the risk index".
- Dashboard shows live pipeline health, degraded services, transformer state and registry status.
- Dashboard fabricated trends (`+3.8%`, `SLA < 2h avg`) and hardcoded cohort counts removed.
- The velocity chart is explicitly empty outside demo mode.

### 2.11 Audit trail, durable jobs and operations console

- **Tamper-evident audit log** (`audit_events`): per-tenant SHA-256 hash chain with `seq`, `prev_hash`, `entry_hash`; `/audit/events` and `/audit/verify` expose it, and `BROKEN` marks `audit_trail` degraded in health. Login, failed login, rate-limit denial, refresh rotation, revoked-token replay, logout, ingestion, investigation lifecycle and case decisions are instrumented.
- **Durable investigation jobs** (`investigation_jobs`): snapshots are upserted at start, stage boundaries and completion. Startup marks orphaned PENDING/RUNNING jobs `INTERRUPTED` with a reason, and a cancel cannot be overwritten by a racing worker snapshot. Execution is still in-process; this is stated, not hidden.
- **Model Intelligence page** (`/models`): live registry entries with artifact verification, SHA-256 prefix, provenance, calibration status and `used_in_fused_score`.
- **System Health page** (`/health`): live per-service status, degraded list, DB check, registry health, durable job counts and audit-chain state.
- **Demo metrics removed from the shell**: the sidebar's `99.9%` and `Latency: 14ms` were fabricated and are replaced with the live pipeline status and real signed-in identity (`/auth/me`).
- **Migration verified**: `scripts/migrate_database.py` created `audit_events` and `investigation_jobs` on the live SQLite database (9 → 11 tables, `CONNECTED`).

---

## 3. Verification Evidence

### 3.1 Test suite

```text
python -m pytest -q
203 passed in 64.08 s
```

New suites:

| Suite | Tests | Covers |
|---|---:|---|
| `tests/test_shap_genuine.py` | 3 | Genuine TreeExplainer, additivity, fallback labelling |
| `tests/test_database_config.py` | 7 | URL normalisation, SQLite path, pooling, health, redaction, dual-dialect DDL |
| `tests/test_ingestion_and_history.py` | 5 | SQLite schema, idempotency, truncation, grounded timeline |
| `tests/test_transformer_workflow.py` | 5 | Splits, calibration, gate, integrity, masking |
| `tests/test_fusion_coverage.py` | 5 | Missing-layer redistribution, contributions, disagreement |
| `tests/test_auth_security.py` | 4 | bcrypt limits, rotation, revocation, throttling |
| `tests/test_audit_and_jobs.py` | 10 | hash-chain verification, tamper/deletion/gap detection, tenant isolation, durable jobs, restart recovery, cancel race |

### 3.2 Live pipeline

Account `ACC_1024` on the synthetic sample:

| Field | Value |
|---|---|
| Composite | 63.8 / 100 |
| Risk level | HIGH |
| Raw weighted score | 57.4 |
| Layer coverage | 0.90 |
| Missing layers | `["contextual"]` |
| Engine disagreement | 28.31 |
| Confidence | 0.86 |
| SHAP | `IsolationForest_TreeExplainer`, `VERIFIED`, additivity 0.0 |
| Transformer | `MISSING_METADATA`, excluded |
| Probability calibrated | `false` |

### 3.3 Ingestion smoke test

500-row upload → 500 inserted, 50 accounts. Identical re-upload → 0 inserted. Two persisted timeline entries with real deltas. `SMOKE OK`.

### 3.4 Database migration

```text
# first pass
Tables before: 7
Tables after:  9
Created: ['investigations', 'revoked_tokens']
Health: CONNECTED (1.62 ms)

# audit/job pass
Tables before: 9
Tables after:  11
Created: ['audit_events', 'investigation_jobs']
Health: CONNECTED (7.68 ms)
```

### 3.5 Frontend

```text
npx tsc --noEmit
(no output — clean)

npm run build
✓ Compiled successfully
✓ Generating static pages (14/14)
Routes: /, /accounts, /alerts, /cases, /dashboard, /data-import, /graph,
        /health, /login, /models, /transactions
```

### 3.6 Live audit/job smoke test (disposable database)

```text
python <temp>/aegis_smoke_audit_jobs.py
SMOKE OK
job_id=69cfc615-9fab-4531-80f4-77acfc3a8fe2
composite=24.5
audit_events=3
audit_head=d28b36c1e4189743...
```

The run logged in, recorded `AUTH_LOGIN`, verified the chain, started a real
investigation, read the durable row with `live: false` after clearing the
in-memory job map, and re-verified the chain with `INVESTIGATION_STARTED` and
`INVESTIGATION_COMPLETED` entries.

---

## 4. Public Dataset Status

`python scripts/evaluate_public.py` reports **`not run`** for every dataset:

- IBM AML HI-Small / HI-Medium / LI-Small / LI-Medium — files absent
- PaySim — file absent
- Elliptic — files absent

No download was attempted. No synthetic substitute was used. No result is claimed.

---

## 5. Remaining Blockers (Explicit)

1. **No real or independently labelled dataset is present.** Independent validation cannot be run offline. The harness is ready; the files are not.
2. **No grounded labels exist for transformer training.** The workflow is implemented and refuses heuristic labels, but no checkpoint can be promoted.
3. **PostgreSQL and Docker Compose are unverified.** The code supports PostgreSQL; no live server or container build was exercised here.
4. **Investigation execution is in-process.** Job state is durable and restart recovery marks orphans `INTERRUPTED`, but there is no external queue, retry or multi-worker lease; an interrupted job must be re-run.
5. **Threat memory remains a single-node JSON store.**
6. **The audit log is tamper-evident, not immutable.** It is a SHA-256 hash chain, not signed or externally anchored, so full database write access can forge it.
7. **No calibrated fraud probability.**
8. **No independent penetration test or compliance/legal review.**
9. **The Electron shell is experimental and unsigned.**
10. **The local database has 0 users** until `scripts/create_user.py` is run. This is intentional (no default credentials).

---

## 6. Files Changed (high level)

Backend / ML:

- `ml/explainability/engine.py`
- `ml/registry.py`, `scripts/build_model_registry.py`
- `ml/temporal/transformer.py`, `scripts/train_transformer.py`
- `ml/fusion/engine.py`, `ml/fusion/evidence.py`
- `apps/api/app/db/database.py`, `apps/api/app/db/types.py`
- `apps/api/app/services/ingestion.py`
- `apps/api/app/services/investigation_store.py`
- `apps/api/app/services/investigation_manager.py`
- `apps/api/app/services/job_store.py`
- `apps/api/app/services/audit_log.py`
- `apps/api/app/services/pipeline_orchestrator.py`
- `apps/api/app/api/v1/accounts_transactions.py`
- `apps/api/app/api/v1/cases.py`
- `apps/api/app/api/v1/audit.py`
- `apps/api/app/api/v1/system_health.py`
- `apps/api/app/api/v1/auth.py`
- `apps/api/app/main.py`
- `apps/api/app/core/security.py`
- `apps/api/app/core/dependencies.py`
- `apps/api/app/models/*` (portable types, `RevokedToken`, `Investigation`, `AuditEvent`, `InvestigationJobRecord`)

Scripts / frontend:

- `scripts/migrate_database.py`
- `apps/web/src/app/(dashboard)/cases/page.tsx`
- `apps/web/src/app/(dashboard)/dashboard/page.tsx`
- `apps/web/src/app/(dashboard)/models/page.tsx`
- `apps/web/src/app/(dashboard)/health/page.tsx`
- `apps/web/src/components/layout/Sidebar.tsx`

Documentation:

- `README.md`
- `docs/audit/FULL_SYSTEM_AUDIT.md`
- `docs/ARCHITECTURE.md`
- `docs/SETUP_GUIDE.md`
- `docs/API_REFERENCE.md`
- `docs/MODEL_CARDS.md`
- `docs/DATASET_CARDS.md`
- `docs/EVALUATION_REPORT.md`
- `docs/SECURITY_AUDIT.md`
- `docs/THREAT_MODEL.md`
- `docs/DEPLOYMENT_GUIDE.md`
- `docs/RESEARCH_METHODOLOGY.md`
- `docs/CLAIMS_REGISTER.md`
- `docs/KNOWN_LIMITATIONS.md`
- `docs/FINAL_UPGRADE_REPORT.md` (this file)

---

## 7. Bottom Line

AEGIS now **executes and verifies** its core claims:

- genuine, additive SHAP on a hash-verified model;
- a database that works on SQLite and is configured for PostgreSQL;
- ingestion that reports every row it touched;
- a timeline grounded in persisted investigations;
- fusion that distinguishes "missing" from "zero";
- authentication that rotates and revokes tokens;
- a tamper-evident audit chain that is actually re-verified;
- durable job state that reports interruption instead of phantom progress;
- a UI that says `not reported` instead of inventing a value.

It still has **no independent performance validation**, **no promoted transformer**, and **no immutable audit log** (the chain is tamper-evident, not immutable). Those are stated plainly in the README, model cards, claims register, evaluation report and known-limitations page rather than hidden.
