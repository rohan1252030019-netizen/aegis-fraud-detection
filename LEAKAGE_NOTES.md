# AEGIS Leakage & Sensitive-Attribute Register

This document records every leaky, post-hoc, or protected column across the four Kaggle datasets in `data/raw/` and how the pipeline handles each one.

---

## 1. PaySim (`data/raw/paysim/`)
**Point-in-Time Rule:** Any feature using post-transaction state (`newbalanceOrig`, `newbalanceDest`, `orig_balance_mismatch`, `dest_balance_mismatch`) is **excluded from `realtime` mode** because post-transaction balances are not available at transaction decision time.

| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `isFlaggedFraud` | Simulator rule flag (`amount > 200,000` transfer rule) directly coupled to the simulator's fraud logic. | **Dropped at load time** in `src/data_loaders/paysim.py` in all modes. |
| `newbalanceOrig`, `newbalanceDest`, `orig_balance_mismatch`, `dest_balance_mismatch` | Post-transaction balance state reflects simulator accounting rules (`oldbalanceOrg - amount - newbalanceOrig` and `oldbalanceDest + amount - newbalanceDest`), yielding artificial `0.995` PR-AUC / `1.0` Precision@1000. | **Excluded in `mode: realtime`** (headline). Available only in `mode: post_hoc_audit` (`reports/paysim_post_hoc_audit.json`), labeled as post-transaction / simulation-artifact. |
| `oldbalanceOrg`, `oldbalanceDest`, `full_drain_flag` | Pre-transaction account balances (`oldbalanceOrg`, `oldbalanceDest`) and `amount == oldbalanceOrg` (`full_drain_flag`) are known at decision time. | **Included in `mode: realtime`**, alongside `type`, `amount`, and `step`-based past-only velocity/pass-through features. |
| `step` | Monotonic hourly step (`1..743`). | Used **only** for strict chronological `70/15/15` split (`chronological_split`); `hour_of_day = step % 24` only in features. |
| Rolling/pass-through features | Future transactions or future inbound receipts would leak future labels. | Computed strictly point-in-time (`cumsum - current` and `merge_asof(..., allow_exact_matches=False)`). |

## 2. Bank Account Fraud — BAF (`data/raw/baf/` — 40 Features Audited)
- **All 40 features:** `income`, `name_email_similarity`, `prev_address_months_count`, `current_address_months_count`, `customer_age`, `days_since_request`, `intended_balcon_amount`, `zip_count_4w`, `velocity_6h`, `velocity_24h`, `velocity_4w`, `bank_branch_count_8w`, `date_of_birth_distinct_emails_4w`, `credit_risk_score`, `email_is_free`, `phone_home_valid`, `phone_mobile_valid`, `bank_months_count`, `has_other_cards`, `proposed_credit_limit`, `foreign_request`, `session_length_in_minutes`, `keep_alive_session`, `device_distinct_emails_8w`, `device_fraud_count`, `velocity_burst_6h_24h`, `velocity_burst_24h_4w`, `credit_to_income_ratio`, `address_stability_ratio`, `missing_prev_address_flag`, plus `__freq` and `__te` for `payment_type`, `employment_status`, `housing_status`, `source`, `device_os`.
- **Decision-Time Audit:** **Pass.** All 40 features are onboarding-application attributes available prior to approval (`device_fraud_count` and `velocity_*` are historical aggregates up to application time).

| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `month` | Temporal index (`0..7`). | Used **only** for chronological split (`train <= 5`, `val == 6`, `test == 7`); excluded from model features. |
| `customer_age`, `income` | Protected / fairness-sensitive attributes. | **Retained** in features and evaluated explicitly via `evaluate_group_fairness` (`age<50` vs `age>=50` and income quartiles) so disparity is measured rather than hidden. |
| `Variant III` vs `Variant IV` | `Variant III` has 34 columns (`32` common + `x1`, `x2`). | Loader aligns to `BAF_COMMON_COLS` (`32`). Rigorous diff on `month == 7` confirms `Variant III` and `Variant IV` are identical on all 32 common columns after sorting (`PRED MAX ABS DIFF = 0.0`). |

