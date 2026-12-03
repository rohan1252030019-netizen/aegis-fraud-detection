# AEGIS External Public & Real-World Dataset Evaluation Report

---

## 1. Dataset Acquisition & Access Audit Matrix

| Dataset ID | Source & License | Classification | Prediction Unit | Local File Status (`aegis/data/`) | Acquisition / Evaluation Status |
|---|---|---|---|---|---|
| `creditcard_fraud` | **OpenML `data_id=1597`** (`https://www.openml.org/d/1597`, ULB Machine Learning Group, `DbCL v1.0` Public; Kaggle mirror ODbL v1.0) | **GENUINE_TRANSACTIONS** (Observed 2013 European cardholder tx, `284,807` rows, `492` frauds, `0.172%`) | `transaction` | `data/creditcard.csv` (`143.3 MB`, **SHA-256:** `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a`, source ARFF MD5 verified `178bcf9bb1f31a3dfe12d0e577884add`) | **PASS (Downloaded & Evaluated)** |
| `ibm_aml_hi_small` / `medium`, `li_small` / `medium` | IBM AML (`CDLA-Sharing-1.0` — SA; Kaggle gated download; GitHub `IBM/AML-Data` hosts generator docs/LICENSE only) | **SIMULATED_FINANCIAL** | `account` | Missing (`HI-Small_Trans.csv`, etc.) | **BLOCKED** (Requires Kaggle auth + license review) |
| `paysim` | Kaggle `ealaxi/paysim1` (`CC BY-SA 4.0` — SA) | **SIMULATED_FINANCIAL** | `account` (`nameOrig`) | Missing (`PS_20174392719_1491204439457_log.csv`) | **BLOCKED** (Requires Kaggle auth) |
| `elliptic` | Kaggle `ellipticco/elliptic-data-set` (`CC BY-NC-ND 4.0` — NC+ND) | **BLOCKCHAIN_GRAPH** | `node` (`txId`) | Missing (`elliptic_txs_*.csv`) | **BLOCKED** (Requires Kaggle auth; non-commercial) |
| `ieee_cis` | Kaggle `ieee-fraud-detection` (Competition rules click-through) | **GENUINE_TRANSACTIONS** | `transaction` | Missing (`train_transaction.csv`) | **BLOCKED** (Requires auth & competition rules acceptance) |

See `docs/OWNER_ACTIONS.md` for exact URLs, filenames, sizes, and import commands for blocked datasets.

---

## 2. Empirical Results on Genuine Observed Data (`creditcard.csv` — OpenML 1597)

Two strictly chronological evaluations (`60% / 20% / 20%` sorted by `Time`) were executed without label modification or synthetic graph fabrication:

### 2A. Official Account-Pipeline Baseline Script (`scripts/evaluate_public.py`)

Command: `python scripts/evaluate_public.py --max-rows 10000 --max-accounts 120 --bootstrap 200 --paired-bootstrap 200`  
Artifact: `docs/evaluation/public_datasets.json`, `docs/evaluation/PUBLIC_DATASETS.md`  
Scope & Limitation: Subsampled (`6,000 / 2,000 / 2,000` tx; `120` test rows with `13` positives = `10.83%` subsampled prevalence). AEGIS's legacy single-account rules (`Temporal`, `Behavioral`, `Graph`) only observe 1 transaction per anonymized card (`Amount + Time`) without PCA `V1..V28` or multi-transaction topology. We also remediated a bug in `evaluate_public.py` (replaced fake shared sink `"MERCHANT_POS"` with per-tx `"UNLINKED_POS_<idx>"`) and fixed PyTorch `enable_nested_tensor=False` on single-event sequences.

| Method | PR-AUC (95% CI) | P@R50 (Wilson CI) | Notes |
|---|---:|---:|---|
| Plain Isolation Forest | 0.1291 [0.0673, 0.2705] | 7.00% (n=100) | Behavioral features on 1-tx units only |
| XGBoost (AEGIS 11-feat) | 0.1256 [0.0583, 0.2667] | 14.29% (n=49) | Excludes `V1..V28`; near random baseline (`0.1083`) |
| AEGIS Behavioral (refit) | 0.1375 [0.0737, 0.2754] | 8.05% (n=87) | Same |
| AEGIS Temporal / Graph | 0.1083 / 0.1083 | 15.56% (n=45) | No multi-tx or graph topology present |
| AEGIS Fusion (deployed / refit) | 0.0941 / 0.1302 | 10.14% / 8.05% | Confirms legacy account-only extractors do not transfer to anonymous single-tx card rows |

### 2B. Full Natural-Prevalence Tabular V2 Evaluation (`scripts/evaluate_real_world_v2.py`)

Artifact: `ml/models/external_real_world_validation.json`  
Scope: **ALL `284,807` genuine transactions** (`170,884` Train `0.211%`, `56,961` Validation `0.100%`, `56,962` Test `0.132%`, `75` test frauds) using observed `V1..V28 + Amount + LogAmount` (`Time` used exclusively for chronological split; Graph and Temporal `UNAVAILABLE` without synthetic edges).

| Model | ROC-AUC | PR-AUC | Precision | Recall | F1 | Brier | ECE | Recall@P80 | Prec@10 | Classification Acc |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`sup_xgboost_reg` (Val Champion)** | **0.9788** | **0.7699** | 0.0943 | 0.8667 | 0.1702 | 0.0004 | **0.0002** | **0.7733** | 1.0000 | 0.9889 |
| `evidence_fusion_v2_no_graph` | **0.9788** | **0.7698** | 0.0942 | 0.8667 | 0.1699 | 0.0004 | **0.0002** | **0.7733** | 1.0000 | 0.9889 |
| `sup_random_forest_d8` | 0.9686 | **0.7820** | 0.0493 | 0.8667 | 0.0933 | 0.0004 | 0.0002 | 0.7600 | 1.0000 | 0.9778 |
| `sup_random_forest_d12` | 0.9658 | 0.7744 | 0.0518 | **0.8933** | 0.0980 | 0.0004 | 0.0002 | 0.7600 | 1.0000 | 0.9783 |
| `sup_logistic_regression` | **0.9805** | 0.7486 | 0.0511 | **0.8933** | 0.0966 | 0.0005 | 0.0002 | 0.6800 | 1.0000 | 0.9780 |
| `sup_xgboost_deep` | 0.9651 | 0.7258 | 0.0301 | 0.8667 | 0.0583 | 0.0005 | 0.0002 | 0.7333 | 1.0000 | 0.9631 |
| `sup_hist_gradient_boosting` | 0.9114 | 0.6958 | 0.0232 | 0.7733 | 0.0450 | 0.0005 | 0.0002 | 0.6800 | 1.0000 | 0.9567 |

---

## 3. External Validation Conclusion

1. **Real-World Tabular & Missing-Modality Fusion:** Verified `PASS` on 284,807 genuine transactions (`PR-AUC = 0.7699` vs `0.0013` prevalence baseline; `EvidenceFusionV2` gracefully preserves Champion discrimination `0.9788` / `0.7698` when Graph and Temporal layers are `UNAVAILABLE`).
2. **Account-Level Money-Mule Topology & Sequence Transfer:** Remains **BLOCKED** pending operator placement of Kaggle-gated **IBM AML**, **PaySim**, or **Elliptic** datasets (`docs/OWNER_ACTIONS.md`).
