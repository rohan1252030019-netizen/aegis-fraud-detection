# AEGIS Claims Register

**Purpose.** This register maps every public product, documentation and patent-oriented claim to the code that supports it, the evidence that exercises it, and its current status. It is the source of truth for the claims freeze and the working draft of the patent claim-to-code map.

**Last updated:** 2026-11-05 (after the Phase 2.1 evaluation-hardening gate)  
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
| 5 | Isolation Forest behavioral profiling | **Implemented** | `ml/behavioral/detector.py`; `ml/models/isolation_forest.joblib`; `ml/models/isolation_forest_meta.json` | `tests/test_model_provenance_b4.py`; `tests/test_aegis_pipeline.py::test_behavioral_detector` | Artifact is SHA-256 verified against a committed manifest. Training is an explicit script (`scripts/train_models.py`), never a side effect of scoring. Retrained on `synthetic_seed_v1` (209 samples); not calibrated on real bank data. The deployed artifact scores AP 0.6124 on the Phase 2.1 test window (P 85.71%, 7 alerts); a strict train-window refit scores AP 0.7285. The deployed artifact's synthetic training window overlaps the test window in wall time, so only the refit is an out-of-time number. |
| 6 | Graph correlation (fan-in, fan-out, conduits, cycles, shared devices) | **Partial (experimental)** | `ml/graph/engine.py` | `tests/test_aegis_pipeline.py::test_graph_correlation_engine`; `tests/test_graph_batch_context.py`; `scripts/graph_diagnostics.py` | Operates on the supplied transaction frame; it is not a streaming graph database. **Experimental / unproven for performance claims.** No rule, threshold, weight or score was changed in Phase 2.1d/e; this status marks the graph engine as not performance-validated. On the Phase 2.1 V2 cohort the rule score was AP 0.4164 [0.3669, 0.4672]; that cohort had a device-attribution bug and a fan-out rule that fired on 89.73% of legitimate accounts. V3 fixes the generator (sender-owned devices, legitimate merchant/payroll/shared-device hubs, one unseen archetype held out) and is reported separately; no graph-performance claim may be made until V3/public-dataset evidence is reviewed. See `docs/research/10_GRAPH_ROOT_CAUSE.md`. |
| 7 | Weighted multi-layer evidence fusion | **Implemented** | `ml/fusion/engine.py` | `tests/test_aegis_pipeline.py::test_evidence_fusion_mathematics` | Weighted sum, not Bayesian calibration. Contextual weight is reserved and receives no score. Phase 2.1 test AP 0.9647 [0.9493, 0.9772] at the validation-selected 1% queue; this is synthetic, detector-aligned evidence, not production performance. |
| 8 | Heuristic confidence estimate | **Partial** | `ml/fusion/engine.py`; `ml/verification/gate.py` | Same test; `tests/test_verification_b1.py` | Not statistically calibrated. The verifier caps confidence at 49% and the risk label at `ELEVATED` when a narrative is ungrounded. |
| 9 | SHAP feature attribution | **Implemented** | `ml/explainability/engine.py` | `tests/test_aegis_pipeline.py::test_shap_explainability` | TreeExplainer over the Isolation Forest. Explanations describe the model, not causality. |
| 10 | Rule-based evidence verification against the ledger | **Implemented** | `ml/verification/engine.py` | `tests/test_verification_b1.py` (15 tests) | Verifies transaction existence, exact amount (0.01 tolerance), sender, receiver, timestamp, account existence and configurable `TX_`/`TXN` identifiers. Rejects prompt-injection text and fails closed. It is an assertion checker, not a theorem prover. |
| 11 | LLM narrative claim verification | **Implemented** | `ml/verification/engine.py::verify_llm_claims`; `apps/api/app/services/pipeline_orchestrator.py`; `ml/verification/gate.py` | `tests/test_verification_b1.py` | Narrative claims are verified before dossier release. Ungrounded narratives are withheld, confidence is capped and the risk label is capped. No anti-hallucination rate has been measured, so no percentage is claimed. |
| 12 | Local Ollama advisory narrative | **Partial** | `ml/llm/client.py` | `tests/test_aegis_pipeline.py::test_end_to_end_orchestrator` (fallback path) | Optional and on-premise. `LLM_PROVIDER=none` is the default and disables the client without monkeypatching. Generated text is advisory and only reaches a dossier after verification. |
| 13 | Threat-memory similarity search | **Implemented** | `ml/threat_memory/store.py` | `tests/test_threat_memory_b6.py` | JSON store with in-memory cosine search. Writes are atomic under a process-wide lock; corrupt stores are quarantined and reported degraded; seed records are labelled `SYNTHETIC_SEED`. Single-node only. |
| 14 | Analyst feedback updates the case/threat memory | **Implemented** | `apps/api/app/api/v1/cases.py` | `tests/test_threat_memory_b6.py` | Feedback resolves the case account inside the tenant, computes the real behavioural feature signature from that tenant's transactions, and refuses to store a fabricated signature. No immutable audit table yet. |
| 15 | Case investigation API and live stage progress | **Partial** | `apps/api/app/services/investigation_manager.py`; `apps/api/app/api/v1/cases.py` | `tests/test_stage_config.py`; `tests/test_security_b5.py` | Jobs are held in process memory and are lost on restart. Ingestion query is capped at 2,000 rows. Jobs are tenant-scoped and dossier reads require a dossier role. |
| 16 | Export a compliance dossier (PDF/HTML/MD/CSV/TXT/JSON) | **Partial** | `apps/web/src/app/(dashboard)/cases/page.tsx` | Manual UI build (`npx tsc --noEmit` passes) | Client-side templates. Exports are drafts for review, not filed SARs, and are not cryptographically signed. Exports are disabled in demo mode. |
| 17 | Twelve-stage progress and per-stage latency trace | **Implemented** | `config/pipeline_stages.json`; orchestrator trace | `tests/test_stage_config.py`; `tests/test_evaluation_stage_mapping.py` | Durations are monotonic measurements from the current process. The evaluation reports mean, p50, p95 and p99 per stage. Phase 2.1d/e 5-run benchmark on a shared 12-CPU dev machine (other processes running: yes): mean median 34.09 ms, p50 median 33.96 ms, p95 median 48.33 ms, p99 median 56.31 ms (`docs/evaluation/LATENCY_5RUN.md`, `latency_5run.json`). No sub-100 ms or real-time claim. |
| 18 | Synthetic benchmark: AEGIS fusion AP 0.8285 (95% CI 0.7885-0.8646), precision 100% (9 alerts, Wilson [70.1%, 100%]), recall 3.95% (Wilson [2.09%, 7.33%]) at a validation-selected 1% queue, FPR 0% | **Partial** | `scripts/evaluate_pipeline.py`; `ml/evaluation/`; `docs/EVALUATION.md`; `docs/evaluation/phase2_1_artifact.json` | Generated run, 2026-11-05; full suite `pytest`; `python scripts/evaluate_pipeline.py ...` | Three chronological windows with disjoint account namespaces (900 accounts / 228 mules; V3 generator). Baselines fit on train only, calibrators and the top-k operating point on validation only, test scored once. Data `d872ab7d…9946e`, seed `20260201`. HEADLINE is PR-AUC plus P@R50/P@R80 and R@P90/P@P95/P@P99 with alert counts and Wilson intervals, prevalence-matched budgets and PPV at 25/5/1%. The cohort is generated; the unseen `structuring_no_topology` archetype (38 test mules) recall is 0/38 on the frozen queue — a generalisation probe, not a production rate. Graph alone AP 0.4089 [0.3537, 0.4656] and is marked experimental. No production, regulatory or sub-100 ms claim; any real-world or legal use **needs compliance/legal review**. |
| 19 | Model artifact provenance and integrity | **Implemented** | `ml/model_store.py`; `ml/models/*.json` manifests | `tests/test_model_provenance_b4.py` (12 tests) | SHA-256 and metadata verify every artifact before use. Mismatches are refused and degrade the component. The transformer has no verified checkpoint, so it remains degraded and experimental. |
| 20 | Train-window refit registry (candidate, not promoted) | **Implemented** | `scripts/retrain_models.py`; `ml/models/candidates/v3_train_refit/` | `tests/test_retrain_models.py`; `docs/evaluation/RETRAIN_COMPARISON.md` | The retrain script fits the behavioural model on the train window only, writes a candidate artifact + `retrain_meta.json` (data hash, seed, params, validation metrics, git commit, SHA-256) and compares deployed vs refit on validation only (behavioural AP 0.5517 vs 0.4901; fusion AP 0.8852 vs 0.8816). No promotion happened; promotion is a separate operator command. |
| 21 | Public datasets (IBM AML, PaySim, Elliptic) | **Partial (not run)** | `scripts/evaluate_public.py`; `data/README.md`; `docs/evaluation/PUBLIC_DATASETS.md` | `tests/test_public_datasets.py`; `python scripts/evaluate_public.py` | Local-file-only loaders with exact filenames, source URLs and licences (CDLA-Sharing-1.0, CC BY-SA 4.0, CC BY-NC-ND 4.0). **All six datasets report `not run`:** no files are present in `data/`. No download, no substitution, no fabricated result. Each engine and the fusion would be evaluated alone; IBM AML would report graph alone. Any use **needs compliance/legal review**. |
| 22 | RBAC (Viewer/Analyst/Investigator/Admin/Super Admin) | **Implemented** | `apps/api/app/core/dependencies.py`; `apps/api/app/api/v1/*.py` | `tests/test_security_b5.py` (15 tests) | Explicit write, dossier and admin roles. No development bypass. `/register` is absent; accounts are provisioned with `scripts/create_user.py`. Every `/api/v1` route requires a bearer token except login and refresh; `/health` stays open. |
| 23 | Tenant / organisation isolation | **Implemented** | `apps/api/app/core/dependencies.py`; `apps/api/app/api/v1/*.py`; `apps/api/app/services/investigation_manager.py` | `tests/test_security_b5.py` | Every tenant-owned query is scoped by `org_id`. Tenant-less users receive 403. Cross-tenant case and job lookups return 404 to prevent enumeration. |
| 24 | Explicit demo mode with synthetic-data banner | **Implemented** | `apps/web/src/lib/api.ts`; `apps/web/src/components/layout/ApiModeBanner.tsx` | `tests/test_frontend_demo_mode.py` (4 tests); `npx tsc --noEmit` | Mocks and simulated ingestion require `NEXT_PUBLIC_DEMO_MODE=true`. Outside demo mode, API failures clear the view, show a real error and dispatch a banner event. Demo exports are disabled and demo data is labelled. |
| 25 | 250 MB upload limit | **Implemented** | `ml/preprocessing/pipeline.py`; `apps/api/app/api/v1/accounts_transactions.py` | `tests/test_data_ingestion.py::test_file_size_*` | Boundary tests cover 249 MB, exactly 250 MB, 251 MB and 470 MB. |
| 26 | Desktop (Electron) packaging | **Partial** | `apps/web/electron/` (untracked); `scripts/run_desktop.ps1` (untracked) | Manual build only | Not covered by the audit or CI; treat it as an experimental shell. The user's uncommitted desktop changes were not modified. |
| 27 | Docker Compose deployment | **Partial** | `docker-compose.yml`; `docker/api/Dockerfile`; `docker/web/Dockerfile` | Not built or run in this environment | Defaults to `ENVIRONMENT=production`, requires `SECRET_KEY` and `DB_PASSWORD`, includes missing ML runtime dependencies, creates the web `public` directory and runs as a non-root user. Still unverified end-to-end. |

