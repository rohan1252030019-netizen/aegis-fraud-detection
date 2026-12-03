# AEGIS Cross-Generator Generalization, Typology Holdout & Fusion V2 Stress Report

**Verification Status:** PASS (Executed Zero-Retuning Cross-Generator & 8-Scenario Stress Suite)  
**Primary Evidence:** `ml/models/cross_generator_and_fusion_report.json` (`scripts/run_cross_generator_validation.py`, runtime `223.62s`, seeds `[20260101, 20260102]`)

---

## 1. Cross-Generator Zero-Retuning Transfer (`V3.1 <-> V4`)

Models were fitted strictly on Source Train + Validation (no retuning, recalibration, or threshold adjustment on Target) and evaluated once on frozen Target Test cohorts (`n=125`, `25` mules, `100` legit, unseen `structuring_no_topology` included).

### 1A. Train on `V3.1` -> Frozen `V4` Holdout

| Model | ROC-AUC (Mean +/- Std) | PR-AUC Mean | ECE Mean | Classification Accuracy |
|---|---:|---:|---:|---:|
| `gnn_gat` | 0.9720 +/- 0.0175 | 0.8895 | 0.0960 | 0.9200 |
| `gnn_graphsage` | 0.9576 +/- 0.0051 | 0.8246 | 0.0960 | 0.9000 |
| `sup_random_forest_d8` | 0.9325 +/- 0.0086 | 0.7384 | 0.0936 | 0.8200 |
| `sup_xgboost_reg` | 0.9133 +/- 0.0092 | 0.6591 | 0.1061 | 0.8600 |
| `sup_logistic_regression` | 0.9132 +/- 0.0453 | 0.7807 | 0.0689 | 0.9040 |
| `sup_random_forest_d12` | 0.9105 +/- 0.0126 | 0.6608 | 0.1004 | 0.8040 |
| `sup_hist_gradient_boosting` | 0.8643 +/- 0.0216 | 0.5813 | 0.1270 | 0.7680 |
| `temporal_gru` | 0.8008 +/- 0.1273 | 0.5941 | 0.2041 | 0.8360 |

### 1B. Train on `V4` -> Frozen `V3.1` Holdout

| Model | ROC-AUC (Mean +/- Std) | PR-AUC Mean | ECE Mean | Classification Accuracy |
|---|---:|---:|---:|---:|
| `temporal_gru` | 0.7790 +/- 0.0467 | 0.5538 | 0.1436 | 0.8000 |
| `gnn_graphsage` | 0.7770 +/- 0.0014 | 0.4307 | 0.2278 | 0.6560 |
| `gnn_gat` | 0.7326 +/- 0.1423 | 0.4127 | 0.2907 | 0.6800 |
| `sup_random_forest_d12` | 0.6785 +/- 0.1421 | 0.3259 | 0.1387 | 0.7760 |
| `sup_logistic_regression` | 0.6626 +/- 0.1168 | 0.3294 | 0.2022 | 0.7840 |
| `sup_random_forest_d8` | 0.6401 +/- 0.0655 | 0.2814 | 0.1565 | 0.7840 |
| `sup_hist_gradient_boosting` | 0.6106 +/- 0.0308 | 0.2626 | 0.1780 | 0.7360 |
| `sup_xgboost_reg` | 0.5693 +/- 0.0369 | 0.2405 | 0.2641 | 0.6760 |

**Key Finding (Asymmetric Generalization):** Training on harder, higher-overlap `V3.1` generalizes strongly to `V4` (`RF d8 ROC=0.9325`, `GAT=0.9720`). Conversely, training on wider-margin `V4` degrades heavily under transfer to `V3.1` (`XGBoost ROC=0.5693`, `RF d12=0.6785`, high `ECE=0.1387..0.2907`). Future training mixes for synthetic validation should anchor on `V3.1` overlap regimes rather than `V4` alone.

---

## 2. Leave-One-Archetype-Out (`V4`) & Class-Imbalance Prior Shift

