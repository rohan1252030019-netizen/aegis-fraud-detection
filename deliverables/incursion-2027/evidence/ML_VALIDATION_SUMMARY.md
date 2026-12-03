# AEGIS (`v2.0.0`) — ML Scientific Validation Summary

All metrics below are directly read from machine-generated evaluation outputs:
- [external_real_world_validation.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/external_real_world_validation.json)
- [release_metrics_summary.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/release_metrics_summary.json)
- [phase6_phase7_study_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/phase6_phase7_study_report.json)
- [cross_generator_and_fusion_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/cross_generator_and_fusion_report.json)

---

## 1. Strict Split & Leakage Controls

- **Chronological Disjoint Windows:** Train `[-21d..-14d]`, Validation `[-14d..-7d]`, Held-out Test `[-7d..0d]`.
- **Entity Isolation:** `verify_temporal_entity_split()` confirms zero account overlap across train/validation/test splits.
- **Validation-Only Selection:** Champion model, probability calibrator (isotonic / Platt / temperature scaling), and operating thresholds (`FPR <= 0.05` target) are fitted solely on Validation splits.

---

## 2. Real-World External Benchmark (ULB European Credit Card Fraud — OpenML 1597)

- **Dataset Provenance:** Observed anonymized European card transactions (`data/creditcard.csv`, SHA-256 `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a`).
- **Splits:** Train `170,884` (`360` fraud, `0.2107%`), Validation `56,961` (`57` fraud, `0.1001%`), Test `56,962` (`75` fraud, `0.1317%`, **majority baseline `99.8683%`**).
- **Prediction Unit:** Single card transactions (`graph_and_sequence_applicable = false`).

| Model | Test ROC-AUC | Test PR-AUC | Recall@P>=0.80 | FP / 1k Legit | Test ECE | Confusion Matrix |
|---|---:|---:|---:|---:|---:|---|
| `sup_xgboost_reg` (**Val Champion**) | **0.9788** | **0.7699** | **0.7733** | **10.97** | **0.0002** | `TP=65, FP=624, TN=56263, FN=10` |
| `evidence_fusion_v2_no_graph` | 0.9788 | 0.7698 | 0.7733 | 10.99 | 0.0002 | `TP=65, FP=625, TN=56262, FN=10` |
| `sup_random_forest_d8` | 0.9686 | 0.7820 | 0.7600 | 22.03 | 0.0002 | `TP=65, FP=1253, TN=55634, FN=10` |
| `sup_logistic_regression` | 0.9805 | 0.7486 | 0.6800 | 21.89 | 0.0002 | `TP=67, FP=1245, TN=55642, FN=8` |
| `sup_hist_gradient_boosting` | 0.9114 | 0.6958 | 0.6800 | 43.02 | 0.0002 | `TP=58, FP=2447, TN=54440, FN=17` |

**Note:** Licensed multi-account banking/AML datasets (`IBM AML`, `PaySim`, `Elliptic Bitcoin`, `IEEE-CIS`) remain **BLOCKED** on Kaggle login/license acceptance.

---

## 3. Multi-Account Synthetic Cohort Benchmarks (V4 & V3.1, 3 Seeds)

**Disclaimer:** Synthetic cohorts verify pipeline discrimination, fusion resilience, and calibration mechanics; they do NOT measure real bank production accuracy.

- **Synthetic V4 (`N_test=336`, majority `80.36%`):**
  - Supervised V2 (`random_forest_d8` / `random_forest_d12`): `ROC-AUC=0.9652` / `0.9490`, `PR-AUC=0.8990` / `0.8685` vs V1 `temporal_rules` (`PR-AUC=0.3814`) and `fusion_2_legacy_static_v1` (`PR-AUC=0.2907`).
  - Persisted Champion (`champion_model.joblib`, chronological V4 holdout with OOD `feature_envelope`): `random_forest_d12` (`PROMOTED=True`, Test `ROC-AUC=0.9964`, `PR-AUC=0.9793`, `F1=0.8955`, `ECE=0.027`, `TP=30, FP=7, TN=113, FN=0`).
  - Unpromoted Transformer (`temporal_transformer.pt`): `NOT_PROMOTED` (`pr_auc=0.429508 < 0.50`, `excluded_layers`).
- **GNN Validation-Fitted Post-Hoc Calibration (`phase6_phase7_study_report.json`):**
  - `V3.1`: `GCN` ECE `0.1375 -> 0.0604`, `GraphSAGE` ECE `0.1084 -> 0.0475`, `GAT` ECE `0.1269 -> 0.0544`.
  - `V4`: `GCN` ECE `0.1570 -> 0.0405`, `GraphSAGE` ECE `0.1312 -> 0.0358`, `GAT` ECE `0.2510 -> 0.0328`.
- **Cross-Generator Shift (`V4 -> V3.1`) & OOD Abstention:**
  - Removing `14` scale/shortcut features (`38` robust features) lifts `V4 -> V3.1` 3-seed mean `ROC-AUC` from `0.8003` -> **`0.8537`** (`PR-AUC 0.5256 -> 0.5378`).
  - `ChampionDetector` training `feature_envelope` flags `24.80%` of shifted cross-domain accounts (`4.76%` val false-OOD) -> `ABSTAIN_HUMAN_REVIEW` in `EvidenceFusionV2`.
- **Explainability Fidelity & Parity:**
  - TreeSHAP additivity verified (`additivity_error = 0.0`); Host (`Python 3.13.14`) vs Container (`Python 3.13.18`) prediction diff verified **`0.0`**.
