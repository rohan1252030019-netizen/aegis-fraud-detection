# AEGIS — External Generalization, Calibration & Real-World Evaluation Report

**Version:** `2.0.0-rc.1` (Validation Closure Artifact)  
**Primary Machine Learning Evidence Files:**
- [external_real_world_validation.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/external_real_world_validation.json)
- [cross_generator_and_fusion_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/cross_generator_and_fusion_report.json)
- [phase6_phase7_study_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/phase6_phase7_study_report.json)

---

## 1. Honest Provenance & Dataset Reality Disclosure

- **External Real-World Evaluation (`PASS` within scope / `PARTIAL` for banking):**
  Evaluated on **ULB European Credit Card Fraud (`creditcard.csv`)** via chronological time splits (`train`: `170,884` rows / `360` frauds / `0.2107%` prevalence; `validation`: `56,961` rows / `57` frauds / `0.1001%`; `test`: `56,962` rows / `75` frauds / `0.1317%`).
  - **Scope Distinction:** ULB Credit Card is an **observed real-world financial transaction dataset**, but its prediction unit is **single anonymized card transactions** (`V1..V28` PCA features + `Time` + `Amount`), NOT multi-party banking account graphs (`sender -> receiver`). Therefore, graph GNN layers and account-sequence models do not apply (`evidence_fusion_v2_no_graph` operates in fallback mode without fabricating graph scores).
- **Licensed AML / Money-Mule Datasets (`BLOCKED` — Owner Action Required):**
  IBM AML, PaySim, Elliptic, and IEEE-CIS require authenticated Kaggle downloads / competition license acceptance and remain **BLOCKED** pending host placement into `data/`. **Synthetic V3.1/V4 accuracy MUST NOT be treated as general banking production performance.**

---

## 2. External Real-World Benchmark Results (ULB Credit Card Fraud)

Selected Champion on chronological validation PR-AUC (`0.7771`): **`xgboost_reg`** (`sup_xgboost_reg`).

