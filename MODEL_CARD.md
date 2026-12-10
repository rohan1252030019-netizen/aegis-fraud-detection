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
- **BAF (`data/raw/baf/`):** 6M rows across `Base` + `Variants I–V`; temporal split on `month` (`0..5` train, `6` val, `7` test; `eval_prevalence = 0.014746`).
- **PaySim (`data/raw/paysim/`):** 6,362,620 rows; `isFlaggedFraud` dropped; derived balance-mismatch/drain features documented in `LEAKAGE_NOTES.md`; chronological `70/15/15` split on `step` (`eval_prevalence = 0.004196`).
- **IEEE-CIS (`data/raw/ieee_cis/`):** 590,540 joined train rows (`434` columns + train-only NetworkX entity graph); chronological `70/15/15` split on `TransactionDT` (`eval_prevalence = 0.034804`).
- **IBM AML `HI-Small` (`data/raw/ibm_aml/`):** Full `HI-Small` (`5,078,345` continuous chronological rows, no strided subsampling); chronological `70/15/15` split on `timestamp_sec` (`eval_prevalence = 0.002044`).

## Known Biases & Failure Modes
1. **Age False-Positive Disparity (BAF):** On `Base` `month == 7`, `age>=50` applicants had **`FPR = 5.16%`** (`0.0516`) vs **`1.46%`** (`0.0146`) for `age<50` (`3.5x` disparity).
2. **Covariate Shift:** BAF `xgboost` PR-AUC drops from `0.1984` (`Base`) to `0.0968` (`Variant III`/`IV`) under feature-distribution shift.
3. **PaySim Simulation Artifact:** `lightgbm` (`0.9953` PR-AUC) and `xgboost` (`0.9938` PR-AUC) exploit simulator balance-consistency artifacts (`orig_balance_mismatch`, `full_drain_flag`) that overstate real-world accuracy.
4. **Domain Gap:** Public/synthetic benchmarks do not capture live domestic bank mule behaviors (UPI VPA clustering, SIM-swap carrier signals, or RTGS cutoffs).