## 3. IEEE-CIS Fraud Detection (`data/raw/ieee_cis/` — 474 Features Audited)
- **Features:** `TransactionAmt`, `card1`, `card2`, `card3`, `card5`, `addr1`, `addr2`, `dist1`, `dist2`, `C1..C14`, `D1..D15`, `V1..V339`, `id_01..id_11`, `id_13..id_14`, `id_17..id_22`, `id_24..id_26`, `id_32`, engineered `tx_amt_log1p`, `tx_hour_of_day`, `card_prior_tx_count`, `card_hours_since_last_tx`, `card_amt_to_prior_mean`, `device_prior_tx_count`, `graph_card_degree`, `graph_card_pagerank`, `graph_card_comp_size`, `graph_card_betweenness`, `graph_device_degree`, `graph_addr_degree`, plus `__freq`/`__te` for `ProductCD`, `card4`, `card6`, `P_emaildomain`, `R_emaildomain`, `M1..M9`, `id_12`, `id_15`, `id_16`, `id_23`, `id_27..id_31`, `id_33..id_38`, `DeviceType`, `DeviceInfo`.
- **Decision-Time Audit:** **Pass.** Engineered velocity uses `cumsum - current`; NetworkX `graph_*` features are fitted on `train_df` only (`0.0` for unseen entities); `C*`/`D*`/`V*` are Vesta authorization-time signals (`isFraud` is post-authorization chargeback).

| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `TransactionID` | Monotonically increasing surrogate ID correlated with time/order. | Used **only** to join `train_transaction.csv` + `train_identity.csv`; excluded from model features. |
| `TransactionDT` | Relative timestamp in seconds. | Used **only** for `70/15/15` chronological split and `tx_hour_of_day` / past-only deltas. |
| Entity graph (`card`, `addr`, `device`, `email`) | Building a full-dataset graph leaks future test fraud clusters into train node degrees/PageRank. | `fit_apply_ieee_entity_graph` builds the NetworkX graph **on `train_df` only**; unseen val/test entities receive `0.0`. |

## 4. IBM AML `HI-Small` (`data/raw/ibm_aml/` — 21 Tabular + 8 Node Features Audited)
- **Tabular Features:** `amount_paid`, `amount_received`, `amount_paid_log1p`, `amount_recv_log1p`, `recv_to_paid_ratio`, `currency_mismatch_flag`, `hour_of_day`, `from_prior_tx_count`, `from_prior_amt_sum`, `from_hours_since_last_tx`, `from_amt_to_prior_mean`, `to_prior_in_count`, `to_prior_in_sum`, plus `__freq`/`__te` for `payment_format`, `payment_currency`, `receiving_currency`, `variant`.
- **Decision-Time Audit Flag:** `amount_received`, `amount_recv_log1p`, `recv_to_paid_ratio`, and `receiving_currency` are **beneficiary/settlement-side FX fields** (known at initiation only when FX is quoted upfront; otherwise post-settlement in cross-bank wires). Flagged as simulator-available instruction fields; all `from_prior_*` / `to_prior_*` and GNN `node_features` (`8` aggregate features) and message-passing graphs (`train` -> `train`, `val` -> `train`, `test` -> `train+val`) are strictly past-only.

| Column(s) | Risk / Mechanism | Action Taken |
| :--- | :--- | :--- |
| `HI-Small_Patterns.txt` | Ground-truth laundering typology tags (`FAN-OUT`, `FAN-IN`, `CYCLE`, `GATHER-SCATTER`, etc.) only exist for known laundering chains. | **Excluded from all model features**; used exclusively in post-hoc evaluation (`pattern_breakdown`). |
| `HI-Medium_*`, `LI-Medium_*`, `HI-Large_*`, `LI-Large_*` | Exceed 6 GB raw / 16 GB RAM budget. | Never downloaded or loaded. |
| Account graph node features (`build_ibm_aml_link_graph`) | Future transaction counts/amounts would leak future laundering bursts. | Node degree/volume features computed **strictly from `train_df` edges only**; message-passing graphs exclude future splits. |

## 5. General Pipeline Controls
- **Encoders & Scalers:** `TabularPreprocessor` fits medians, smoothed target encodings, frequency maps, and `RobustScaler` **on `train` only**.
- **Calibration & Cost Thresholding:** `IsotonicRegression` calibration and `select_threshold_by_cost` thresholds are fitted **on `val` only**; `test` is touched once for final reporting.
- **Automated Enforcement:** `tests/test_stage0_utils.py`, `tests/test_stage2_paysim.py`, and `tests/test_stage3_ieee_cis.py` assert chronological non-overlap and train-only graph/encoder behavior.
