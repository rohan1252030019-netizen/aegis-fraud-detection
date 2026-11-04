# AEGIS Claims Register

**Purpose.** This register maps every public product, documentation and patent-oriented claim to the code that supports it, the evidence that exercises it, and its current status. It is the source of truth for the claims freeze and the working draft of the patent claim-to-code map.

**Last updated:** 2026-11-05 (after the B1-B7 correctness sprint)  
**Scope:** README, `docs/*`, web UI text, export templates, mock data and API responses.  
**Rule:** if a claim is not listed here with evidence, do not put it in a public document or demo.

## Status definitions

| Status | Meaning |
| :--- | :--- |
| **Implemented** | Code exists, is exercised by a test or reproducible command, and the public wording matches what the code does. |
| **Partial** | Some code exists, but a material limitation is documented and the public wording has been softened. |
| **Planned** | Not implemented. May appear only with an explicit "planned" label. |
| **Removed** | The claim was unsupported and has been deleted or replaced. It must not reappear without new evidence. |

## 1. Product and documentation claims

| # | Public claim | Status | Evidence (code) | Evidence (test / run) | Notes and limits |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | AEGIS runs a 12-stage investigation pipeline | **Implemented** | `config/pipeline_stages.json`; `apps/api/app/services/investigation_manager.py`; `apps/api/app/services/pipeline_orchestrator.py`; `apps/web/src/lib/pipelineStages.ts` | `tests/test_stage_config.py` (6 tests); `python scripts/generate_stage_config.py --check` | README, API trace and UI read the same config. The orchestrator executes 10 stages by design; ingestion and final dossier packaging are outside it. |
| 2 | Data ingestion validates schema, size and malformed rows | **Implemented** | `ml/preprocessing/pipeline.py`; `ml/preprocessing/schema_adapter.py`; `apps/api/app/api/v1/accounts_transactions.py` | `tests/test_data_ingestion.py` (15 tests) | 250 MB limit and canonical-column checks are tested. Uploads require a write role. |
| 3 | Temporal velocity, pass-through and structuring rules | **Implemented** | `ml/temporal/engine.py` | `tests/test_aegis_pipeline.py::test_temporal_and_transformer_engine` | Rules are deterministic. Thresholds are not independently calibrated. |
| 4 | PyTorch Transformer sequence model | **Partial** | `ml/temporal/transformer.py`; `ml/model_store.py` | `tests/test_model_provenance_b4.py` | Experimental. A missing, corrupt or hash-mismatched checkpoint produces a degraded state, never random weights. Its output is excluded from the fused score because no verified checkpoint exists. |
| 5 | Isolation Forest behavioral profiling | **Implemented** | `ml/behavioral/detector.py`; `ml/models/isolation_forest.joblib`; `ml/models/isolation_forest_meta.json` | `tests/test_model_provenance_b4.py`; `tests/test_aegis_pipeline.py::test_behavioral_detector` | Artifact is SHA-256 verified against a committed manifest. Training is an explicit script (`scripts/train_models.py`), never a side effect of scoring. Retrained on `synthetic_seed_v1` (209 samples); not calibrated on real bank data. |
| 6 | Graph correlation (fan-in, fan-out, conduits, cycles, shared devices) | **Implemented** | `ml/graph/engine.py` | `tests/test_aegis_pipeline.py::test_graph_correlation_engine` | Operates on the supplied transaction frame; it is not a streaming graph database. |
| 7 | Weighted multi-layer evidence fusion | **Implemented** | `ml/fusion/engine.py` | `tests/test_aegis_pipeline.py::test_evidence_fusion_mathematics` | Weighted sum, not Bayesian calibration. Contextual weight is reserved and receives no score. |
| 8 | Heuristic confidence estimate | **Partial** | `ml/fusion/engine.py`; `ml/verification/gate.py` | Same test; `tests/test_verification_b1.py` | Not statistically calibrated. The verifier caps confidence at 49% and the risk label at `ELEVATED` when a narrative is ungrounded. |
| 9 | SHAP feature attribution | **Implemented** | `ml/explainability/engine.py` | `tests/test_aegis_pipeline.py::test_shap_explainability` | TreeExplainer over the Isolation Forest. Explanations describe the model, not causality. |
| 10 | Rule-based evidence verification against the ledger | **Implemented** | `ml/verification/engine.py` | `tests/test_verification_b1.py` (15 tests) | Verifies transaction existence, exact amount (0.01 tolerance), sender, receiver, timestamp, account existence and configurable `TX_`/`TXN` identifiers. Rejects prompt-injection text and fails closed. It is an assertion checker, not a theorem prover. |
| 11 | LLM narrative claim verification | **Implemented** | `ml/verification/engine.py::verify_llm_claims`; `apps/api/app/services/pipeline_orchestrator.py`; `ml/verification/gate.py` | `tests/test_verification_b1.py` | Narrative claims are verified before dossier release. Ungrounded narratives are withheld, confidence is capped and the risk label is capped. No anti-hallucination rate has been measured, so no percentage is claimed. |
| 12 | Local Ollama advisory narrative | **Partial** | `ml/llm/client.py` | `tests/test_aegis_pipeline.py::test_end_to_end_orchestrator` (fallback path) | Optional and on-premise. `LLM_PROVIDER=none` is the default and disables the client without monkeypatching. Generated text is advisory and only reaches a dossier after verification. |
| 13 | Threat-memory similarity search | **Implemented** | `ml/threat_memory/store.py` | `tests/test_threat_memory_b6.py` | JSON store with in-memory cosine search. Writes are atomic under a process-wide lock; corrupt stores are quarantined and reported degraded; seed records are labelled `SYNTHETIC_SEED`. Single-node only. |
| 14 | Analyst feedback updates the case/threat memory | **Implemented** | `apps/api/app/api/v1/cases.py` | `tests/test_threat_memory_b6.py` | Feedback resolves the case account inside the tenant, computes the real behavioural feature signature from that tenant's transactions, and refuses to store a fabricated signature. No immutable audit table yet. |
| 15 | Case investigation API and live stage progress | **Partial** | `apps/api/app/services/investigation_manager.py`; `apps/api/app/api/v1/cases.py` | `tests/test_stage_config.py`; `tests/test_security_b5.py` | Jobs are held in process memory and are lost on restart. Ingestion query is capped at 2,000 rows. Jobs are tenant-scoped and dossier reads require a dossier role. |
| 16 | Export a compliance dossier (PDF/HTML/MD/CSV/TXT/JSON) | **Partial** | `apps/web/src/app/(dashboard)/cases/page.tsx` | Manual UI build (`npx tsc --noEmit` passes) | Client-side templates. Exports are drafts for review, not filed SARs, and are not cryptographically signed. Exports are disabled in demo mode. |
| 17 | Twelve-stage progress and per-stage latency trace | **Implemented** | `config/pipeline_stages.json`; orchestrator trace | `tests/test_stage_config.py`; `tests/test_evaluation_stage_mapping.py` | Durations are monotonic measurements from the current process. The evaluation now reports mean, p50, p95 and p99 per stage. |
| 18 | Synthetic benchmark: AEGIS precision 100%, recall 64%, F1 0.7805, PR-AUC 0.9804, FPR 0% | **Partial** | `scripts/evaluate_pipeline.py`; `docs/EVALUATION.md` | Generated run, 2026-11-04 | Time-based split (105 train / 105 test accounts, disjoint namespaces). Cohort is generated in-script and detector-aligned, so the comparison is circular. XGBoost reaches 100% recall on the same generated labels; it is an upper bound, not a deployable result. |
| 19 | Model artifact provenance and integrity | **Implemented** | `ml/model_store.py`; `ml/models/*.json` manifests | `tests/test_model_provenance_b4.py` (12 tests) | SHA-256 and metadata verify every artifact before use. Mismatches are refused and degrade the component. The transformer has no verified checkpoint, so it remains degraded and experimental. |
| 20 | RBAC (Viewer/Analyst/Investigator/Admin/Super Admin) | **Implemented** | `apps/api/app/core/dependencies.py`; `apps/api/app/api/v1/*.py` | `tests/test_security_b5.py` (15 tests) | Explicit write, dossier and admin roles. No development bypass. `/register` is absent; accounts are provisioned with `scripts/create_user.py`. Every `/api/v1` route requires a bearer token except login and refresh; `/health` stays open. |
| 21 | Tenant / organisation isolation | **Implemented** | `apps/api/app/core/dependencies.py`; `apps/api/app/api/v1/*.py`; `apps/api/app/services/investigation_manager.py` | `tests/test_security_b5.py` | Every tenant-owned query is scoped by `org_id`. Tenant-less users receive 403. Cross-tenant case and job lookups return 404 to prevent enumeration. |
| 22 | Explicit demo mode with synthetic-data banner | **Implemented** | `apps/web/src/lib/api.ts`; `apps/web/src/components/layout/ApiModeBanner.tsx` | `tests/test_frontend_demo_mode.py` (4 tests); `npx tsc --noEmit` | Mocks and simulated ingestion require `NEXT_PUBLIC_DEMO_MODE=true`. Outside demo mode, API failures clear the view, show a real error and dispatch a banner event. Demo exports are disabled and demo data is labelled. |
| 23 | 250 MB upload limit | **Implemented** | `ml/preprocessing/pipeline.py`; `apps/api/app/api/v1/accounts_transactions.py` | `tests/test_data_ingestion.py::test_file_size_*` | Boundary tests cover 249 MB, exactly 250 MB, 251 MB and 470 MB. |
| 24 | Desktop (Electron) packaging | **Partial** | `apps/web/electron/` (untracked); `scripts/run_desktop.ps1` (untracked) | Manual build only | Not covered by the audit or CI; treat it as an experimental shell. The user's uncommitted desktop changes were not modified. |
| 25 | Docker Compose deployment | **Partial** | `docker-compose.yml`; `docker/api/Dockerfile`; `docker/web/Dockerfile` | Not built or run in this environment | Defaults to `ENVIRONMENT=production`, requires `SECRET_KEY` and `DB_PASSWORD`, includes missing ML runtime dependencies, creates the web `public` directory and runs as a non-root user. Still unverified end-to-end. |

