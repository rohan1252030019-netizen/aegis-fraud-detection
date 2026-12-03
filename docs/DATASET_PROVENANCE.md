# AEGIS Dataset Provenance, Licensing & Split Policy

**Document Status:** Grounded directly in repository files (`data/README.md`, `ml/evaluation/generator_v3.py`, `ml/evaluation/generator_v3_1.py`, `ml/evaluation/provenance.py`, `scripts/evaluate_public.py`).

---

## 1. Local Public Fraud Datasets (External Placement Required)

AEGIS operates air-gapped with zero silent downloads or implicit license acceptance. As of this evaluation:

| Dataset | Expected Local Files (`aegis/data/`) | License Stated at Source | Local Status | Runtime Validation Status |
|---|---|---|---|---|
| IBM AML (`ibm_aml_hi_small`, etc.) | `HI-Small_Trans.csv` / `HI-Medium_Trans.csv` / `LI-Small_Trans.csv` / `LI-Medium_Trans.csv` | CDLA-Sharing-1.0 (**SA**) | **NOT PRESENT** | **BLOCKED / NOT RUN** |
| PaySim (`paysim`) | `PS_20174392719_1491204439457_log.csv` | CC BY-SA 4.0 (**SA**) | **NOT PRESENT** | **BLOCKED / NOT RUN** |
| Elliptic (`elliptic`) | `elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv` | CC BY-NC-ND 4.0 (**NC + ND**) | **NOT PRESENT** | **BLOCKED / NOT RUN** |
| IEEE-CIS Fraud (`ieee_cis`) | `train_transaction.csv` | IEEE-CIS Rules / Vesta Corp | **NOT PRESENT** | **BLOCKED / NOT RUN** |
| Credit Card Fraud (`creditcard_fraud`) | `creditcard.csv` | ODbL v1.0 | **NOT PRESENT** | **BLOCKED / NOT RUN** |

> [!IMPORTANT]
> No real bank transaction dataset or licensed external fraud corpus is present in this workspace.
> Therefore, zero real-world precision, recall, ROC-AUC, or PR-AUC numbers are claimed.
> Operators who obtain datasets externally must place them under `aegis/data/` and execute `python scripts/evaluate_public.py`, which computes local SHA-256 hashes and enforces legal license review cautions.

---

## 2. In-Repo Sample & Synthetic Generators

| Asset | Location | Purpose | Honest Limitations |
|---|---|---|---|
| Demo Sample CSV | `data/sample/transactions.csv` (`40,167` bytes) | Demo upload / UI onboarding smoke testing | Tiny synthetic sample; never valid for training or generalization metrics. |
| Synthetic Generator V3 | `ml/evaluation/generator_v3.py` | Reproducible synthetic cohorts (legitimate + mule typologies) | Contains generator tells (`MULE_*` patterns / overlapping windows discovered by `scripts/audit_leaks.py`). |
| Synthetic Generator V3.1 | `ml/evaluation/generator_v3_1.py` | Improved synthetic cohorts removing string ID tells, adding confounding legitimate hubs (`legit_merchant_hub`, `legit_payroll_hub`, `legit_bill_splitter`, `legit_gig_worker`, `legit_dormant_burst`, etc.) | Synthetic parametric simulation only; real banking behavior, noise, class imbalance (typically `<0.1%`–`1%`), and adversarial evasion differ materially. |

---

## 3. Anti-Leakage & Split Verification (`ml/evaluation/provenance.py`)

All training, calibration, and benchmark experiments in AEGIS enforce:

1. **Strict Chronological Windows:** Train, Validation, and Test cohorts are generated in disjoint time windows (`end_time` offsets) verified via `verify_temporal_entity_split(train_df, val_df, test_df)` (`max(train_ts) <= min(val_ts)` and `max(val_ts) <= min(test_ts)`).
2. **Disjoint Transaction & Account Namespaces:** Synthetic split windows use distinct seed namespaces (`train`, `validation`, `test`) preventing entity leakage across splits.
3. **Post-Transaction Column Stripping:** PaySim adapter explicitly drops `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest` (`data/README.md`, `scripts/evaluate_public.py`).
4. **Validation-Only Calibration & Threshold Selection:** All Platt/Isotonic probability calibrators and cost/FPR thresholds are fitted strictly on Validation outputs and frozen before single-pass Test scoring.
5. **Runtime Artifact Hashing:** Model artifacts require a matching `.json` SHA-256 manifest verified on load (`ml/model_store.py`).
