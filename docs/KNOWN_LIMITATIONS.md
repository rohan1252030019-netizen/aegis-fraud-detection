# AEGIS Known Limitations & Scientific Boundaries (`v2.0.0-rc.1`)

**Last Updated:** December 3, 2026

---

## 1. Closed Stabilization Items in `v2.0.0-rc.1`
- **Host / Container Dependency & Artifact Alignment (`PASS`):** Upgraded `docker/api/Dockerfile` from `python:3.11-slim` (`sklearn 1.7.2`) to `python:3.13-slim` matching exact host versions (`scikit-learn==1.9.0`, `numpy==2.5.1`, `xgboost==3.4.1`, `shap==0.52.0`, `torch==2.11.0+cpu`), stamped `"dependencies"` in `ml/model_store.py`, enforced `INCOMPATIBLE_RUNTIME` rejection on version mismatches, and verified `0.0` prediction diff and zero `InconsistentVersionWarning` between host and container.
- **Docker Compose Healthchecks & Copy-Up Race (`PASS`):** Added `.dockerignore`, cleaned baked runtime directories in Dockerfile, and added service-specific healthchecks across `migrate` (`disabled`), `api`, `worker` (`celery inspect ping`), `beat` (`/proc` Beat cmdline + Redis ping), and `web` (`fetch http://127.0.0.1:3000/login`). Verified live `SIGKILL` worker crash recovery, Redis broker restart outbox recovery, and graceful restart persistence across all 7 containers.
- **Python Security Scan & Bandit Remediation (`PASS` / `PARTIAL`):** Resolved 33 pre-alignment CVEs across 5 Python packages (`python-multipart`, `starlette`, `cryptography`, `pydantic-settings`, `python-dotenv`) and resolved both Bandit `B310` (`urlopen`) findings in `ml/llm/client.py` via scheme validation + `httpx.Client` (`0 High / 0 Medium` remaining across `18,273 LOC`).

---

## 2. Open Blockers & Permanent / Release-Scope Limitations

1. **No Licensed Real-World Money-Mule Corpora Present (`BLOCKED`):**
   - `IBM AML`, `PaySim`, `Elliptic Bitcoin`, and `IEEE-CIS` remain absent (`not run` in `docs/evaluation/public_datasets.json`) because Kaggle authentication / license clicks are required (`docs/OWNER_ACTIONS.md`).
   - All account-level & graph-level mule detection benchmarks come strictly from synthetic generators (`V3.1`, `V4`). **Synthetic metrics must never be quoted as production banking accuracy.**
2. **ULB Credit Card Dataset Scope Boundary:**
   - Evaluated `data/creditcard.csv` (`284,807` genuine rows, `0.1317%` test fraud prevalence, **majority-class baseline accuracy `99.8683%`**). This validates **single-transaction tabular scoring** (`xgboost_reg ROC=0.9788, PR=0.7699, FP/1k=10.97`) and missing-modality graceful fallback — it **does NOT test multi-transaction account aggregation, graph transfer topology, or sequence models**, and `EvidenceFusionV2` does not outperform single XGBoost on ULB (`PR=0.7698` vs `0.7699`).
3. **Cross-Generator Generalization Gap (`V4 -> V3.1` Negative Transfer):**
   - Models trained on wide-margin `V4` degrade substantially when evaluated on harder `V3.1` (`sup_xgboost_reg ROC=0.5693`, `sup_random_forest_d12 ROC=0.6785`, `PR=0.3259`), whereas `V3.1 -> V4` transfers well (`RF d8 ROC=0.9325`, `GAT ROC=0.9720`). Domain shift sensitivity remains significant; institution-specific recalibration is mandatory.
4. **Raw GNN Probabilities Remain Uncalibrated (`ECE = 0.23–0.25`):**
   - On `V4`, `gnn_gat` reaches `ROC=0.9978` but has `ECE=0.2349` (`gnn_graphsage ECE=0.2450`, `gnn_gcn ECE=0.2383`). Raw GNN outputs must never be presented as calibrated probabilities without validation post-hoc scaling.
5. **Temporal Transformer V1 Remains `NOT_PROMOTED`:**
   - `ml/models/temporal_transformer.pt` scores `test ROC=0.7131, PR=0.4295` on grounded V3.1 (`< 0.50` PR gate) and remains excluded from live scoring (`used_in_fused_score: false`, `AEGIS_ENABLE_TRANSFORMER_FUSION=false`).
6. **Contradictory Evidence Fusion Degradation:**
   - Under `6_contradictory_evidence` on `V4` (`cross_generator_and_fusion_report.json`), `EvidenceFusionV2` drops `-0.1090` `ROC-AUC` (`0.8722 -> 0.7632`) relative to Primary Champion Alone, while remaining dramatically safer than Legacy Static V1 (`ROC=0.0296`).
7. **Audit Anchoring Uses Writable Local Filesystem (`object_lock_s3` `BLOCKED`):**
   - `LocalFileAnchorBackend` (`local_file`) reliably catches database/manifest tail truncation (`test_audit_anchoring_hardening.py`), **but relies on mutable filesystem storage (`audit_anchors`) rather than immutable hardware S3 Object Lock WORM storage**, which requires AWS infrastructure provisioning (`docs/OWNER_ACTIONS.md`).
8. **Upstream Unpatched & Breaking-Major Dependencies (`PARTIAL`):**
   - Python: `python-jose==3.5.0` (`CVE-2026-85394`, mitigated via explicit `HS256` algorithm restriction) and transitive `ecdsa==0.19.2` (`CVE-2024-23342`, unused in HS256 JWT / Ed25519 audit signing) have no upstream fixed version.
   - Web JS: `npm audit --omit=dev` retains `3` advisories (`next@14.2.35`, `postcss`, `zod@3.25.76`) pending Next 16 / Zod v4 breaking upgrades (`images: { unoptimized: true }` active).
   - Host CLI Scanners: `trivy`, `gitleaks`, and `semgrep` are absent on this host workstation (`BLOCKED`).
