# AEGIS — Full System Audit

**Audit date:** 2026-11-27  
**Repository:** `C:\Users\ADMIN\Documents\EDI PROJECT\aegis`  
**Baseline:** 164 passing tests (pre-upgrade) → **203 passing tests** (post-upgrade)  
**Method:** direct source reading, artifact hash verification, SQLite inspection, live pipeline execution, and the full pytest suite. Previous audit reports were re-verified, not trusted.

---

## 1. Component Classification

| # | Component | Location | Classification | Notes |
|---|---|---|---|---|
| 1 | FastAPI application | `apps/api/app/main.py` | **Fully functional** | Lifespan now calls `init_db()`; portable schema. |
| 2 | JWT auth / RBAC / tenant scoping | `app/core/security.py`, `dependencies.py` | **Fully functional** | Native bcrypt; access/refresh `jti`; revocation table. |
| 3 | Login brute-force protection | `app/api/v1/auth.py` | **Fully functional** | In-process per client+email limiter; Redis needed for multi-worker. |
| 4 | Account / transaction APIs | `app/api/v1/accounts_transactions.py` | **Fully functional** | Pagination; upload; explicit ingestion metrics. |
| 5 | CSV/JSON ingestion | `app/services/ingestion.py` | **Fully functional** | Chunked; idempotent; reports truncation and duplicates. |
| 6 | Case / investigation API | `app/api/v1/cases.py` | **Fully functional** | Persists real investigation history. |
| 7 | Risk timeline | `app/services/investigation_store.py` | **Fully functional** | Grounded in persisted pipeline output; returns `insufficient_data` when empty. |
| 8 | System health | `app/api/v1/system_health.py` | **Fully functional** | Live DB round-trip, artifact re-verification, honest labels. |
| 9 | Preprocessing / data quality | `ml/preprocessing/*` | **Fully functional** | Schema validation, dedup, 250 MB guard. |
| 10 | Temporal rule engine | `ml/temporal/engine.py` | **Rule-based** | Deterministic burst/pass-through/structuring rules. |
| 11 | Temporal transformer | `ml/temporal/transformer.py` | **Experimental / unavailable** | Training workflow real; shipped `.pt` has no manifest → refused. |
| 12 | Behavioral Isolation Forest | `ml/behavioral/detector.py` | **Genuine ML** | SHA-256-verified artifact; trained on 209 synthetic accounts. |
| 13 | Graph engine | `ml/graph/engine.py` | **Rule-based** | NetworkX fan-in/fan-out/conduit/cycle/shared-device. |
| 14 | Evidence fusion | `ml/fusion/engine.py` | **Rule-based (mathematical)** | Weighted index; missing-layer renormalisation; no calibrated probability. |
| 15 | SHAP explainability | `ml/explainability/engine.py` | **Genuine ML explanation** | TreeExplainer with additivity verification. |
| 16 | Evidence verification | `ml/verification/*` | **Rule-based** | Ledger assertions; fail-closed gate. |
| 17 | Threat memory | `ml/threat_memory/store.py` | **Partially functional** | Real JSON/cosine store; 3 synthetic seed records. |
| 18 | LLM narrative | `ml/llm/client.py` | **Optional / disabled** | `LLM_PROVIDER=none` → deterministic template. |
| 19 | Synthetic evaluation generators | `ml/evaluation/generator_v3*.py` | **Synthetic** | Detector-aligned; circular; not independent validation. |
| 20 | Public dataset harness | `scripts/evaluate_public.py` | **Fully functional, NOT RUN** | No dataset files present; report says `not run`. |
| 21 | Next.js console | `apps/web` | **Fully functional (API-backed)** | Mock only when `NEXT_PUBLIC_DEMO_MODE=true`. |
| 22 | Electron shell | `apps/web/electron` | **Experimental** | Manual build; not covered by tests. |
| 23 | Docker Compose | `docker-compose.yml` | **Unverified** | Not built/run in this environment. |

---

## 2. Confirmed Bugs and Fixes

### AUD-01 — SHAP always fell back to heuristics (Critical)