### 2A. Unseen Fraud Typology Holdouts (`V4`, `seed=20260101`, Champion=`logistic_regression`)

| Held-Out Archetype | ROC-AUC | PR-AUC | Recall@P80 | Brier | ECE | Accuracy |
|---|---:|---:|---:|---:|---:|---:|
| `structuring_no_topology` | 0.8094 | 0.7025 | 0.6000 | 0.0848 | 0.0887 | 0.9040 |
| `sleeper_smurfing` | 0.9358 | 0.8972 | 0.8800 | 0.0347 | 0.0329 | 0.9520 |
| `cycle_ring` | 0.9358 | 0.8992 | 0.8800 | 0.0354 | 0.0451 | 0.9520 |
| `rapid_passthrough` | 0.9528 | 0.9131 | 0.9200 | 0.0424 | 0.0474 | 0.9360 |

### 2B. Class-Imbalance Prior Shift (`V4`, frozen threshold `0.5714`, zero retuning)

| Legit:Mule Ratio | Prevalence | ROC-AUC | PR-AUC | Precision | Recall | ECE | Accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|
| `4:1` | 0.2000 | 0.8382 | 0.6944 | 0.7391 | 0.6800 | 0.0904 | 0.8880 |
| `10:1` | 0.0909 | 0.8344 | 0.5568 | 0.7647 | 0.6500 | 0.0439 | 0.9500 |
| `25:1` | 0.0385 | 0.8426 | 0.6349 | 0.7000 | 0.7000 | 0.0217 | 0.9769 |
| `50:1` | 0.0196 | 0.8244 | 0.6732 | 0.8000 | 0.6667 | 0.0159 | 0.9902 |

*Terminology Note:* Classification accuracy (`0.8880 -> 0.9902` as prevalence falls to `1.96%`) rises trivially under majority-class dominance and is reported strictly separately from rank-order `ROC-AUC` (`0.8382 -> 0.8244`) and `PR-AUC` (`0.6944 -> 0.5568..0.6732`).

---

## 3. Evidence Fusion V2 8-Scenario Stress Evaluation

Compares **Primary Champion Alone** vs **EvidenceFusionV2** (`alpha=0.10`, `primary_dominance_floor=0.85`) vs **OOF Stacking** vs **Legacy Static V1** (`seed=20260101`).

### 3A. `V3.1` (`Champion = random_forest_d12`)

| Scenario | Primary Alone (ROC / PR / Acc / ECE) | EvidenceFusionV2 (ROC / PR / Acc / ECE) | Delta (dROC / dPR) | OOF Stacking ROC | Legacy Static V1 ROC |
|---|---|---|---|---:|---:|
| `1_normal` | 0.9170 / 0.6728 / 0.8640 / 0.0880 | **0.9178 / 0.7577 / 0.8960 / 0.0660** | +0.0008 / +0.0849 | 0.9172 | 0.5942 |
| `2_missing_graph` | 0.9170 / 0.6728 / 0.8640 / 0.0880 | **0.9134 / 0.7505 / 0.8880 / 0.0674** | -0.0036 / +0.0777 | 0.9124 | 0.5644 |
| `3_missing_temporal` | 0.9170 / 0.6728 / 0.8640 / 0.0880 | **0.9230 / 0.7305 / 0.8800 / 0.0786** | +0.0060 / +0.0577 | 0.9100 | 0.5738 |
| `4_missing_behavioral` | 0.9170 / 0.6728 / 0.8640 / 0.0880 | **0.9128 / 0.7338 / 0.8960 / 0.0559** | -0.0042 / +0.0610 | 0.9188 | 0.5914 |
| `5_noisy_secondary` | 0.9170 / 0.6728 / 0.8640 / 0.0880 | **0.9100 / 0.7528 / 0.8720 / 0.0748** | -0.0070 / +0.0800 | 0.8984 | 0.5696 |
| `6_contradictory_evidence` | **0.9170 / 0.6728** / 0.8640 / 0.0880 | 0.8478 / 0.5093 / 0.8640 / **0.0642** | -0.0692 / -0.1635 | 0.8240 | **0.0218** |
| `7_distribution_shift_to_v4` | 0.8780 / 0.5188 / 0.7840 / 0.1599 | **0.8964 / 0.6950 / 0.7920 / 0.1502** | +0.0184 / +0.1762 | 0.8352 | 0.6910 |
| `8_unseen_sleeper_smurfing` | 0.8668 / 0.4847 / 0.7360 / 0.2121 | **0.8880 / 0.6255 / 0.7360 / 0.2079** | +0.0212 / +0.1408 | 0.8112 | 0.7120 |

