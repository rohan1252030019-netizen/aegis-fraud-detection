# Model Card — AEGIS Fraud & Money-Mule Detection Suite (`v2.1.0`)

## Model Details
- **Models Trained:**
  - Tabular baselines & GBDTs: `LogisticRegression` (balanced), `LightGBM` (`metric="average_precision"`, `subsample_freq=1`, Optuna-tuned), `XGBoost` (CUDA `hist`), `CatBoost` (GPU on IEEE-CIS) with isotonic probability calibration.
  - Graph Neural Network: `LinkSageGatNet` (`SAGEConv` -> `GATConv` + residual skip + edge MLP classifier, PyTorch Geometric `2.8.1`, `bfloat16` mini-batch neighbor sampling on RTX 4050 CUDA over past-only edges).
  - Ensemble: Calibrated logistic meta-learner (`fit_calibrated_stacker`) combining tabular and link-level GNN scores.
- **Artifacts:** Versioned `.joblib` bundles and `.pt` PyG checkpoints under `models/<dataset>/`, tracked in MLflow (`mlruns/mlflow.db`).

## Intended Use
- **Primary Use:** Decision-support risk triage and SHAP explanation for fraud/AML analysts investigating account onboarding (BAF), rapid pass-through/cash-out (PaySim), e-commerce card fraud (IEEE-CIS), and money-laundering rings (IBM AML).
- **Out-of-Scope:** Fully automated account freezes or SAR filing without human analyst review; direct production deployment on UPI/NEFT/RTGS bank rails without domain recalibration.

## Training & Evaluation Data
- **BAF (`data/raw/baf/`):** The champion is trained on `Base` with a temporal split on `month` (`0..5` train, `6` val, `7` test; `eval_prevalence = 0.014746`). `Variants I–V` are held out for shift evaluation.
- **PaySim (`data/raw/paysim/`):** 6,362,620 rows; `isFlaggedFraud` dropped; headline `realtime` mode uses pre-decision features only (`oldbalanceOrg`, `oldbalanceDest`, `full_drain_flag`, `type`, `amount`, `step`-based velocity/pass-through) and excludes `newbalance*`; chronological `70/15/15` split on `step` (`eval_prevalence = 0.004196`).
- **IEEE-CIS (`data/raw/ieee_cis/`):** 590,540 joined train rows (`434` columns + train-only NetworkX entity graph); chronological `70/15/15` split on `TransactionDT` (`eval_prevalence = 0.034804`).
- **IBM AML `HI-Small` (`data/raw/ibm_aml/`):** Full `HI-Small` (`5,078,345` continuous chronological rows, no strided subsampling); chronological `70/15/15` split on `timestamp_sec` (`eval_prevalence = 0.002044`).

## Known Biases & Failure Modes
1. **Age False-Positive Disparity (BAF):** On `Base` `month == 7`, `age>=50` applicants had **`FPR = 5.16%`** (`0.0516`) vs **`1.46%`** (`0.0146`) for `age<50` (`3.5x` disparity).
2. **Covariate Shift:** BAF `xgboost` PR-AUC drops from `0.1984` (`Base`) to `0.0968` (`Variant III`/`IV`) under feature-distribution shift.
3. **PaySim Simulation Artifact:** Even in `realtime` mode (`newbalance*` excluded), `lightgbm` (`0.9980` PR-AUC) and `xgboost` (`0.9958` PR-AUC) exploit PaySim's synthetic full-drain rule (`amount == oldbalanceOrg`, SHAP `0.5180`), which overstates real-world accuracy.
4. **Domain Gap:** Public/synthetic benchmarks do not capture live domestic bank mule behaviors (UPI VPA clustering, SIM-swap carrier signals, or RTGS cutoffs).
5. **Single-Record `/score` History & Graph State vs Replay Mode:**
   - **Single-Record (`mode="realtime"`):** `POST /api/v1/ml/score` evaluates a stateless 1-row DataFrame without querying a live feature store. Responses include `feature_completeness` (`0.0`–`1.0`) and a `warning` whenever `< 1.0`. For `baf`, all features are row-level (`feature_completeness = 1.0`, `max_abs_diff = 0.000000`). For `paysim`, `ieee_cis`, and `ibm_aml`, history/graph features (`*_prior_*`, `*_hours_since_last_tx`, `graph_*`) default to single-row `0`/medians (`feature_completeness = 0.00`); on 200 stratified PaySim rows `realtime` still yields `max_abs_diff = 0.000000` (even on non-drain rows) because PaySim's synthetic `full_drain_flag` + balance columns dominate `orig_prior_*` (`SHAP +90.49` vs `+0.11`).
   - **Replay Mode (`mode="replay"` with `transaction_id`):** Looks up precomputed point-in-time test-split features from `cache/<dataset>/replay_test.parquet`. Measured on 200 stratified test-split rows per dataset (100 fraud + 100 non-fraud): `baf` (`max_diff=0.000000`), `ieee_cis` (`max_diff=0.000000`), `paysim` (`max_diff=0.000000`), `ibm_aml` (`max_diff=0.000000`), all with `feature_completeness = 1.00`.
6. **Batch CSV Scoring Limitations:** `POST /score-batch` enforces 50 MB / 500k-row limits and computes point-in-time history/graph features strictly from rows inside the uploaded file. **Batch scoring reproduces offline scores only when the file contains enough history** (or for row-level `baf`); otherwise scores are approximate and `feature_completeness` is `< 1.0` (e.g., on a contiguous 20,000-row test-split slice lacking the prior 85% history: `baf` `max_diff=0.000001`, `ieee_cis` `max_diff=0.790540 / mean=0.015957`, `paysim` `max_diff=1.000000 / mean=0.000300 / completeness=0.5046`, `ibm_aml` `max_diff=0.913038 / mean=0.026538 / completeness=0.7561`). High PSI drift (`>= 0.25`) also triggers an explicit unreliability warning.
7. **Case Investigation Workflow Scope:** Cases promoted from ML alerts (`POST /api/v1/ml/alerts/{event_id}/case`) or mule clusters (`POST /api/v1/ml/clusters/{cluster_id}/case`) carry public/synthetic benchmark scores and replay-mode labels; briefings and claim verification operate strictly over those stored benchmark artifacts and must not be used for real customer enforcement decisions.
