# AEGIS Claims Register

**Purpose.** This register maps every public product, documentation and patent-oriented claim to the code that supports it, the evidence that exercises it, and its current status. It is the source of truth for the claims freeze and the working draft of the patent claim-to-code map.

**Last updated:** 2026-11-05  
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
| 1 | AEGIS runs a 12-stage investigation pipeline | **Implemented** | `config/pipeline_stages.json`; `apps/api/app/services/investigation_manager.py`; `apps/api/app/services/pipeline_orchestrator.py`; `apps/web/src/lib/pipelineStages.ts` | `tests/test_stage_config.py` (6 tests); `python scripts/generate_stage_config.py --check` | README, API trace and UI read the same config. |
| 2 | Data ingestion validates schema, size and malformed rows | **Implemented** | `ml/preprocessing/pipeline.py`; `apps/api/app/api/v1/upload.py`; `ml/preprocessing/schema_adapter.py` | `tests/test_data_ingestion.py` (15 tests) | 250 MB limit and canonical-column checks are tested. |
| 3 | Temporal velocity, pass-through and structuring rules | **Implemented** | `ml/temporal/engine.py` | `tests/test_aegis_pipeline.py::test_temporal_and_transformer_engine` | Rules are deterministic. Thresholds are not independently calibrated. |
| 4 | PyTorch Transformer sequence model | **Partial** | `ml/temporal/transformer.py` | Same pipeline test | Checkpoint has no provenance metadata; output is not used in the fused score; fallback can silently use random weights. Public text now calls it experimental. |
| 5 | Isolation Forest behavioral profiling | **Implemented** | `ml/behavioral/detector.py` | `tests/test_aegis_pipeline.py::test_behavioral_detector` | Model artifact provenance and train-on-request leakage are open (B4). |
| 6 | Graph correlation (fan-in, fan-out, conduits, cycles, shared devices) | **Implemented** | `ml/graph/engine.py` | `tests/test_aegis_pipeline.py::test_graph_correlation_engine` | Operates on the supplied transaction frame; it is not a streaming graph database. |
| 7 | Weighted multi-layer evidence fusion | **Implemented** | `ml/fusion/engine.py` | `tests/test_aegis_pipeline.py::test_evidence_fusion_mathematics` | Weighted sum, not Bayesian calibration. Contextual weight is reserved and receives no score. |
| 8 | Heuristic confidence estimate | **Partial** | `ml/fusion/engine.py` | Same test | Not statistically calibrated; the current `0.50` floor is a known defect and is scheduled for removal with the missing-signal renormalisation test. |
| 9 | SHAP feature attribution | **Implemented** | `ml/explainability/engine.py` | `tests/test_aegis_pipeline.py::test_shap_explainability` | TreeExplainer over the Isolation Forest. Explanations describe the model, not causality. |
| 10 | Rule-based evidence verification against the ledger | **Partial** | `ml/verification/engine.py` | `tests/test_aegis_pipeline.py::test_formal_verification_and_hallucination_detection` | Checks entity existence, explicit `TX_` citations, participant match and non-null payloads. Does **not** yet verify amounts, timestamps or `TXN...` IDs; LLM narrative verification is not wired in. |
| 11 | LLM narrative claim verification | **Planned** | `ml/verification/engine.py::verify_llm_claims` exists but is not called | No test yet (B1) | `ml/llm/client.py` currently hardcodes `is_grounded: True`. |
| 12 | Local Ollama advisory narrative | **Partial** | `ml/llm/client.py` | `tests/test_aegis_pipeline.py::test_end_to_end_orchestrator` (fallback path) | Optional, on-premise, deterministic fallback. Generated text is advisory and unverified before display. |
| 13 | Threat-memory similarity search | **Partial** | `ml/threat_memory/store.py` | `tests/test_aegis_pipeline.py::test_threat_memory_vector_store` | JSON store, in-memory cosine. Writes are not atomic; corrupt files are wiped; seed records are synthetic. |
| 14 | Analyst feedback updates the case/threat memory | **Partial** | `apps/api/app/api/v1/cases.py` | No dedicated test yet (B6) | Feedback path exists; stored feature signature and audit semantics need the B6 fix. |
| 15 | Case investigation API and live stage progress | **Partial** | `apps/api/app/services/investigation_manager.py`; `apps/api/app/api/v1/cases.py` | `tests/test_stage_config.py` | Jobs are held in process memory and are lost on restart. Ingestion query is capped at 2,000 rows. |
| 16 | Export a compliance dossier (PDF/HTML/MD/CSV/TXT/JSON) | **Partial** | `apps/web/src/app/(dashboard)/cases/page.tsx` | Manual UI build (`npx tsc --noEmit` passes) | Client-side templates. Exports are drafts for review, not filed SARs, and are not cryptographically signed. |
| 17 | Twelve-stage progress and per-stage latency trace | **Implemented** | `config/pipeline_stages.json`; orchestrator trace | `tests/test_stage_config.py`; `tests/test_aegis_pipeline.py::test_end_to_end_orchestrator` | Durations are monotonic measurements from the current process. |
| 18 | Synthetic benchmark: recall 76.00%, precision 24.05%, FPR 75.00% | **Partial** | `scripts/evaluate_pipeline.py` | Latest local run, 2026-11-05 | Cohort is generated in-script and detector-aligned; comparison is circular. Latency percentiles are currently broken. |
| 19 | Model artifact provenance and integrity | **Planned** | None | No test yet (B4) | Duplicate model directories exist; no metadata or SHA-256 verification. |
| 20 | RBAC (Viewer/Analyst/Supervisor/Admin) | **Planned** | No role enforcement in `apps/api/app/core/dependencies.py` | No test yet (B5) | Development auth bypass currently resolves to ADMIN. |
| 21 | Tenant / organisation isolation | **Planned** | No org filter in case/transaction queries | No test yet (B5) | Single-tenant assumption is implicit. |
| 22 | Explicit demo mode with synthetic-data banner | **Planned** | `apps/web/src/lib/api.ts` silently falls back to mocks | No test yet (B3) | Today a network error can render mock data as if it were live. |
| 23 | 250 MB upload limit | **Implemented** | `apps/api/app/api/v1/upload.py`; `ml/preprocessing/pipeline.py` | `tests/test_data_ingestion.py::test_file_size_*` | Boundary tests cover 249 MB, exactly 250 MB, 251 MB and 470 MB. |
| 24 | Desktop (Electron) packaging | **Partial** | `apps/web/electron/` (untracked); `scripts/run_desktop.ps1` (untracked) | Manual build only | Not covered by the audit or CI; treat as an experimental shell. |
| 25 | Docker Compose deployment | **Partial** | `docker-compose.yml`; `docker/api/Dockerfile`; `docker/web/Dockerfile` | Not run in this audit | API image omits ML dependencies and the web image references a missing `public` directory. Do not claim a working container deployment yet. |

