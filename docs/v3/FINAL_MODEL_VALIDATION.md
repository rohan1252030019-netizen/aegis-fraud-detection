# AEGIS v3 - Final Model Validation (H-06)

**Date:** 2026-12-18  
**Script:** `scripts/validate_models_v3.py`  
**Raw evidence:** `docs/v3/evidence/2026-12-18-model-validation-v3.json` (log: `docs/v3/evidence/logs-2026-12-18/model-validation-v3.log`)  
**Overall result:** `PASS_WITH_FINDINGS` - 13 tabular artifacts independently re-scored and reproduced; 0 hard label/ID leakage; 1 composite artifact (IBM AML `stacked_ensemble`) not independently recomputed; 3 PaySim findings recorded below.

## Scope and method

For every persisted tabular bundle in `models/<dataset>/*.joblib` the validator:

1. Loaded the artifact with `joblib`, recorded size and SHA-256.
2. Checked the stored feature list for label/row-id leakage (`fraud_bool`, `isFraud`, `is_laundering`, `TransactionID`, `replay_tx_id`, `pattern_type`).
3. Re-scored the full held-out `cache/<dataset>/replay_test.parquet` window from scratch
   with the artifact's own preprocessor and calibrated predictor
   (`src.models.tabular.predict_calibrated`), forcing XGBoost bundles to CPU as the
   production `FraudPredictor` does.
4. Recomputed PR-AUC, ROC-AUC, precision@1000, F1/precision/recall at the deployed
   threshold (including the production PaySim 0.05 threshold floor), Brier score and ECE,
   and compared them with `reports/<dataset>_metrics.json` and the metrics embedded in
   each artifact. Runtime recall@1%FPR is recorded as a test-only diagnostic only,
   because the reported value is measured at a validation-selected threshold that is
   not present in `cache/`.
5. Ran a serving-parity check: 16 sampled rows scored through the production
   `FraudPredictor.score(precomputed=True, explain=False)` path vs batch scoring.

Datasets are public/simulated research data (BAF, IEEE-CIS, IBM AML Simulated, PaySim).
No licensed or authorized bank customer data was used. This is reproducibility,
calibration, feature-hygiene and serving-parity validation - **not** independent
real-world model validation and **not** a banking-grade performance claim.

## Results (recommended threshold; public/simulated replay test window)

| Dataset | Model | Rows / Positives | PR-AUC | ROC-AUC | F1 | Precision@1000 | Brier | ECE | Serving parity max delta |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BAF | xgboost (best) | 96,843 / 1,428 | 0.1984 | 0.8954 | 0.2838 | 0.307 | 0.01290 | 0.00316 | 4.8e-07 |
| BAF | lightgbm | 96,843 / 1,428 | 0.1981 | 0.8958 | 0.2801 | 0.307 | 0.01292 | 0.00307 | 4.1e-07 |
| BAF | logistic_regression | 96,843 / 1,428 | 0.1715 | 0.8844 | 0.2510 | 0.277 | 0.01325 | 0.00416 | 4.6e-07 |
| IBM AML | lightgbm (best) | 764,739 / 1,563 | 0.3836 | 0.9747 | 0.4425 | 0.570 | 0.00154 | 0.00053 | 4.9e-07 |
| IBM AML | xgboost | 764,739 / 1,563 | 0.3293 | 0.9776 | 0.3785 | 0.465 | 0.00161 | 0.00070 | 4.2e-07 |
| IBM AML | logistic_regression | 764,739 / 1,563 | 0.0126 | 0.9163 | 0.0187 | 0.034 | 0.00202 | 0.00074 | 4.9e-07 |
| IEEE-CIS | lightgbm (best) | 88,581 / 3,083 | 0.5163 | 0.8977 | 0.4270 | 0.863 | 0.02231 | 0.00387 | 3.8e-07 |
| IEEE-CIS | xgboost | 88,581 / 3,083 | 0.4939 | 0.8910 | 0.4216 | 0.855 | 0.02287 | 0.00294 | 4.7e-07 |
| IEEE-CIS | catboost | 88,581 / 3,083 | 0.4671 | 0.9017 | 0.3842 | 0.805 | 0.02374 | 0.00267 | 3.9e-07 |
| IEEE-CIS | logistic_regression | 88,581 / 3,083 | 0.1223 | 0.7747 | 0.2194 | 0.144 | 0.03427 | 0.00532 | 4.9e-07 |
| PaySim | lightgbm (best) | 955,744 / 4,010 | 0.9980 | 0.9991 | 0.9989 | 1.000 | 1.35e-05 | 1.4e-05 | 0.0 |
| PaySim | xgboost | 955,744 / 4,010 | 0.9958 | 0.9979 | 0.9979 | 1.000 | 2.0e-05 | 2.0e-05 | 0.0 |
| PaySim | logistic_regression | 955,744 / 4,010 | 0.0555 | 0.8939 | 0.0000 | 0.246 | 0.00417 | 0.00370 | 5.0e-07 |

- **Reproducibility:** all 13 tabular models matched the post-hoc report metrics within
  tolerance (0 mismatches; 0 failed). Max serving-parity difference: **4.9e-07**.
- **Hard leakage:** 0 label/ID/replay-id feature hits.
- **Composite artifact:** IBM AML `stacked_ensemble` (and the separate GNN checkpoint)
  require a graph/OOF base-model pipeline; their metrics remain report-traceable only and
  are explicitly **NOT_RECOMPUTED** by this script.

## Findings (must be carried into release gate)

1. **PaySim near-perfect scores are not credible real-world evidence.** PR-AUC 0.998 is a
   property of the simulated PaySim mechanics (e.g., deterministic full-drain flag), not
   real fraud detection capability. Treat PaySim models as pipeline/parity fixtures only.
2. **PaySim legacy artifacts use balance-derived inputs.** All three PaySim bundles use
   `oldbalanceOrg` and `oldbalanceDest` as features, while `docs/evaluation` prose says
   balance columns are dropped as leak-prone. `src/features/paysim_features.py` treats
   these as pre-transaction causal inputs, but the documentation/feature-policy conflict
   and near-perfect metrics mean these artifacts should **not** be promoted to staging as
   production models without retraining and re-documentation.
3. **Stale embedded metadata in PaySim artifacts.** The `test_metrics` embedded in
   PaySim bundles (and `threshold=0.0` for LightGBM/XGBoost) predate the post-hoc 0.05
   threshold re-evaluation recorded in `reports/paysim_metrics.json:test_reevaluation`.
   Scoring with the production threshold floor reproduces the report, but embedded
   provenance fields are stale and should be regenerated if these artifacts are retained.
4. **No independent bank-data validation.** Calibration is well behaved on these replay
   windows (ECE <= 0.0053 for all tabular models) but has not been validated against
   licensed/authorized banking data, temporal out-of-bank cohorts, fairness audit on real
   populations, or independent model-risk review.

## Retraining decision

A deficiency is proven for the PaySim artifact feature policy and embedded metadata
(above); however retraining was **not** performed in this phase and remains a documented
release-gate action if PaySim is to be used beyond synthetic pipeline validation. BAF,
IBM AML and IEEE-CIS artifacts reproduce their published metrics and parity and did not
require retraining. No model was silently promoted or overwritten.
