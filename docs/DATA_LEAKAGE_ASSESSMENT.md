# AEGIS Data Leakage & Synthetic Shortcut Audit

**Verification Status:** PASS (Automated Audit Executed)  
**Primary Evidence:** `ml/models/cross_generator_and_fusion_report.json`, `tests/test_leakage_and_cross_generator.py`, `ml/models/intelligence_v2_benchmark.json`

---

## 1. Executive Audit Verdict

The near-perfect V4 benchmark metrics (`GAT ROC-AUC: 0.9978 +/- 0.0038`, `PR-AUC: 0.9926 +/- 0.0128`; `persisted_champion RandomForest d12 ROC-AUC: 0.9964`, `PR-AUC: 0.9793`) are **NOT caused by data leakage, target leakage, future-transaction leakage, or cross-split entity contamination**.

Instead, empirical single-feature separability and distribution audits demonstrate that **`generator_v4` generates artificially wide marginal separation between legitimate and mule cohorts**, making V4 substantially easier to classify than `generator_v3_1` (`RandomForest d12 ROC-AUC: 0.9081 +/- 0.0611`, `PR-AUC: 0.7387 +/- 0.1590`).

---

## 2. Structural & Temporal Leakage Checks

| Audit Dimension | Verification Method | Observed Result | Verdict |
|---|---|---|---|
| **Future Transaction Leakage** | Mutated all transaction amounts (`*100` / `*200`) and injected fake `FUT_*` edges strictly after `as_of` cutoff (`tests/test_leakage_and_cross_generator.py`, `scripts/run_cross_generator_validation.py`). | `max_abs_diff = 0.0` across all 52 `FeatureExtractorV2` columns on both `V3.1` and `V4`. | PASS |
| **Graph Adjacency Leakage** | Built `build_causal_graph_tensors` strictly from pre-cutoff transactions and compared `adj_norm` before/after future edge injection. | `max_adj_diff = 0.0`; labels are excluded from `X` and `adj_norm`. | PASS |
| **Target / Label Permutation Sanity** | Randomly permuted training labels `y_tr` while retaining identical validation/test windows (`seed=20260101`). | `V4` Champion test `ROC-AUC = 0.4755` (`PR-AUC = 0.2861`); `V3.1` `ROC-AUC = 0.5856` (`PR-AUC = 0.2310`). | PASS |
| **Cross-Split Account / Tx Overlap** | Enforced `verify_temporal_entity_split(tr_df, va_df, te_df)` across disjoint chronological windows (`[-21d..-14d]`, `[-14d..-7d]`, `[-7d..0d]`). | Zero shared transaction IDs, zero shared account IDs across Train/Val/Test, strictly monotonic window ordering. | PASS |
| **Calibration & Threshold Scope** | Inspected `ml/supervised/champion.py` (`train_and_select_champion`). | Platt/Isotonic calibrators and `FPR <= 0.05` thresholds fitted solely on validation; Champion selected on validation PR-AUC; frozen test scored once. | PASS |
| **GNN Probability Calibration Gap** | Inspected `ml/models/intelligence_v2_benchmark.json` ECE column. | On `V4`, `GAT` exhibits `ROC-AUC = 0.9978` but `ECE = 0.2349` (`GraphSAGE ECE = 0.2450`, `GCN ECE = 0.2383`), vs calibrated `RandomForest d12 ECE = 0.0407` (`0.0270` persisted). Raw GNN outputs are **not calibrated probabilities**. | PASS (Documented Defect Mitigation Needed Before Direct Probability Use) |

---

## 3. Root Cause of Near-Perfect `V4` Results (Generator Separability Shortcut)

Single-feature bidirectional ROC-AUC analysis on unseen test splits (`ml/models/cross_generator_and_fusion_report.json`) exposes why `V4` separates almost linearly:

| Feature (`FeatureExtractorV2`) | V3.1 Single-Feature Test AUC | V3.1 Legit vs Mule Median | V4 Single-Feature Test AUC | V4 Legit vs Mule Median |
|---|---:|---|---:|---|
| `inter_tx_median_sec` | < 0.65 (not in top 10) | `24.25s` vs `23.25s` | **0.8576** (`raw=0.1424`) | `30.0s` vs `9.5s` |
| `active_duration_hrs` | < 0.65 (not in top 10) | `0.1312h` vs `0.1331h` | **0.8573** (`raw=0.1427`) | `0.1308h` vs `0.0632h` |
| `log_amount_mean` | < 0.65 | `6.8691` vs `7.3987` | **0.8318** | `6.3238` vs `8.0046` |
| `median_amount` | 0.6712 | `1,037.47` vs `3,381.04` | **0.8253** | `467.60` vs `5,585.79` |
| `weighted_out_degree` / `total_sent` | 0.7091 | — | **0.8202** | — |
| `near_threshold_ratio` | < 0.65 | `0.0` vs `0.0769` | **0.8093** | `0.0` vs `0.2250` |

**Scientific Conclusion:** In `generator_v4`, individual timing (`inter_tx_median_sec`, `active_duration_hrs`) and monetary magnitude (`median_amount` ~12x ratio) distributions carry massive univariate signal (`AUC > 0.85` from a single feature alone). Multivariate tree/attention models stack multiple weakly correlated shortcuts into `0.99+` ROC-AUC. These synthetic numbers **must never be cited as expected production banking performance**.

---

## 4. Real-World Dataset Adapter Leakage Safeguards (`scripts/evaluate_public.py`)

- **ULB Credit Card Fraud (`data/creditcard.csv`):** Preserves `V1..V28`, `Amount`, `LogAmount`; splits chronologically on `Time` (`60% / 20% / 20%`). Remediated artificial star-graph synthesis (`"MERCHANT_POS"` -> unique per-row `"UNLINKED_POS_<idx>"`) so missing graph fields are never fabricated.
- **PaySim (`PS_20174392719_1491204439457_log.csv`):** Drops post-transaction balance columns (`oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest`) at load time. Not empirically executed because dataset is gated by Kaggle authentication (`BLOCKED`).
- **IBM AML (`HI/LI`):** Splits strictly by `Timestamp` (not random) because post-cutoff rows are concentrated laundering events (`BLOCKED` awaiting operator placement).
