# AEGIS (`v2.0.0`) — Known Limitations & Scope Boundaries

To uphold strict scientific and security transparency for INCURSION 2027 evaluation, the following boundaries are explicitly preserved and documented:

---

## 1. Data & Machine Learning Boundaries

1. **No Licensed Bank Money-Mule Training Cohort Locally Present (`BLOCKED`):**
   - Multi-account AML/fraud datasets (`IBM AML`, `PaySim`, `Elliptic Bitcoin`, `IEEE-CIS`) require Kaggle credential authentication and competition license clicks and are **not** included in this repository (`docs/OWNER_ACTIONS.md`).
   - All multi-account pipeline metrics (`V3.1`, `V4`) derive from controlled synthetic transaction-ring generators (`ml/evaluation/`), NOT observed production banking transfers.
2. **Real-World ULB Benchmark Unit Mismatch:**
   - The legally acquired real-world benchmark (`creditcard.csv`, OpenML `1597`, `284,807` card transactions, `0.1317%` test prevalence) evaluates **single anonymized PCA card transactions** (`xgboost_reg` `ROC-AUC=0.9788`, `PR-AUC=0.7699`). Graph GNN and multi-step sequence layers are structurally inapplicable to ULB (`evidence_fusion_v2_no_graph` equals single XGBoost).
3. **Runtime Unvalidated Risk Index vs Institutional Calibration:**
   - Without institution-specific production fraud prevalence calibration, runtime fusion outputs explicitly declare `score_type="UNVALIDATED_RISK_INDEX"` or `SUPERVISED_V2_INDEX` rather than claiming real bank fraud probabilities (`pipeline_orchestrator.py`).
4. **`temporal_transformer.pt` Held Out as `NOT_PROMOTED`:**
   - The persisted Transformer checkpoint (`pr_auc=0.429508 < 0.50`) intentionally fails its promotion gate and is excluded from fused decision scoring (`excluded_layers`) until trained on authentic large sequential banking telemetry.
5. **Cross-Generator Feature Shift Sensitivity (`V4 -> V3.1`):**
   - Full `52`-feature models absorb `14` scale/amount-magnitude features across generators (`mean ROC=0.8003`); isolating `38` scale-invariant features raises `V4 -> V3.1` `ROC-AUC` to `0.8537`, while `ChampionDetector` + `EvidenceFusionV2` escalate shifted inputs (`ood_detected=True`, `24.80%` cross-domain OOD rate) to `ABSTAIN_HUMAN_REVIEW`.

---

## 2. Security, Infrastructure & Operational Boundaries

1. **Local File Anchoring vs Hardware WORM (`object_lock_s3`):**
   - Local development and Compose use `AUDIT_ANCHOR_BACKEND=local_file`, which detects DB/manifest tampering against an external directory but does not prevent compromise by an attacker holding host root access. Regulated production requires `object_lock_s3` (AWS S3 Object Lock `COMPLIANCE` mode + KMS/Vault keys).
2. **Host-Local DAST Scope:**
   - Live API security testing executed targeted HTTP security checks (`run_dast_baseline.py` `7/7` PASS) covering headers, CSP, CORS, JWT `alg=none`, SQLi/traversal, malformed JSON, and oversized `413` responses; full automated OWASP ZAP crawling against a deployed staging cluster remains an external release step.
3. **Dev-Only Desktop Advisories (`apps/web/package.json`):**
   - `npm audit` reports `9` dev-only advisories (`6 moderate, 3 high`, `0 critical`) strictly inside `electron` / `electron-builder` / `tar` desktop packaging dependencies (`devDependencies`). Production frontend builds (`npm audit --omit=dev`) and hardened runtime containers exclude them (`0` prod JS advisories).
4. **Local LLM Narrative Advisory Boundary:**
   - When Ollama is unconfigured or offline, narrative generation safely returns a deterministic `UNVERIFIED` fallback rather than blocking investigation or fabricating LLM confidence.
5. **UI Time-Series Chart Outside Demo Mode:**
   - On `/dashboard`, the Transaction Velocity trend chart intentionally renders an explicit empty notice outside `NEXT_PUBLIC_DEMO_MODE=true` because no dedicated historical time-bucket endpoint is wired, avoiding fabricated telemetry curves.