- **File:** `ml/explainability/engine.py`
- **Root cause:** `float(self.explainer.expected_value)` where SHAP returns `numpy.ndarray([11.37])` for IsolationForest. `TypeError` was swallowed and the engine reported `HEURISTIC_FALLBACK`.
- **Evidence:** `TypeError: only 0-dimensional arrays can be converted to Python scalars`; live engine returned `HEURISTIC_FALLBACK` while `TreeExplainer` worked.
- **Fix:** shape-validated `_single_scalar()`; feature-count validation; reconstruct `score_samples` via `-2 ** (-path_length / c)` and verify additivity; report `raw_model_output`, `decision_function`, `additivity_error`, `explanation_status`.
- **Tests:** `tests/test_shap_genuine.py` requires `model_used == IsolationForest_TreeExplainer`, `explanation_status == VERIFIED`, additivity ≤ 1e-5.
- **Acceptance:** live run reports `VERIFIED` with additivity error `0.0`.

### AUD-02 — Model registry was stale (High)

- **File:** `ml/models/model_registry.json`, `ml/registry.py`
- **Root cause:** static JSON said `UNVERIFIED` / `unverified_legacy_artifact` while runtime verified the artifact.
- **Fix:** `ModelRegistry` now builds a live snapshot from artifact + manifest hashes; `scripts/build_model_registry.py` regenerates it.
- **Acceptance:** registry reports `behavioral_isolation_forest: DEPLOYED/VERIFIED`; transformer `UNAVAILABLE/MISSING_METADATA`.

### AUD-03 — Transformer had no reproducible training path (High)

- **File:** `ml/temporal/transformer.py`
- **Root cause:** no splits, early stopping, calibration, metrics or promotion gate; checkpoint had no metadata.
- **Fix:** account-level train/val/test split, early stopping, temperature scaling, F1 threshold selection, measured metrics, documented acceptance criteria, atomic checkpoint + manifest. Added `scripts/train_transformer.py`.
- **Acceptance:** training without labels is refused; a trained checkpoint records splits/metrics/calibration/gate; un-promoted checkpoints stay out of the fused score.

### AUD-04 — Fresh SQLite database could not be created (Critical)

- **File:** `app/models/*.py`
- **Root cause:** models used PostgreSQL-only `JSONB` and dialect `UUID`; `create_all` failed on SQLite with `CompileError: can't render element of type JSONB`.
- **Fix:** `app/db/types.py` with `Uuid` and `JSON().with_variant(JSONB, "postgresql")`.
- **Tests:** `tests/test_ingestion_and_history.py::test_models_create_on_sqlite`.
- **Acceptance:** a new SQLite DB creates all 9 tables.

### AUD-05 — `DATABASE_URL` was ignored (High)

- **File:** `app/db/database.py`
- **Root cause:** SQLite engine was hardcoded.
- **Fix:** normalise `postgres://` / `postgresql://` to `asyncpg`; resolve relative SQLite paths against `apps/api`; dialect-specific pool options; credential-free health description; real `check_database()`.
- **Tests:** `tests/test_database_config.py`.

### AUD-06 — Silent ingestion truncation (Critical)

- **File:** `app/api/v1/accounts_transactions.py`
- **Root cause:** `clean_df.head(2000)` persisted; only 25 accounts analysed; exceptions swallowed.
- **Fix:** chunked persistence, configurable `MAX_INGEST_ROWS` (default 0 = no limit), duplicate detection, per-account aggregates from inserted rows only, explicit `truncated`/`skipped`/`analysis.errors` in the response.
- **Tests:** `tests/test_ingestion_and_history.py`.

### AUD-07 — Risk timeline was fabricated (Critical)

- **File:** `app/api/v1/cases.py`
- **Root cause:** risk accumulated `+18` for amounts > 5000 and `+3` otherwise.
- **Fix:** new `investigations` table; every investigation persists engine scores, model versions, evidence and trace; timeline returns real deltas or `insufficient_data: true`.
- **Tests:** `tests/test_ingestion_and_history.py::test_investigation_history_is_grounded_and_empty_is_explicit`.

### AUD-08 — System health made false claims (High)

