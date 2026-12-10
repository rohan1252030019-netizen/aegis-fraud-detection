# AEGIS Multi-Dataset Fraud & Money-Mule Detection Report

## 1. Methodology & Architecture
- **Environment:** Windows 11, Intel i5 12th Gen (16 GB RAM), NVIDIA RTX 4050 Laptop GPU (6 GB VRAM), Python `3.12.14` (`.venv`), PyTorch `2.14.1+cu126`, PyTorch Geometric `2.8.1`.
- **Leakage Controls (`LEAKAGE_NOTES.md`):**
  - Strictly chronological splits (`month` for BAF, `step` for PaySim, `TransactionDT` for IEEE-CIS, `timestamp_sec` for IBM AML).
  - Preprocessors (`TabularPreprocessor`: medians, frequency maps, smoothed target encoding, `RobustScaler`) fitted on `train` only.
  - Entity graph statistics (IEEE-CIS NetworkX graph; IBM AML account node features) computed on `train` only; PaySim `oldbalance*`, `newbalance*`, and `isFlaggedFraud` dropped at load time.
  - Isotonic probability calibration and cost-optimal decision thresholds (`missed_fraud_cost * FN + false_alert_cost * FP`) fitted on `val` only.
- **Hardware Discipline:** Float32/category downcasting + parquet caching in `cache/`; peak RSS stayed at **1.11–2.61 GB** (budget: `< 14 GB`) and peak VRAM at **0.06 GB** (budget: `< 5.5 GB`).

---

## 2. Cross-Dataset & Cross-Model Results (`reports/model_comparison.csv`)

| Dataset | Model | Device | PR-AUC | ROC-AUC | Recall @ 1% FPR | Precision@1000 | F1 | ECE | Threshold |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baf` | `xgboost` | `cuda` | **0.1984** | **0.8954** | **0.2507** | **0.3070** | **0.2838** | 0.0032 | 0.1125 |
| `baf` | `logistic_regression` | `cpu` | 0.1715 | 0.8844 | 0.2129 | 0.2770 | 0.2510 | 0.0042 | 0.1071 |
| `baf` | `lightgbm` | `cpu` | 0.1486 | 0.8694 | 0.2171 | 0.2630 | 0.2369 | 0.0037 | 0.1014 |
| `paysim` | `xgboost` | `cuda` | **0.4960** | **0.9722** | **0.7147** | **0.9390** | **0.4582** | 0.0022 | 0.0321 |
| `paysim` | `logistic_regression` | `cpu` | 0.0862 | 0.8818 | 0.2409 | 0.3930 | 0.1523 | 0.0037 | 0.0142 |
| `paysim` | `lightgbm` | `cpu` | 0.0632 | 0.6806 | 0.3579 | 0.0860 | 0.2275 | 0.0034 | 0.0478 |
| `ieee_cis` | `xgboost` | `cuda` | **0.4939** | 0.8910 | **0.4252** | **0.8550** | **0.4216** | 0.0029 | 0.0940 |
| `ieee_cis` | `catboost` | `gpu` | 0.4671 | **0.9017** | 0.3847 | 0.8050 | 0.3842 | 0.0027 | 0.0883 |
| `ieee_cis` | `lightgbm` | `cpu` | 0.2765 | 0.8468 | 0.2929 | 0.5310 | 0.2591 | 0.0085 | 0.0829 |
| `ieee_cis` | `logistic_regression` | `cpu` | 0.1223 | 0.7747 | 0.0295 | 0.1440 | 0.2194 | 0.0053 | 0.0829 |
| `ibm_aml` | `xgboost` | `cuda` | **0.4180** | **0.9816** | **0.5576** | 0.7230 | **0.3979** | 0.0053 | 0.0661 |
| `ibm_aml` | `stacked_ensemble` | `cpu` | 0.4027 | 0.9813 | 0.5178 | **0.7280** | **0.3979** | 0.0052 | 0.0674 |
| `ibm_aml` | `lightgbm` | `cpu` | 0.3674 | 0.9741 | 0.4992 | 0.6520 | 0.3774 | 0.0054 | 0.0661 |
| `ibm_aml` | `gnn_sage_gat` | `cuda` | 0.1005 | 0.5000 | 0.0000 | 0.0170 | 0.1826 | 0.0316 | 0.1321 |
| `ibm_aml` | `logistic_regression` | `cpu` | 0.0592 | 0.9176 | 0.0000 | 0.5370 | 0.1146 | 0.0058 | 0.0241 |

---

## 3. BAF Fairness & Variant Shift (`reports/baf_metrics.json`)
- **Age Disparity (`Base`, `month == 7`):**
  - `age<50`: TPR = `0.3099`, FPR = `0.0146`, PR-AUC = `0.1578`, flagged rate = `1.81%`
  - `age>=50`: TPR = `0.5455`, FPR = `0.0516`, PR-AUC = `0.2948`, flagged rate = `6.79%`
  - **Finding:** Older applicants (`age>=50`) experience a **3.5x higher false-positive rate** (`5.16%` vs `1.46%`) under a global cost-optimal threshold (`0.1125`), requiring subgroup-aware threshold post-processing or fairness constraints before deployment.
- **Temporal / Covariate Shift Across Variants (`month == 7`):**
  - `Base`: PR-AUC `0.1984` · `Variant I`: `0.1847` · `Variant II`: `0.1935` · `Variant III`: `0.0968` · `Variant IV`: `0.0968` · `Variant V`: `0.1069`.
- **PSI Feature Drift (`month 0..5` -> `month 7`):** High shift on `velocity_4w` (`PSI=3.698`), `velocity_24h` (`2.3169`), and `velocity_6h` (`1.2211`).

---

## 4. IBM AML Pattern-Level Detection (`HI-Small` + `LI-Small`)
- **Subsampling Note:** `HI-Small + LI-Small` totals `12,002,394` rows; for 16 GB RAM budget, Stage 4 used a deterministic time-stratified sample (`2,500,000` rows retaining all `8,742` laundering rows and uniformly time-strided negatives).
- **Test Recall by `Patterns.txt` Laundering Typology (`xgboost`, threshold `0.0661`):**
  - `STACK`: **84.21%** (`192/228`) · `CYCLE`: **84.07%** (`153/182`) · `BIPARTITE`: **82.05%** (`128/156`)
  - `FAN-OUT`: **81.73%** (`170/208`) · `FAN-IN`: **80.45%** (`144/179`) · `GATHER-SCATTER`: **80.37%** (`393/489`)
  - `SCATTER-GATHER`: **77.87%** (`285/366`) · `RANDOM`: **76.47%** (`91/119`) · `UNLISTED_LAUNDERING`: **56.52%** (`941/1665`)
- **GNN Cold-Start Observation:** `gnn_sage_gat` trained on `train`-only account features & `train`-only edges scored `0.5000` ROC-AUC on strictly unseen `test` accounts (`~train & ~val`) because inductive `test`-split edges were withheld during scoring. Including observed real-time `t <= now` edges at inference time is the immediate next step to unlock GNN inductive scoring.

---

## 5. Limitations & Next Steps
1. **Synthetic / Public Data Only:** BAF, PaySim, and IBM AML are synthetic generators; IEEE-CIS is card-not-present e-commerce fraud. **No real UPI, IMPS, or NEFT bank transaction rail has been evaluated.**
2. **Next Steps:**
   - Enable real-time inductive edge streaming (`t <= now`) for `HybridSageGatNet` at inference.
   - Add group-calibrated thresholds for `age>=50` on BAF to equalize FPR (`<= 1.5%`).
   - Run shadow-mode evaluation on anonymized domestic bank rails before any automated blocking.