## 2. Patent-oriented claim map (draft)

This table is an engineering aid only. **Every row marked "legal review" needs patent attorney review before it is used in a filing, claim chart or investor document.** It does not assert novelty, inventorship or infringement.

| Patent / spec reference | Claim theme | Code | Status | Legal review |
| :--- | :--- | :--- | :--- | :--- |
| Patent Cl. 1 / VIT FF180 §2.2 | Temporal anomaly detection | `ml/temporal/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 1 / VIT FF180 §2.2 | Neural sequence transformer | `ml/temporal/transformer.py` | Partial (experimental, no verified checkpoint) | **Needs patent attorney review** |
| Patent Cl. 2 / VIT FF180 §2.1 | Behavioral anomaly detection | `ml/behavioral/detector.py` | Implemented (verified artifact) | **Needs patent attorney review** |
| Patent Cl. 3 / VIT FF180 §2.3 | Graph correlation and ring topology | `ml/graph/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 4 / VIT FF180 §2.4 | Multi-layer evidence fusion | `ml/fusion/engine.py` | Implemented (weighted sum) | **Needs patent attorney review** |
| Patent Cl. 5 / VIT FF180 §2.4 | SHAP explainability | `ml/explainability/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 6 / VIT FF180 §2.3 | Evidence verification / hallucination guardrail | `ml/verification/engine.py`; `ml/verification/gate.py` | Implemented (rule-based, fail-closed) | **Needs patent attorney review** |
| Patent Cl. 7 / VIT FF180 §2.5 | Threat memory retrieval | `ml/threat_memory/store.py` | Implemented (single-node JSON store) | **Needs patent attorney review** |
| Patent Cl. 7 / VIT FF180 §2.5 | Locally hosted investigation intelligence | `ml/llm/client.py` | Partial (advisory, verifier-gated) | **Needs patent attorney review** |
| Patent Cl. 8 | What-if evidence ablation | `apps/api/app/api/v1/cases.py` | Implemented | **Needs patent attorney review** |
| VIT FF180 §4 | Auditable case workflow and feedback | `apps/api/app/api/v1/cases.py` | Partial (no immutable audit chain) | **Needs patent attorney review** + compliance review |

## 3. B1-B7 hardening closure

| Item | Commit | Result |
| :--- | :--- | :--- |
| Step 0 | `e182764` | Evaluation derives stage buckets from `config/pipeline_stages.json`, aborts on unknown stages, reports mean/p50/p95/p99. |
| B1 | `7194a1f` | LLM claims verified against the ledger (amount, timestamp, sender, receiver, `TX_`/`TXN`), prompt injection rejected, fail-closed dossier gate caps confidence and risk label. |
| B2 | `9159a36` | Z3 removed and locked out by a regression test; only honest negative mentions remain. |
| B3 | `f39170b` | Mock/simulated data requires explicit demo mode; real errors and retry outside demo; demo banner; demo exports disabled. |
| B4 | `a4f15e9` | One canonical model directory, SHA-256 manifests, refusal on mismatch, degraded fallback, no train-on-score; transformer marked experimental. |
| B5 | `c8f3055` | No dev auth bypass, RBAC, tenant scoping, no open registration, env-configured CORS, hardened Docker defaults. |
| B6 | `c677073` | Single orchestrator and threat store, no LLM monkeypatching, atomic locked writes, corrupt-store quarantine, synthetic seed labels, real feedback signatures. |
| B7 | `scripts/evaluate_pipeline.py`; `docs/EVALUATION.md` | Time-based split, PR-AUC, precision@k, bootstrap CIs, plain Isolation Forest and XGBoost baselines, corrected latency naming, auto-generated report. |

## 4. Withdrawn or corrected claims

These claims appeared in earlier README, docs, UI or mock data. They must not be reintroduced without new evidence.

| Withdrawn claim | Why | Replacement wording |
| :--- | :--- | :--- |
| "Z3 Theorem Prover" / "formal proofs" / "theorems proven" | Z3 appears nowhere in code or dependencies. The verification engine performs rule-based assertions. | "Rule-based evidence verification" |
| "Immutable database ledger" | The database is mutable SQLite; there is no append-only or cryptographic ledger. | "Ledger-grounded verification" |
| "100% anti-hallucination" / "zero ungrounded claims" | Verification is implemented and fails closed, but no anti-hallucination rate has been measured. | "Narrative verification with a fail-closed dossier gate; no rate claimed" |
| Auto `CONFIRMED_MULE` | A score alone cannot confirm a mule; confirmation requires an analyst decision. | `HIGH_RISK_CANDIDATE`; confirmation only after analyst action. |
| "GNN ensemble" | No graph neural network exists. Graph analysis is rule-based NetworkX topology. | "Isolation Forest + graph rules" |
| "PostgreSQL / Redis / Celery" as current infrastructure | The app still uses SQLite and in-process async jobs; those services are not wired in. | "SQLite; PostgreSQL/Redis/Celery planned" |
| "Production ready" / "enterprise-grade" | No independent validation, penetration test, compliance review or verified container deployment. | "Research and evaluation platform; not certified for production banking use." |
| "Sub-100ms" / "real-time" investigation | Not reproducible on this hardware. | Report mean/p50/p95/p99 only from a reproducible synthetic run; no real-time claim. |
| "Cryptographic / non-repudiable audit record" | No signing or hash chain is implemented. | "Audit record (not cryptographically signed)" |
| "Exported for regulatory submission (FIU / FinCEN)" | No regulator integration or filing workflow exists. | "Draft export for compliance review; not a filed submission" |
| "Calibrated Bayesian fusion" | Fusion is a fixed weighted sum; confidence is heuristic. | "Weighted evidence fusion with heuristic confidence" |
| "XGBoost + SHAP" | The deployed model is an Isolation Forest. XGBoost appears only as an evaluation baseline. | "Isolation Forest + SHAP TreeExplainer; XGBoost evaluation baseline" |
| "Confirmed fraud ring" in demo threat memory | Demo seeds are fabricated. | "SYNTHETIC_SEED" |

## 5. Remaining gaps that block a production claim

1. **Database wiring:** `apps/api/app/db/database.py` hardcodes local SQLite and ignores `DATABASE_URL`; the Docker PostgreSQL service is therefore unused. This must be fixed before any container deployment.
2. **Independent validation:** every metric comes from a detector-aligned synthetic cohort. No real or independently labelled bank dataset has been used; PR-AUC and recall figures are not evidence of production performance.
3. **Transformer:** no verified checkpoint exists, so the sequence model remains degraded and excluded from the fused score.
4. **Job durability:** investigation jobs live in process memory and are lost on restart. Redis/Celery are planned, not implemented.
5. **Threat-memory scale:** a single-node JSON file with an in-process lock does not support multiple API workers or horizontal scale.
6. **Audit integrity:** case and feedback history is not an immutable, signed chain.
7. **Container verification:** Docker Compose has not been built or run in this environment.
8. **Operational provisioning:** the local database had no users; create one with `python scripts/create_user.py ...` before using the API or UI.
9. **Security review:** RBAC and tenant filters are tested, but no independent penetration test or compliance review has been performed.

## 6. Review process

- Any new public claim must be added to this register with a status and evidence link in the same pull request.
- **Implemented** requires a test or a reproducible command. A screenshot or a mock fixture is not evidence.
- **Partial** must state the limitation in the public text, not only here.
- **Planned** may only be described as planned; it cannot appear in a feature comparison as delivered.
- Legal and regulatory wording requires review by a patent attorney and/or compliance officer. This register is not legal advice.
