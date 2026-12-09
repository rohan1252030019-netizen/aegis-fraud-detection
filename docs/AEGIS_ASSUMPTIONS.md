# AEGIS Autonomy & Assumption Register (`feature/aegis-v2.1-coverage`)

| # | Assumption | Repo me sahi hai? | Actual File : Line | Action Taken |
|---|---|---|---|---|
| 1 | `ml/features/extractor_v2.py` exports `FEATURE_NAMES_V2` (`52` causal features) | **Haan** | `ml/features/extractor_v2.py:48-105` | Preserved `V2.0` (`52` features, `"2.0.0"`) for artifact compatibility; added `FeatureExtractorV21` (`V2.1`, `"2.1.0"`). |
| 2 | `ml/temporal/engine.py` uses lifetime `total_sent / total_recv` passthrough `[0.85, 1.15]` + structuring `2000..9999` + burst | **Partial** | `ml/temporal/engine.py:45-118` | Exact interval `[0.85, 1.15]` fixed without `+1e-5` bias; added `as_of`, windowed `24h`/`7d` passthrough, balance drain, geo velocity, micro-probe, and P1 rules. |
| 3 | `ml/graph/engine.py` has `GraphContext`, `shared_device_accounts`, fan-in/out, cycles | **Partial** | `ml/graph/engine.py:31-42`, `328-347`, `ml/graph/intelligence_v2.py:137` | Added `shared_ip_accounts` / `shared_beneficiary_accounts` / peel chains + enforced `tx_count < 3` on `topology_informative`. |
| 4 | `ml/champion.py` exists (`ChampionDetector`, `OOD` gate, `PR-AUC` selection) | **Nahi (Path alag)** | `ml/supervised/champion.py:58-390` | Used actual path `ml/supervised/champion.py`; documented mismatch instead of creating duplicate file. |
| 5 | `ml/fusion/engine_v2.py` supports `EvidenceFusionV2` & `ABSTAIN_HUMAN_REVIEW` | **Haan** | `ml/fusion/engine_v2.py:1-375` | Kept policy gate intact; aligned `temporal_rules` & `graph_intelligence_v2` `informative` flags at `< COLD_START_MIN_TX (3)`. |
| 6 | `accounts_transactions.py` handles upload, validation, sanitize | **Partial** | `apps/api/app/api/v1/accounts_transactions.py:173-351`, `apps/web/src/lib/sanitize.ts:5-11` | Schema validation & traversal guard are in backend (`ingestion.py` + `pipeline.py`, returning HTTP `400` on empty/schema failure), while CSV formula sanitization existed only in `apps/web/src/lib/sanitize.ts`; added Python `sanitize_csv_cell` in `ml/preprocessing/csv_parser.py`. |
| 7 | Core 7 required fields (`transaction_id..transaction_type`) | **Partial** | `ml/preprocessing/schema_adapter.py:19-39` | `CANONICAL_REQUIRED_COLUMNS` has 5 required columns; `currency` (`"INR"`) and `transaction_type` (`"TRANSFER"`) are optional with defaults in `DataQualityPipeline`. |
| 8 | Optional enrichment columns arrive at `/upload` but are persisted / reused later | **Gap Fixed** | `apps/api/app/services/ingestion.py:153-163`, `transaction_loader.py:34-47` | Persisted `OPTIONAL_TELEMETRY_COLUMNS` into `Transaction.metadata_json` and restored them in `_rows_to_frame`. |
| 9 | `account_balance` semantics (`PRE_TX` vs `POST_TX`) | **Haan (`PRE_TX`)** | `ml/preprocessing/schema_adapter.py:67`, `accounts_transactions.py:153-155` | Confirmed `"Pre-transaction account balance"` (`150000 - 48500 = 101500`). Exposed `ACCOUNT_BALANCE_SEMANTICS` & `BALANCE_IS_PRE_TX=True` config flags. |
| 10 | `ml/preprocessing/pipeline.py` optional `account_balance` `NaN` coercion | **Gap Found** | `ml/preprocessing/pipeline.py:254-255` | `fillna(0.0)` coerced missing balances into `0.0`; fixed to keep `NaN` so missingness flags stay accurate without altering numeric validity. |
| 11 | `TC-10` / `TC-14` invalid upload HTTP status (`400` vs `422`) | **Clarified** | `apps/api/app/api/v1/accounts_transactions.py:239, 333` | Upload/validation route returns HTTP `400` with `SCHEMA_VALIDATION_FAILED` when zero valid rows remain; `DataQualityPipeline.process` drops individual bad rows (`records_rejected >= 1`). |
| 12 | `ml/drift.py` provides `PSI` + `KS` drift monitoring | **Haan** | `ml/drift.py:12-113` | Verified `population_stability_index`, `two_sample_ks_statistic`, `assess_feature_drift`; extended schema support for V2.1 P0/P1 features. |
| 13 | Dependencies (`apps/api/requirements.txt`) | **Haan** | `apps/api/requirements.txt:1-28` | Confirmed Python 3.13, Pandas `3.0.3` (`datetime64[us, UTC]` default), NumPy `2.5.1`, scikit-learn `1.9.0`, XGBoost `3.4.1`, SHAP `0.52.0`. |