### 3B. `V4` (`Champion = logistic_regression` on 180/45 split)

| Scenario | Primary Alone (ROC / PR / Acc / ECE) | EvidenceFusionV2 (ROC / PR / Acc / ECE) | Delta (dROC / dPR) | OOF Stacking ROC | Legacy Static V1 ROC |
|---|---|---|---|---:|---:|
| `1_normal` | 0.8722 / 0.8042 / 0.9360 / 0.0620 | **0.9174 / 0.8716 / 0.9200 / 0.0275** | +0.0452 / +0.0674 | 0.9136 | 0.7444 |
| `2_missing_graph` | 0.8722 / 0.8042 / 0.9360 / 0.0620 | **0.9404 / 0.8828 / 0.9280 / 0.0282** | +0.0682 / +0.0786 | 0.9108 | 0.7920 |
| `3_missing_temporal` | 0.8722 / 0.8042 / 0.9360 / 0.0620 | **0.9242 / 0.8820 / 0.9280 / 0.0214** | +0.0520 / +0.0778 | **0.9746** | 0.6672 |
| `4_missing_behavioral` | 0.8722 / 0.8042 / 0.9360 / 0.0620 | 0.8650 / **0.8416** / 0.9200 / **0.0329** | -0.0072 / +0.0374 | 0.8780 | 0.6076 |
| `5_noisy_secondary` | 0.8722 / 0.8042 / 0.9360 / 0.0620 | **0.8948 / 0.8622 / 0.9360 / 0.0246** | +0.0226 / +0.0580 | 0.8996 | 0.6060 |
| `6_contradictory_evidence` | **0.8722 / 0.8042 / 0.9360** / 0.0620 | 0.7632 / 0.7433 / 0.9040 / **0.0185** | -0.1090 / -0.0609 | 0.7884 | **0.0296** |
| `7_distribution_shift_to_v3_1` | 0.7000 / 0.3375 / 0.7600 / 0.2186 | **0.7824 / 0.4268 / 0.7840 / 0.1794** | +0.0824 / +0.0893 | 0.7836 | 0.6950 |
| `8_unseen_sleeper_smurfing` | **0.9468** / 0.8624 / **0.9600** / 0.0507 | 0.9464 / **0.9385** / 0.9520 / **0.0343** | -0.0004 / +0.0761 | 0.9512 | 0.6650 |

**Honest Interpretation:**
- `EvidenceFusionV2` improves `PR-AUC` over Primary Champion Alone in **7 of 8** scenarios (`+0.0374` to `+0.1762`), lowers calibration error (`ECE`), and survives `Legacy Static V1`'s total collapse (`ROC=0.0218/0.0296`) under adversarial contradictory evidence.
- However, `EvidenceFusionV2` does **NOT** strictly preserve 100% of Champion accuracy/ROC under all perturbations: under `6_contradictory_evidence` (high-confidence inverted secondary layers), `ROC-AUC` declines (`-0.0692` on `V3.1`, `-0.1090` on `V4`) and `V4` threshold accuracy shifts `-0.008` to `-0.032` in normal/shift scenarios. Primary-only scoring remains safer when secondary modalities are suspected adversarial.