| Model | Test ROC-AUC | Test PR-AUC | Recall@P80 | Brier | Test ECE | Acc | Latency (batch ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `sup_xgboost_reg` (**Val Champion**) | **0.9788** | **0.7699** | **0.7733** | **0.0004** | **0.0002** | **0.9889** | 70.61 |
| `evidence_fusion_v2_no_graph` | 0.9788 | 0.7698 | 0.7733 | 0.0004 | 0.0002 | 0.9889 | — |
| `sup_random_forest_d8` | 0.9686 | 0.7820 | 0.7600 | 0.0004 | 0.0002 | 0.9778 | 436.01 |
| `sup_random_forest_d12` | 0.9658 | 0.7744 | 0.7600 | 0.0004 | 0.0002 | 0.9783 | 431.25 |
| `sup_logistic_regression` | 0.9805 | 0.7486 | 0.6800 | 0.0005 | 0.0002 | 0.9780 | 35.50 |
| `sup_xgboost_deep` | 0.9651 | 0.7258 | 0.7333 | 0.0005 | 0.0002 | 0.9631 | 54.21 |
| `sup_hist_gradient_boosting` | 0.9114 | 0.6958 | 0.6800 | 0.0005 | 0.0002 | 0.9567 | 132.65 |

Confusion matrix for `sup_xgboost_reg`: `tp=65, fp=624, tn=56263, fn=10` (threshold `0.0013` reflecting real `0.13%` base prevalence).

---

## 3. Cross-Generator Generalization, Covariate Shift & OOD Abstention

Cross-generator experiments (`V3.1 <-> V4`) expose shortcut sensitivity vs domain-invariant features:

| Experiment | Model / Feature Set | Mean ROC-AUC | Mean PR-AUC | Mean ECE | Acc | Notes |
|---|---|---:|---:|---:|---:|---|
| `V3.1 -> V4` (unseen generator) | `gnn_gat` | 0.9720 | 0.8895 | 0.0960 | 0.9200 | Topology transfers upward cleanly |
| `V3.1 -> V4` (unseen generator) | `sup_logistic_regression` | 0.9132 | 0.7807 | 0.0689 | 0.9040 | Clean linear transfer |
| `V4 -> V3.1` (harder shift, 52 feat) | `temporal_gru` / `gnn_graphsage` | 0.7790 / 0.7770 | 0.5538 / 0.4307 | 0.1436 / 0.2278 | 0.800 / 0.656 | Over-confident ECE pre-calibration |
| `V4 -> V3.1` (baseline 52 feat, 3-seed) | Supervised 52-feature | 0.8003 | 0.5256 | 0.0823 | 0.7813 | Overfits 14 scale/amount features |
| `V4 -> V3.1` (**38 scale-invariant**, 3-seed) | `robust_lr` (`scale` dropped) | **0.8537** | **0.5378** | 0.0932 | **0.8107** | **+0.0534 ROC-AUC gain** |

- **14 Scale/Shortcut Features Identified & Isolated:** `active_duration_hrs`, `avg_amount`, `inter_tx_median_sec`, `inter_tx_min_sec`, `log_amount_mean`, `max_amount`, `median_amount`, `net_flow`, `rolling_max_1h_sum`, `rolling_max_24h_sum`, `total_recv`, `total_sent`, `weighted_in_degree`, `weighted_out_degree`.
- **OOD Envelope & Abstention (`ChampionDetector` + `EvidenceFusionV2`):**
  - `ChampionDetector` now persists training `feature_envelope` (`mean`, `std`, `ood_z_threshold`) inside `champion_model.joblib` (verified in `tests/test_intelligence_v2.py`).
  - Across `V4 -> V3.1`, OOD gating flagged **`24.80%`** of shifted cross-domain accounts (`4.76%` false OOD on in-domain validation), triggering `ABSTAIN_HUMAN_REVIEW` (`38.13%` combined OOD+uncertainty abstention) in `EvidenceFusionV2`.
- **Leave-One-Archetype-Out (`V4`, `logistic_regression` champion):**
  `structuring_no_topology` (`ROC 0.8094, PR 0.7025`), `sleeper_smurfing` (`ROC 0.9358, PR 0.8972`), `cycle_ring` (`ROC 0.9358, PR 0.8992`), `rapid_passthrough` (`ROC 0.9528, PR 0.9131`).
- **Imbalance Stress (`V4`, 4:1 to 50:1):**
  `4:1` (`ROC 0.8382, PR 0.6944`), `10:1` (`ROC 0.8344, PR 0.5568`), `25:1` (`ROC 0.8426, PR 0.6349`), `50:1` (`ROC 0.8244, PR 0.6732`).

---

## 4. GNN Validation-Fitted Post-Hoc Calibration (`phase6_phase7_study_report.json`)

Updated `ml/graph/gnn_model.py:train_and_evaluate_gnn` to fit post-hoc calibration (Platt, Temperature Scaling, and Isotonic CV-selected on `validation` logits) before scoring `test` accounts (`3` seeds mean):

| Cohort | GNN Model | ROC-AUC | PR-AUC | Raw Test ECE -> **Calibrated Test ECE** | Raw Brier -> **Calibrated Brier** |
|---|---|---:|---:|---:|---:|
| `V3.1` | `GCN` | 0.9283 | 0.8433 | `0.1375 -> 0.0604` (**-56.1%**) | `0.1079 -> 0.0690` |
| `V3.1` | `GraphSAGE` | 0.9746 | 0.9346 | `0.1084 -> 0.0475` (**-56.2%**) | `0.0935 -> 0.0558` |
| `V3.1` | `GAT` | 0.9845 | 0.9470 | `0.1269 -> 0.0544` (**-57.1%**) | `0.0615 -> 0.0478` |
| `V4` | `GCN` | 0.9943 | 0.9819 | `0.1570 -> 0.0405` (**-74.2%**) | `0.0521 -> 0.0235` |
| `V4` | `GraphSAGE` | 0.9978 | 0.9919 | `0.1312 -> 0.0358` (**-72.7%**) | `0.0404 -> 0.0250` |
| `V4` | `GAT` | 0.9754 | 0.9508 | `0.2510 -> 0.0328` (**-86.9%**) | `0.1013 -> 0.0217` |

All six GNN settings moved strictly below `ECE < 0.065` after post-hoc validation calibration.

---

## 5. Evidence Fusion V2 Stress Suite (8 Scenarios vs V1 Static & Champion-Only)

| Scenario | Primary Alone (PR-AUC V3.1 / V4) | Legacy Static V1 (PR-AUC V3.1 / V4) | **Evidence Fusion V2 (PR-AUC V3.1 / V4)** | V2 ECE (V3.1 / V4) |
|---|---|---|---|---|
| `1_normal` | 0.6728 / 0.8042 | 0.2619 / 0.4955 | **0.7577 / 0.8716** | 0.0660 / 0.0275 |
| `2_missing_graph` | 0.6728 / 0.8042 | 0.2537 / 0.4972 | **0.7505 / 0.8828** | 0.0674 / 0.0282 |
| `3_missing_temporal` | 0.6728 / 0.8042 | 0.3030 / 0.4813 | **0.7305 / 0.8820** | 0.0786 / 0.0214 |
| `4_missing_behavioral` | 0.6728 / 0.8042 | 0.2550 / 0.3983 | **0.7338 / 0.8416** | 0.0559 / 0.0329 |
| `5_noisy_secondary` | 0.6728 / 0.8042 | 0.2346 / 0.3132 | **0.7528 / 0.8622** | 0.0748 / 0.0246 |
| `6_contradictory_evidence` | 0.6728 / 0.8042 | 0.1124 / 0.1147 | **0.5093 / 0.7433** | 0.0642 / 0.0185 |
| `7_distribution_shift` | 0.5188 / 0.3375 | 0.5292 / 0.4632 | **0.6950 / 0.4268** | 0.1502 / 0.1794 |
| `8_unseen_archetype` | 0.4847 / 0.8624 | 0.4384 / 0.4265 | **0.6255 / 0.9385** | 0.2079 / 0.0343 |