## 2. Patent-oriented claim map (draft)

This table is an engineering aid only. **Every row marked "legal review" needs patent attorney review before it is used in a filing, claim chart or investor document.** It does not assert novelty, inventorship or infringement.

| Patent / spec reference | Claim theme | Code | Status | Legal review |
| :--- | :--- | :--- | :--- | :--- |
| Patent Cl. 1 / VIT FF180 §2.2 | Temporal anomaly detection | `ml/temporal/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 1 / VIT FF180 §2.2 | Neural sequence transformer | `ml/temporal/transformer.py` | Partial (experimental, no verified checkpoint) | **Needs patent attorney review** |
| Patent Cl. 2 / VIT FF180 §2.1 | Behavioral anomaly detection | `ml/behavioral/detector.py` | Implemented (verified artifact) | **Needs patent attorney review** |
| Patent Cl. 3 / VIT FF180 §2.3 | Graph correlation and ring topology | `ml/graph/engine.py` | **Partial (experimental / unproven for performance claims)** — rules unchanged in Phase 2.1d/e; wording-only decision | **Needs patent attorney review** and compliance/legal review. Any change to graph rules needs user approval and a new benchmark. |
| Patent Cl. 4 / VIT FF180 §2.4 | Multi-layer evidence fusion | `ml/fusion/engine.py` | Implemented (weighted sum; Phase 2.1 synthetic AP 0.9647, no production claim) | **Needs patent attorney review** |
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
| B7 | `59329c9` | Time-based split, PR-AUC, precision@k, bootstrap CIs, plain Isolation Forest and XGBoost baselines, corrected latency naming, auto-generated report. |
| Phase 2.1 | `fb266af`, `0c7a5b2`, `d126f86` | Three-way chronological split with disjoint namespaces, train-only baselines, validation-only calibration and top-k operating point, prevalence-adjusted PPV/AP, paired bootstrap and McNemar, graph root-cause note, Wilson intervals for the 9-alert queue, batch graph/verification context, reproducible `seed` + `end_time` and data SHA-256. |
| Phase 2.1d/e | *(this phase; see gate report)* | V3 behaviour-based generator (sender-owned devices, legit merchant/payroll/shared-device hubs, velocity + structuring no-topology archetypes, one unseen archetype held out of train/validation); PR-AUC headline with P@R50/P@R80, R@P90/P@P95/P@P99, prevalence-matched budgets, PPV at 25/5/1%, held-out-typology breakdown; graph marked experimental (wording only, rules unchanged); local public-dataset loaders (all `not run`); train-window refit registry (candidate, not promoted); 5-run latency benchmark (median/range, machine + process context); root-cause update with C-option proposals. All legal/regulatory wording: needs compliance/legal review. |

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
| "Synthetic benchmark: precision 100%, recall 64%, F1 0.7805, PR-AUC 0.9804, FPR 0%" | The 2026-11-04 split trained and tested on overlapping generator settings, mixed a raw threshold with a calibrated one, and reported a single point estimate from a small sample. | "Phase 2.1: AP 0.9647 [0.9493, 0.9772], precision 100% (Wilson [70.1%, 100%]), recall 3.95% (Wilson [2.09%, 7.33%]) at a validation-selected 1% queue of 9 alerts; synthetic and circular." |

## 5. Remaining gaps that block a production claim

1. **Database wiring:** `apps/api/app/db/database.py` hardcodes local SQLite and ignores `DATABASE_URL`; the Docker PostgreSQL service is therefore unused. This must be fixed before any container deployment.
2. **Independent validation:** every metric comes from a detector-aligned synthetic cohort. No real or independently labelled bank dataset has been used; AP and recall figures are not evidence of production performance. The Phase 2.1 split fixes measurement leakage, not circularity.
3. **Graph contribution (experimental / unproven for performance claims):** the graph engine is now marked experimental in the register, UI and docs. No rule, threshold, weight or score was changed in Phase 2.1d/e. On the Phase 2.1 V2 cohort it was harmful (AP 0.4164), but that cohort carried a generator device-attribution bug; V3 (sender-owned devices, legitimate merchant/payroll/shared-device hubs, one unseen archetype held out of train/validation) is the evidence base for any future graph decision, which may only use train/validation on V3 and public datasets — never the test-window "fusion minus graph" diagnostic. Rule changes need patent attorney review and user approval; see `docs/research/10_GRAPH_ROOT_CAUSE.md`. Any external graph-performance claim **needs compliance/legal review**.
4. **Latency reproducibility:** V2 mean varied 50.2-99.9 ms and V3 evaluation mean was ~19.8 ms on this shared dev machine; the 5-run benchmark median is mean 34.09 ms, p95 48.33 ms, p99 56.31 ms with other processes running. Only median/range across five runs are reported; no real-time claim.
5. **Transformer:** no verified checkpoint exists, so the sequence model remains degraded and excluded from the fused score.
6. **Job durability:** investigation jobs live in process memory and are lost on restart. Redis/Celery are planned, not implemented.
7. **Threat-memory scale:** a single-node JSON file with an in-process lock does not support multiple API workers or horizontal scale.
8. **Audit integrity:** case and feedback history is not an immutable, signed chain.
9. **Container verification:** Docker Compose has not been built or run in this environment.
10. **Operational provisioning:** the local database had no users; create one with `python scripts/create_user.py ...` before using the API or UI.
11. **Security review:** RBAC and tenant filters are tested, but no independent penetration test or compliance review has been performed.

## 6. Review process

- Any new public claim must be added to this register with a status and evidence link in the same pull request.
- **Implemented** requires a test or a reproducible command. A screenshot or a mock fixture is not evidence.
- **Partial** must state the limitation in the public text, not only here.
- **Planned** may only be described as planned; it cannot appear in a feature comparison as delivered.
- Legal and regulatory wording requires review by a patent attorney and/or compliance officer. This register is not legal advice.
