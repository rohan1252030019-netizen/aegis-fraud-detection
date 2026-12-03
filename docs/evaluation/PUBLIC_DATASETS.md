# Public-Dataset Evaluation (Phase 2.2)

All datasets are read from local files under `data/`. Nothing is downloaded.
A missing file is reported as **not run**; it is never replaced by synthetic data.
Public splits are chronological transaction splits, not account-disjoint splits,
because account ids persist across time in these datasets.

Legal/regulatory use of any row below needs compliance/legal review. PaySim is
CC BY-SA 4.0 (**SA**: share-alike); Elliptic is CC BY-NC-ND 4.0 (**NC + ND**:
non-commercial, no derivatives); IBM AML data is CDLA-Sharing-1.0 (**SA**:
data-sharing terms). Every row needs legal review before any commercial or
bank-facing use. See `data/README.md` for the exact file list and caution flags.

## `ibm_aml_hi_small`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `HI-Small_Trans.csv`

## `ibm_aml_hi_medium`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `HI-Medium_Trans.csv`

## `ibm_aml_li_small`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `LI-Small_Trans.csv`

## `ibm_aml_li_medium`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `LI-Medium_Trans.csv`

## `paysim`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `PS_20174392719_1491204439457_log.csv`

## `elliptic`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv`

## `ieee_cis`

**Status:** `not run`

**Reason:** Expected local file(s) are absent. No download was attempted and no result is claimed.

Missing files: `train_transaction.csv`

## `creditcard_fraud`

**Status:** `run`

Transactions train/validation/test: 6000 / 2000 / 2000. Test accounts: 120 (13 positive, 10.83%).

| Method | PR-AUC (95% CI) | P@R50 (alerts; Wilson) | R@P90 (alerts; Wilson) | PPV@1% | Alerts |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Plain Isolation Forest** | 0.1291 [0.0673, 0.2705] | 7.00% (n=100; 3.4%-13.7%) | n/a | n/a | 0 |
| **XGBoost** | 0.1256 [0.0583, 0.2667] | 14.29% (n=49; 7.1%-26.7%) | 7.69% (n=1; 1.4%-33.3%) | n/a | 0 |
| **AEGIS Temporal** | 0.1083 [0.0583, 0.1667] | 15.56% (n=45; 7.7%-28.8%) | n/a | n/a | 0 |
| **AEGIS Behavioral (train-window refit)** | 0.1375 [0.0737, 0.2754] | 8.05% (n=87; 4.0%-15.7%) | n/a | n/a | 0 |
| **AEGIS Graph** | 0.1083 [0.0583, 0.1667] | 15.56% (n=45; 7.7%-28.8%) | n/a | n/a | 0 |
| **AEGIS Threat Memory** | 0.0982 [0.0583, 0.1520] | 10.14% (n=69; 5.0%-19.5%) | n/a | n/a | 0 |
| **AEGIS Fusion (deployed, calibrated)** | 0.0941 [0.0508, 0.1441] | 10.14% (n=69; 5.0%-19.5%) | n/a | n/a | 0 |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.1302 [0.0736, 0.2607] | 8.05% (n=87; 4.0%-15.7%) | n/a | n/a | 0 |
