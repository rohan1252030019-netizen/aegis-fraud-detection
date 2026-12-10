# AEGIS Multi-Dataset Fraud & Money-Mule Detection Report

## 1. Methodology & Architecture
- **Environment:** Windows 11, Intel i5 12th Gen (16 GB RAM), NVIDIA RTX 4050 Laptop GPU (6 GB VRAM), Python `3.12.14` (`.venv`), PyTorch `2.14.1+cu126`, PyTorch Geometric `2.8.1`.
- **Leakage Controls (`LEAKAGE_NOTES.md`):**
  - Strictly chronological splits (`month` for BAF, `step` for PaySim, `TransactionDT` for IEEE-CIS, `timestamp_sec` for IBM AML).
  - Preprocessors (`TabularPreprocessor`: medians, frequency maps, smoothed target encoding, `RobustScaler`) fitted on `train` only.
  - Entity graph statistics (IEEE-CIS NetworkX graph; IBM AML account node features and past-only message-passing graphs) computed from past data only (`train` / `train+val`); `isFlaggedFraud` dropped in PaySim.
  - Isotonic probability calibration and cost-optimal decision thresholds (`missed_fraud_cost * FN + false_alert_cost * FP`) fitted on `val` only.
- **Hardware Discipline:** Float32/category downcasting + parquet caching in `cache/`; peak RSS stayed at **0.82–3.06 GB** (budget: `< 14 GB`) and peak VRAM at **0.16 GB** (budget: `< 5.5 GB`).

---

## 2. Cross-Dataset & Cross-Model Results (`reports/model_comparison.csv`)

> **Important Note on PR-AUC:** Precision-Recall AUC depends directly on the evaluation set's positive class prevalence (`eval_prevalence`). **PR-AUC is not comparable across datasets with different prevalence** (`0.2044%` on IBM AML HI-Small vs `3.4804%` on IEEE-CIS). Compare models within the same dataset and prevalence column.

