# Model Card — AEGIS Fraud & Money-Mule Detection Suite (`v2.1.0`)

## Model Details
- **Models Trained:**
  - Tabular baselines & GBDTs: `LogisticRegression` (balanced), `LightGBM`, `XGBoost` (CUDA `hist`), `CatBoost` (GPU on IEEE-CIS) with Optuna hyperparameter search and isotonic probability calibration.
  - Graph Neural Network: `HybridSageGatNet` (`SAGEConv` -> `GATConv` + residual skip, PyTorch Geometric `2.8.1`, mixed-precision mini-batch neighbor sampling on RTX 4050 CUDA).
  - Ensemble: Calibrated logistic meta-learner (`fit_calibrated_stacker`) combining tabular and GNN risk scores.
- **Artifacts:** Versioned `.joblib` bundles (including `TabularPreprocessor`, estimator, `IsotonicRegression` calibrator, cost-optimal threshold) and `.pt` PyG checkpoints under `models/<dataset>/`, tracked in MLflow (`mlruns/mlflow.db`).

## Intended Use
- **Primary Use:** Decision-support risk triage and SHAP explanation for fraud/AML analysts investigating account onboarding (BAF), rapid pass-through/cash-out (PaySim), e-commerce card fraud (IEEE-CIS), and money-laundering rings (IBM AML).
- **Out-of-Scope:** Fully automated account freezes or SAR filing without human analyst review; direct production deployment on UPI/NEFT/RTGS bank rails without domain recalibration.

## Training & Evaluation Data
- **BAF (`data/raw/baf/`):** 6M rows across `Base` + `Variants I–V`; temporal split on `month` (`0..5` train, `6` val, `7` test).
- **PaySim (`data/raw/paysim/`):** 6,362,620 rows; leaky `oldbalance*`, `newbalance*`, and `isFlaggedFraud` dropped; chronological `70/15/15` split on `step`.
- **IEEE-CIS (`data/raw/ieee_cis/`):** 590,540 joined train rows (`434` columns + train-only NetworkX entity graph); chronological `70/15/15` split on `TransactionDT`.
- **IBM AML Small (`data/raw/ibm_aml/`):** `HI-Small` + `LI-Small` (`2,500,000` time-stratified rows from `12,002,394` total, retaining 100% of laundering rows); chronological `70/15/15` split on `timestamp_sec`.

## Known Biases & Failure Modes
1. **Age False-Positive Disparity (BAF):** On `Base` `month == 7`, `age>=50` applicants had `FPR = 5.16%` vs `1.46%` for `age<50`.
2. **Covariate Shift:** BAF `xgboost` PR-AUC drops from `0.1984` (`Base`) to `0.0968` (`Variant III`/`IV`) under feature-distribution shift.
3. **Cold-Start Graph Blindness:** `gnn_sage_gat` scored `0.5000` ROC-AUC on unseen test accounts with zero prior edges in `edge_index_train`; inductive inference requires real-time `t <= now` neighborhood edges.
4. **Domain Gap:** Public/synthetic benchmarks do not capture live domestic bank mule behaviors (UPI VPA clustering, SIM-swap carrier signals, or RTGS cutoffs).
