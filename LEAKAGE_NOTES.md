# AEGIS Leakage & Sensitive-Attribute Register

This document records every leaky, post-hoc, or protected column across the four Kaggle datasets in `data/raw/` and how the pipeline handles each one.

---

## 1. PaySim (`data/raw/paysim/`)
| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `isFlaggedFraud` | Simulator rule flag (`amount > 200,000` transfer rule) directly coupled to the simulator's fraud logic. | **Dropped at load time** in `src/data_loaders/paysim.py`. |
| `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest` | Post-transaction balance fields reflect simulator accounting rules (e.g., fraud drains `oldbalanceOrg` to `newbalanceOrig == 0.0`, or leaves non-zero `orig_balance_mismatch` / `dest_balance_mismatch`). | Raw `newbalance*` are excluded from model features; derived `orig_balance_mismatch = oldbalanceOrg - amount - newbalanceOrig`, `dest_balance_mismatch = oldbalanceDest + amount - newbalanceDest`, and `full_drain_flag = (amount == oldbalanceOrg)` are included for benchmark parity. **Limitation:** PaySim is a simulation, so balance-derived features overstate real-world generalization. |
| `step` | Monotonic hourly step (`1..743`). | Used **only** for strict chronological `70/15/15` split (`chronological_split`); `hour_of_day = step % 24` only in features. |
| Rolling/pass-through features | Future transactions or future inbound receipts would leak future labels. | Computed strictly point-in-time (`cumsum - current` and `merge_asof(..., allow_exact_matches=False)`). |

## 2. Bank Account Fraud — BAF (`data/raw/baf/`)
| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `month` | Temporal index (`0..7`). | Used **only** for chronological split (`train <= 5`, `val == 6`, `test == 7`); excluded from model features. |
| `customer_age`, `income` | Protected / fairness-sensitive attributes. | **Retained** in features and evaluated explicitly via `evaluate_group_fairness` (`age<50` vs `age>=50` and income quartiles) so disparity is measured rather than hidden. |
| `Variant III` / `Variant V` extra columns | Variants III and V contain 34 columns (2 extra synthetic covariates) vs 32 in `Base`. | Loader aligns to the common 32-column schema (`BAF_COMMON_COLS`) so cross-variant shift evaluation is strictly comparable. |

## 3. IEEE-CIS Fraud Detection (`data/raw/ieee_cis/`)
| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `TransactionID` | Monotonically increasing surrogate ID correlated with time/order. | Used **only** to join `train_transaction.csv` + `train_identity.csv`; excluded from model features. |
| `TransactionDT` | Relative timestamp in seconds. | Used **only** for `70/15/15` chronological split and `tx_hour_of_day` / past-only deltas. |
| Entity graph (`card`, `addr`, `device`, `email`) | Building a full-dataset graph leaks future test fraud clusters into train node degrees/PageRank. | `fit_apply_ieee_entity_graph` builds the NetworkX graph **on `train_df` only**; unseen val/test entities receive `0.0`. |

## 4. IBM AML HI-Small & LI-Small (`data/raw/ibm_aml/`)
| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `HI-Small_Patterns.txt`, `LI-Small_Patterns.txt` | Ground-truth laundering typology tags (`FAN-OUT`, `FAN-IN`, `CYCLE`, `GATHER-SCATTER`, etc.) only exist for known laundering chains. | **Excluded from all model features**; used exclusively in post-hoc evaluation (`pattern_breakdown`). |
| `HI-Medium_*`, `LI-Medium_*`, `HI-Large_*`, `LI-Large_*` | Exceed 6 GB raw / 16 GB RAM budget. | Never downloaded or loaded. |
| Account graph node features (`build_ibm_aml_account_graph`) | Future transaction counts/amounts would leak future laundering bursts. | Node degree/volume features computed **strictly from `train_df` edges only**, with disjoint `train_mask` / `val_mask` / `test_mask`. |

## 5. General Pipeline Controls
- **Encoders & Scalers:** `TabularPreprocessor` fits medians, smoothed target encodings, frequency maps, and `RobustScaler` **on `train` only**.
- **Calibration & Cost Thresholding:** `IsotonicRegression` calibration and `select_threshold_by_cost` thresholds are fitted **on `val` only**; `test` is touched once for final reporting.
- **Automated Enforcement:** `tests/test_stage0_utils.py`, `tests/test_stage2_paysim.py`, and `tests/test_stage3_ieee_cis.py` assert chronological non-overlap and train-only graph/encoder behavior.