## 2. Patent-oriented claim map (draft)

This table is an engineering aid only. **Every row marked "legal review" needs patent attorney review before it is used in a filing, claim chart or investor document.** It does not assert novelty, inventorship or infringement.

| Patent / spec reference | Claim theme | Code | Status | Legal review |
| :--- | :--- | :--- | :--- | :--- |
| Patent Cl. 1 / VIT FF180 §2.2 | Temporal anomaly detection | `ml/temporal/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 1 / VIT FF180 §2.2 | Neural sequence transformer | `ml/temporal/transformer.py` | Partial (experimental, unprovenanced) | **Needs patent attorney review** |
| Patent Cl. 2 / VIT FF180 §2.1 | Behavioral anomaly detection | `ml/behavioral/detector.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 3 / VIT FF180 §2.3 | Graph correlation and ring topology | `ml/graph/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 4 / VIT FF180 §2.4 | Multi-layer evidence fusion | `ml/fusion/engine.py` | Implemented (weighted sum) | **Needs patent attorney review** |
| Patent Cl. 5 / VIT FF180 §2.4 | SHAP explainability | `ml/explainability/engine.py` | Implemented | **Needs patent attorney review** |
| Patent Cl. 6 / VIT FF180 §2.3 | Evidence verification / hallucination guardrail | `ml/verification/engine.py` | Partial | **Needs patent attorney review** |
| Patent Cl. 7 / VIT FF180 §2.5 | Threat memory retrieval | `ml/threat_memory/store.py` | Partial | **Needs patent attorney review** |
| Patent Cl. 7 / VIT FF180 §2.5 | Locally hosted investigation intelligence | `ml/llm/client.py` | Partial | **Needs patent attorney review** |
| Patent Cl. 8 | What-if evidence ablation | `apps/api/app/api/v1/cases.py` | Implemented | **Needs patent attorney review** |
| VIT FF180 §4 | Auditable case workflow and feedback | `apps/api/app/api/v1/cases.py` | Partial | **Needs patent attorney review** + compliance review |

## 3. Withdrawn or corrected claims

These claims appeared in earlier README, docs, UI or mock data. They must not be reintroduced without new evidence.

| Withdrawn claim | Why | Replacement wording |
| :--- | :--- | :--- |
| "Z3 Theorem Prover" / "formal proofs" / "theorems proven" | Z3 appears nowhere in code or dependencies. The verification engine performs rule-based assertions. | "Rule-based evidence verification" |
| "Immutable database ledger" | The database is mutable SQLite; there is no append-only or cryptographic ledger. | "Ledger-grounded verification" |
| "100% anti-hallucination" / "zero ungrounded claims" | Narrative verification is not wired in and no rate has been measured. | Report a measured number only after B1; until then, "narrative verification planned". |
| Auto `CONFIRMED_MULE` | A score alone cannot confirm a mule; confirmation requires an analyst decision. | `HIGH_RISK_CANDIDATE`; confirmation only after analyst action. |
| "GNN ensemble" | No graph neural network exists. Graph analysis is rule-based NetworkX topology. | "Isolation Forest + graph rules" |
| "PostgreSQL / Redis / Celery" as current infrastructure | The app uses SQLite and in-process async jobs; those services are not wired in. | "SQLite; PostgreSQL/Redis/Celery planned" |
| "Production ready" / "enterprise-grade" | No independent validation, security review, RBAC or tenant isolation. | "Research and evaluation platform; not certified for production banking use." |
| "Sub-100ms" / "real-time" investigation | The legacy latency table was not reproducible; the current harness crashes while computing percentiles. | Report p50/p95/p99 only from a reproducible run (B7). |
| "Cryptographic / non-repudiable audit record" | No signing or hash chain is implemented. | "Audit record (not cryptographically signed)" |
| "Exported for regulatory submission (FIU / FinCEN)" | No regulator integration or filing workflow exists. | "Draft export for compliance review; not a filed submission" |
| "Calibrated Bayesian fusion" | Fusion is a fixed weighted sum; confidence is heuristic. | "Weighted evidence fusion with heuristic confidence" |
| "XGBoost + SHAP" | The model is an Isolation Forest. | "Isolation Forest + SHAP TreeExplainer" |
| "Confirmed fraud ring" in demo threat memory | Demo seeds are fabricated. | "SYNTHETIC_SEED" |

## 4. Known gaps that block a production claim

1. **Verification (B1):** no amount/timestamp checks, no `TXN...` support, LLM claims unverified, no fail-closed dossier gate.
2. **Model provenance (B4):** duplicate artifacts, no hashes/metadata, silent random-weight transformer fallback, train-on-request leakage.
3. **Security (B5):** dev auth bypass, no RBAC, no tenant filter, open registration, permissive CORS.
4. **State and storage (B6):** duplicate singleton modules, non-atomic threat-memory writes, wipe-on-corrupt, in-memory jobs.
5. **Evaluation (B7):** detector-aligned synthetic data, broken latency stage names, no confidence intervals, no stronger baseline.
6. **Frontend truthfulness (B3):** implicit mock fallback outside an explicit demo mode.

## 5. Review process

- Any new public claim must be added to this register with a status and evidence link in the same pull request.
- **Implemented** requires a test or a reproducible command. A screenshot or a mock fixture is not evidence.
- **Partial** must state the limitation in the public text, not only here.
- **Planned** may only be described as planned; it cannot appear in a feature comparison as delivered.
- Legal and regulatory wording requires review by a patent attorney and/or compliance officer. This register is not legal advice.