9. **Leakage Audit Scope Boundary:**
   - Verified `0.0` future-cutoff difference, label permutation collapse (`ROC=0.4755` V4 / `0.5856` V3.1), zero cross-split entity overlap across `FeatureExtractorV2`, and chronological adapters in `evaluate_public.py`. Does not certify external custom ETL pipelines authored downstream.
10. **Live Hybrid GNN Serving Scope (`ENABLE_LIVE_GNN`, Default OFF — `UNVALIDATED` on Real Traffic):**
    - Shipped `ml/models/gnn_sage_gat.pt` (`SAGEConv -> GATConv -> SAGEConv`) is trained and calibrated solely on `synthetic_v4_chronological` (`test ROC=0.9997, PR=0.9989, ECE=0.0138`). It is explicitly marked **`UNVALIDATED`** for production bank, UPI, or XRPL traffic until retrained and calibrated on real licensed cohorts.
    - When `ENABLE_LIVE_GNN=true`, timeout overruns (`> GNN_TIMEOUT_MS`, default `300 ms`), tampered SHA-256 hashes, or missing manifests fail closed (`status="gnn_unavailable"`, `gnn_score=None`) and increase `EvidenceFusionV2` uncertainty rather than returning silent defaults.
11. **JA3 TLS Fingerprint Signal Boundaries (`ENABLE_JA3_SIGNAL`, Default OFF — Weak-to-Moderate Signal Only):**
    - FastAPI/ASGI cannot extract raw TLS ClientHello JA3 bytes directly; JA3 **requires** upstream TLS termination (Nginx/Envoy/HAProxy) configured per [docs/NGINX_JA3_SETUP.md](docs/NGINX_JA3_SETUP.md). Untrusted client headers are ignored by `extract_trusted_ja3_hash()`.
    - Identical JA3 digests routinely occur across legitimate users sharing popular browsers (Chrome, Safari, Firefox), OS HTTP libraries, corporate proxies, or mobile SDKs; conversely, TLS 1.3 client hints/GREASE/ECH variations can inflate distinct JA3 counts. Therefore JA3 contributions are capped at `<= 25` rule points, exclude `popular_browser_allowlist`, and **never authorize hard blocks or standalone high-confidence fraud flags** without corroborating Temporal, Graph, or ML evidence.
12. **Public IBM AML Retraining Pipeline (`NOT_RUN_MISSING_LOCAL_DATASET`):**
    - [ml/training/train_champion_ibm_aml.py](ml/training/train_champion_ibm_aml.py) verifies strict chronological + entity-disjoint splits, 3-seed baselines, cross-dataset evaluation (`IBM AML <-> Synthetic V4`), and rollback mechanics against test fixtures, while [ml/models/ibm_aml_benchmark_report.json](ml/models/ibm_aml_benchmark_report.json) stays explicitly `NOT_RUN_MISSING_LOCAL_DATASET` until an operator places `HI-Small_Trans.csv` or `HI-Medium_Trans.csv` into `data/`. No real-world IBM AML metrics are fabricated or inferred.

## 3. Web Console Limitations (`apps/web`)

These describe what the UI cannot do, so an analyst is never led to infer more certainty or coverage than the API provides.

1. **Session gating is cosmetic (`Partial`):** `apps/web/src/proxy.ts` only checks a non-HttpOnly `aegis_session` marker cookie to avoid a blank-client flash. The real credential is the JWT in `localStorage`, which the proxy cannot read or validate. Every API call is still authorised by FastAPI; the proxy is not a security boundary. Moving the access token to an HttpOnly, SameSite cookie and verifying it in the proxy is a **backend follow-up**, deliberately not faked here.
2. **Alert filtering is window-scoped (`Partial`):** `/alerts` accepts only `page` and `page_size`. Severity and free-text filters apply to the fetched window and say so in the UI. Totals come from the backend; a filtered count is never presented as an organisation-wide count.
3. **Graph view is a bounded one-hop subgraph:** the console requests up to 150 related accounts (the endpoint caps at 500) and renders `truncated`/`warning` when reported. Absent edges are not evidence of a clean account.
4. **Missing detection layers are not invented:** the backend pipeline does not emit GNN or JA3 fields. The console renders those layers as "Signal missing" and links to a ticket; it never substitutes a neutral or zero score.
5. **Composite scores are not calibrated probabilities:** the persistent `UNVALIDATED_RISK_INDEX` chip and the `score_type`/`calibration_status` fields are always shown. `ABSTAIN_HUMAN_REVIEW` is displayed instead of a number when the fusion layer declines to decide.
6. **Dossier exports are client-side drafts:** generated in the browser (`apps/web/src/lib/dossierExports.ts`), not cryptographically signed, not filed with any regulator, and disabled entirely in demo mode.
7. **Demo fixtures are synthetic:** served only when `NEXT_PUBLIC_DEMO_MODE=true` and the API is unreachable. They exist to keep routes renderable in a demo and are labelled as synthetic everywhere they appear.
8. **No heavy UI-framework migration:** the console evolves the existing primitives (hand-built accessible `Dialog`, `DataTable`, token-driven badges) rather than adopting a component library. Design consistency depends on the shared `src/lib/risk.ts` and `src/lib/status.ts` vocabulary.
9. **`strict` TypeScript is progressive:** `noImplicitAny` is enabled; `strictNullChecks` is not yet global, so some backend payloads remain `any` at the fetch boundary and are narrowed at the component boundary.