- **File:** `app/api/v1/system_health.py`
- **Root cause:** `"mode": "ImmutableLedgerGrounded"` and hardcoded `"database": "CONNECTED"`.
- **Fix:** live DB round-trip; verification mode `RuleBasedLedgerGrounded`; `immutable_ledger: false`; model registry health; degraded-service list.

### AUD-09 — Password hashing was broken in this environment (Critical)

- **File:** `app/core/security.py`
- **Root cause:** `passlib` is incompatible with installed `bcrypt` (missing `__about__`); its backend self-test raises `ValueError: password cannot be longer than 72 bytes`.
- **Fix:** native `bcrypt.hashpw/checkpw`; explicit 72-byte limit; clear error.
- **Tests:** `tests/test_auth_security.py::test_password_hashing_roundtrip_and_bcrypt_limit`.

### AUD-10 — Refresh tokens were replayable (High)

- **File:** `app/api/v1/auth.py`
- **Root cause:** refresh issued a new pair but never invalidated the old token.
- **Fix:** `jti` on access/refresh tokens; `revoked_tokens` table; rotation on refresh; `/logout`; revocation checked in `get_current_auth`.
- **Tests:** `tests/test_auth_security.py`.

### AUD-11 — Fusion counted missing engines as zero risk (High)

- **File:** `ml/fusion/engine.py`
- **Root cause:** fixed weighted sum with contextual always 0.
- **Fix:** explicit `available_layers`; renormalise over available weights; report `layer_coverage`, `missing_layers`, `layer_contributions`, `engine_disagreement`; never claim a calibrated probability.
- **Tests:** `tests/test_fusion_coverage.py`.

### AUD-12 — Duplicate model directory (Medium)

- **Path:** `apps/api/ml/models/`
- **Root cause:** stale copy of `isolation_forest.joblib` (different hash) and old registry.
- **Fix:** removed after confirming no code references it (`rg` found only `ml/model_store.py` and the canonical `ml/models/`).

### AUD-13 — DB had zero users (Medium)

- **Root cause:** no provisioning step had been run.
- **Fix:** documented and verified `scripts/create_user.py`; migration script added. The live DB remains at 0 users until an operator runs it (intentional: no default credentials).

---

## 3. Residual Limitations

1. **No independent validation run.** Public datasets are absent. `docs/evaluation/PUBLIC_DATASETS.md` records `not run` for every dataset.
2. **Behavioral model trained on synthetic data** (209 accounts, `synthetic_seed_v1`).
3. **Transformer remains unavailable** (no manifest for the shipped checkpoint) and is excluded from the fused score.
4. **Threat memory seeds are synthetic**; real value requires analyst feedback.
5. **Contextual risk layer is not wired**; fusion reports it as missing.
6. **No calibrated fraud probability** is produced.
7. **Investigation job state is durable**, but execution is in-process: restart marks an in-flight job `INTERRUPTED` and it must be re-run. No external queue or multi-worker lease.
8. **Docker and Electron are unverified** in this environment.
9. **Login rate limiting is in-process**; multi-worker deployments need Redis.
10. **Graph performance remains experimental**; no proven benchmark.
11. **The audit log is tamper-evident, not immutable**: a per-tenant SHA-256 hash chain that is not signed or externally anchored, and only instrumented actions are recorded.

---

## 4. Test Evidence

```
python -m pytest -q
203 passed (run time varies with machine load)
```

Key suites:

- `tests/test_shap_genuine.py` — genuine SHAP + additivity
- `tests/test_database_config.py` — URL normalisation, pooling, health, dual-dialect DDL compilation
- `tests/test_ingestion_and_history.py` — SQLite schema, idempotency, truncation, grounded timeline
- `tests/test_transformer_workflow.py` — splits, calibration, gate, integrity, masking
- `tests/test_fusion_coverage.py` — missing-layer redistribution, contributions, disagreement
- `tests/test_auth_security.py` — bcrypt, rotation, revocation, brute-force limit
- `tests/test_audit_and_jobs.py` — hash-chain verification, tamper/deletion detection, durable jobs, restart recovery