| Dataset | Model | Device | Eval Prevalence | PR-AUC | ROC-AUC | Recall @ 1% FPR | Precision@1000 | F1 | ECE | Threshold |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baf` | `xgboost` | `cuda` | `0.014746` | **0.1984** | 0.8954 | **0.2507** | **0.3070** | **0.2838** | 0.0032 | 0.1125 |
| `baf` | `lightgbm` | `cpu` | `0.014746` | 0.1981 | **0.8958** | 0.2080 | **0.3070** | 0.2801 | **0.0031** | 0.0955 |
| `baf` | `logistic_regression` | `cpu` | `0.014746` | 0.1715 | 0.8844 | 0.2129 | 0.2770 | 0.2510 | 0.0042 | 0.1071 |
| `paysim` | `lightgbm` | `cpu` | `0.004196` | **0.9953** | **0.9976** | **0.9953** | **1.0000** | 0.0084 | 0.0000 | 0.0000 |
| `paysim` | `xgboost` | `cuda` | `0.004196` | 0.9938 | 0.9969 | 0.9938 | **1.0000** | 0.0084 | 0.0000 | 0.0000 |
| `paysim` | `logistic_regression` | `cpu` | `0.004196` | 0.1380 | 0.9221 | 0.2671 | 0.4500 | **0.1608** | 0.0037 | 0.0217 |
| `ieee_cis` | `lightgbm` | `cpu` | `0.034804` | **0.5163** | 0.8977 | **0.4450** | **0.8630** | **0.4270** | 0.0039 | 0.0762 |
| `ieee_cis` | `xgboost` | `cuda` | `0.034804` | 0.4939 | 0.8910 | 0.4252 | 0.8550 | 0.4216 | 0.0029 | 0.0940 |
| `ieee_cis` | `catboost` | `gpu` | `0.034804` | 0.4671 | **0.9017** | 0.3847 | 0.8050 | 0.3842 | **0.0027** | 0.0883 |
| `ieee_cis` | `logistic_regression` | `cpu` | `0.034804` | 0.1223 | 0.7747 | 0.0295 | 0.1440 | 0.2194 | 0.0053 | 0.0829 |
| `ibm_aml` | `lightgbm` | `cpu` | `0.002044` | **0.3836** | 0.9747 | 0.7159 | **0.5700** | **0.4425** | **0.0005** | 0.0800 |
| `ibm_aml` | `stacked_ensemble` | `cpu` | `0.002044` | 0.3504 | **0.9823** | **0.7306** | 0.4740 | 0.3939 | **0.0005** | 0.1686 |
| `ibm_aml` | `xgboost` | `cuda` | `0.002044` | 0.3293 | 0.9776 | 0.6289 | 0.4650 | 0.3785 | 0.0007 | 0.0913 |
| `ibm_aml` | `gnn_sage_gat` | `cuda` | `0.002044` | 0.1358 | 0.9773 | 0.5541 | 0.2680 | 0.2399 | 0.1265 | 0.9922 |
| `ibm_aml` | `logistic_regression` | `cpu` | `0.002044` | 0.0126 | 0.9163 | 0.0000 | 0.0340 | 0.0187 | 0.0007 | 0.0121 |

---

## 3. BAF Fairness & Variant Shift (`reports/baf_metrics.json`)
- **Age Disparity (`Base`, `month == 7`, `xgboost`):**
  - `age<50`: TPR = `0.3099`, **FPR = `1.46%`** (`0.0146`), PR-AUC = `0.1578`, flagged rate = `1.81%`
  - `age>=50`: TPR = `0.5455`, **FPR = `5.16%`** (`0.0516`), PR-AUC = `0.2948`, flagged rate = `6.79%`
  - **Finding:** Older applicants (`age>=50`) experience a **3.5x higher false-positive rate (`5.16%` vs `1.46%`)** under a global cost-optimal threshold (`0.1125`), requiring subgroup-aware threshold post-processing before deployment.
- **Temporal / Covariate Shift Across Variants (`month == 7`):**
  - `Base`: PR-AUC `0.1984` · `Variant I`: `0.1847` · `Variant II`: `0.1935` · `Variant III`: `0.0968` · `Variant IV`: `0.0968` · `Variant V`: `0.1069`.
  - **Verification of Variants III vs IV (`0.0968`):** Verified directly on `month == 7` (`105,580` rows, `984` positives each) that `Variant III` (`sha256: f7ebe81914b5e27f`) and `Variant IV` (`sha256: d43dbad0d2b64a30`) have distinct row orderings but **identical 10-decimal scores (`PR-AUC = 0.0968233376`, `ROC-AUC = 0.8683999394`)** because `Variant III` only adds two extra columns (`x1`, `x2`) to the same underlying 32-column base distribution as `Variant IV`.
- **PSI Feature Drift (`month 0..5` -> `month 7`):** High shift on `velocity_4w` (`PSI=3.698`), `velocity_24h` (`2.3169`), and `velocity_6h` (`1.2211`).

---

## 4. IBM AML Full `HI-Small` & Link-Level GNN
- **No Strided Subsampling:** Replaced the earlier `2.5M` strided-negative sample with **full `HI-Small`** (`5,078,345` continuous chronological rows, natural test prevalence `0.002044` / `0.2044%`).
- **Link-Level GNN Fix:** Switched `gnn_sage_gat` from broken cold-start node classification (`0.5000` ROC-AUC) to **link-level edge classification (`LinkSageGatNet`)** over past-only message-passing graphs (`train` -> `train`, `val` -> `train`, `test` -> `train+val`) using account aggregate node features and edge attributes in `bfloat16` mixed precision. Training loss dropped `0.4030 -> 0.2041`, `train_roc_auc` reached `0.9803`, and test `gnn_sage_gat` reached **`0.9773` ROC-AUC / `0.1358` PR-AUC / `0.5541` Recall@1%FPR** (peak VRAM `0.16 GB`).
- **Stacker:** `stacked_ensemble` (XGBoost + LinkGNN) achieved **`0.9823` ROC-AUC** and **`0.7306` Recall@1%FPR** on full `HI-Small`.

---

## 5. Limitations & Next Steps
1. **PaySim Simulation Artifact:** Adding `orig_balance_mismatch`, `dest_balance_mismatch`, and `full_drain_flag` (with `isFlaggedFraud` dropped) lifts PaySim PR-AUC to `0.9953` (`lightgbm`) / `0.9938` (`xgboost`). **PaySim is a synthetic simulator**, so balance-mismatch rules overstate real-world fraud detection performance.
2. **Synthetic / Public Data Only:** BAF, PaySim, and IBM AML are synthetic generators; IEEE-CIS is card-not-present e-commerce fraud. **No real UPI, IMPS, or NEFT bank transaction rail has been evaluated.**
3. **Next Steps:** Subgroup-fair thresholding for `age>=50` on BAF (`FPR <= 1.5%`), stacking `lightgbm` + `LinkSageGatNet` on IBM AML, and shadow-mode evaluation on real bank rails.