## Engineering Assumptions Recorded Under Autonomy
- **Pandemic / Pandas 3.x Epoch Safety:** Because `apps/api/requirements.txt` uses `pandas==3.0.3` (`datetime64[us, UTC]`), unix seconds MUST be extracted via `.dt.as_unit("ns").astype("int64") // 10**9`, never raw `.astype("int64") // 10**9`.
- **Same-Device Travel Continuity (`F2`):** When consecutive geolocation hops share the same non-empty `device_id` and implied velocity exceeds `geo_max_speed_kmh` slightly (or is `< 900 km/h`), severity is downgraded rather than auto-escalated as an ATO sweep.
- **FX Conversion Table (`F8`):** Offline deterministic FX reference rates are stored in configurable mapping (`DEFAULT_FX_RATES_TO_USD`) in config/module constants so no network calls are required and rates are overrideable without code changes.
- **Live PostgreSQL & Network Retraining:** No external network dataset downloads or heavy multi-seed GPU training are executed autonomously; offline `scripts/evaluate_v21_comparison.py` runs on synthetic splits and any unavailable PostgreSQL 16 service is reported honestly as `SKIPPED` (`NOT RUN` for external datasets).

## Independent Review Decisions (2026-12-06)
- **Severity policy:** Any remaining High finding blocks merge (`MERGE-READY: NO`); Medium/Low must be fixed or recorded in `docs/AEGIS_BLOCKERS.md`.
- **Graph V2 scope:** The V2 structural graph is built once per batch in `AegisPipelineOrchestrator.build_context`, stored on `PipelineContext.v2_graph_context`, and passed as `v2_context=` for every account.
- **Cold-start abstention:** Uses an explicit `insufficient_evidence` flag in `EvidenceFusionV2`, not an OOD dependency.
- **CSV sanitization:** Applied only to text/identifier columns in `DataQualityPipeline`; numeric columns are untouched; leading whitespace is handled via `raw.lstrip()`.
- **PII salt:** Production fails fast without `AEGIS_PII_MASK_SALT`; dev/test uses a random per-process `secrets.token_hex(16)` salt with one warning. No constant fallback.
- **Config precedence:** Explicit environment/`Settings` override > `config/detection_thresholds.yaml` > code fallback. `P0Config` reads YAML; the pipeline applies only explicit `Settings` overrides.
- **Payroll heuristic:** `LEGITIMATE_PAYROLL_PATTERN` is suppressed when `ASYMMETRIC_FAN_OUT` already fired; the explicit operator `payroll_allowlist` remains authoritative and still clears risk/patterns.
- **Feature count:** V2.1 is `52 + 24 = 76` features, asserted from `len(FEATURE_NAMES_V2_1)` rather than a hardcoded claim.
- **Benchmark truth:** On synthetic `seed=42`, V2.1 (76) PR-AUC matches V2.0 (52) at `0.9871`; V2.2 (103) is `0.9861`. Champion stays V2.0 (52, schema `2.0.0`) until an explicit operator promotion.


## Whole-Project Audit Decisions (2026-12-09)
- **No commits on `main`:** the repository is checked out on `main` with uncommitted XRPL feature work. To honour "never touch `main`", all audit fixes were left in the working tree; they are not committed. Stage/commit them on a dedicated branch when the owner decides.
- **XRPL connector is single-tenant by process:** one `XrplIngestionService` instance serves one organization at a time. `start`/`stop`/`status` enforce ownership (409/403/scrubbed status) rather than attempting per-org multiplexing.
- **Rate-limiter bound:** the in-process fallback keeps at most `MAX_IN_PROCESS_BUCKETS = 4096` buckets and evicts the oldest ~10% under pressure. Redis mode is unchanged. Eviction favours availability over perfect long-window accounting when the store is saturated.
- **Metric labels:** HTTP metrics label by the matched route template (`/api/v1/accounts/{account_id}`), with `__unmatched__` for 404s. Raw paths are never used as label values.
- **XRPL account cap:** a single connector start accepts at most 50 watched accounts (each poll page is one upstream JSON-RPC call per account).
- **Dev-toolchain npm advisories are accepted, not ignored silently:** they exist only in `electron`/`electron-builder` devDependencies, are absent from `npm audit --omit=dev`, and require an Electron major upgrade to clear. Recorded as blocker B7.
- **Verification scripts are trusted operator tooling:** `scripts/*` run with `python` (not `-O`), so their `assert` checks are intentional; `# nosec B310` marks fixed loopback HTTP URLs.

- **Investigation cancellation is cooperative, never abrupt:** `cancel_job()` persists `cancel_requested` and a terminal status; the local worker observes it through its 15 s lease heartbeat and stage checkpoints. Forcibly cancelling the asyncio task could interrupt an `aiosqlite` commit and leave a pooled connection holding a write transaction, which locks the whole SQLite database. Celery revoke remains `terminate=False`.
- **Coverage must be measured with `--cov=apps/api/app --cov=ml`:** `--cov=app` silently misses `apps/api/app` in this layout because tests import `apps.api.app...`. The reported 83% line coverage uses the explicit path form.
- **The deep E2E uses a throwaway SQLite file and a real uvicorn process:** it exercises the app exactly as `npm run dev` / `uvicorn` does (one event loop for requests and local investigation tasks). It is a verification probe, not a production load test.
- **Operator study scripts are verified at their entry points:** `audit_leaks.py`, `run_scientific_validation.py`, `evaluate_fusion_study.py`, `run_phase6_phase7_study.py` and `generate_v2_docs.py` ran to exit 0 with reduced-size inputs. `run_cross_generator_validation.py` writes its report but aborts during native interpreter teardown on this Windows/Python 3.13 + torch 2.11 host (blocker B10); no study result was fabricated from it.
