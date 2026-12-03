# AEGIS Production & Experimental Model Cards (`v2.0.0-rc.1`)

**Metrics Source:** Every table below is derived directly from machine-readable evaluation artifacts (`ml/models/intelligence_v2_benchmark.json`, `ml/models/cross_generator_and_fusion_report.json`, `ml/models/external_real_world_validation.json`, `ml/models/*_meta.json`, summarized in `docs/evaluation/RELEASE_METRICS_TABLES.md`).

> **Scope & Metric Definitions (Mandatory Disclosure):**
> - **Operating Threshold (`threshold`):** Validation-fitted operating point targeting `FPR <= 0.05` on the validation split (`ml/supervised/champion.py` via `select_threshold_for_fpr`) or validation F1/Youden calibration point for sequence/fusion baselines. Test accuracy, precision, recall, F1, confusion matrices, and **FP / 1k Legit** are evaluated strictly at this frozen threshold.
> - **`recall_at_p80` Definition:** `compute_full_metrics` (`ml/supervised/champion.py`) scans `np.unique(probs)` on the evaluated split and reports the maximum recall achieved where split precision `>= 0.80`. It is an oracle threshold-sweep upper bound on that split, not a frozen validation operating point.
> - **Calibration Scope:** Probability calibration (`Isotonic` on validation) reduces synthetic test ECE (`0.0270` persisted V4; `0.0002` ULB), but **calibration on synthetic generators does not guarantee calibrated probabilities on unseen banking production cohorts**. Live API dossiers emit `score_type="UNVALIDATED_RISK_INDEX"` unless recalibrated on institution-specific validation data.

---

## Model Card 1: Live Serving Supervised Champion (`random_forest_d12` — Synthetic V4 Artifact)

- **Serving Status:** **ACTIVE PRIMARY DETECTOR (`DEPLOYED / SERVING`)** in `apps/api/app/services/pipeline_orchestrator.py` and `ml/supervised/champion.py` (`ChampionDetector`).
- **Model Type:** `RandomForestClassifier` (`n_estimators=250`, `max_depth=12`, `min_samples_leaf=1`, `class_weight="balanced_subsample"`, `random_state=202609`) wrapped with validation-fitted **Isotonic** calibration (`operating threshold = 0.50`).
- **Persisted Artifact & Provenance:**
  - `ml/models/champion_model.joblib` — SHA-256 `da4b56148e4b7ff62ad8a9f5e045cfcf9a35d8133f0423afecbe9ce53223e9bc`
  - `ml/models/champion_model_meta.json` — SHA-256 `d6aadfd935bcf91fc5842d70ecc610b21b2790e97bb2469f0522c032fab5934b`
  - **Runtime Dependency Stamp:** `python==3.13.14`, `numpy==2.5.1`, `pandas==3.0.3`, `scikit_learn==1.9.0`, `xgboost==3.4.1`, `shap==0.52.0`, `joblib==1.5.3`, `torch==2.11.0+cu128` (`0` warnings and `0.0` prediction diff vs container `python:3.13.18` / `torch==2.11.0+cpu`).
- **Feature Contract:** `FEATURE_SCHEMA_VERSION = "2.0.0"`, schema digest `e08837b4247321c3`, 52 causal `FeatureExtractorV2` account features (`0.0` future-cutoff difference verified).
- **Performance (Strictly Partitioned by Cohort):**
  - **Persisted V4 Chronological Holdout (`n_test=150`, `dataset_name=synthetic_v4_chronological`):** `ROC-AUC = 0.9964`, `PR-AUC = 0.9793`, `Precision = 0.8108`, `Recall = 1.0000`, `F1 = 0.8955`, `ECE = 0.0270`, `Brier = 0.0216`, `Recall@P>=0.80 = 1.0000`, `CM = (TP=30, FP=7, TN=113, FN=0)` *(synthetic `V4` has wide univariate feature margins — see `docs/DATA_LEAKAGE_ASSESSMENT.md`)*.
  - **Multi-Seed `V4` Pooled (`3` seeds, `N=336`, `66` positives = `19.64%`, Majority Baseline `80.36%`):** `ROC-AUC = 0.9490 [0.9212, 0.9768]`, `PR-AUC = 0.8685 [0.8060, 0.9310]`, `Pooled Acc = 94.64%`, `FP / 1k Legit = 37.04`, `ECE = 0.0407`, `CM = (TP=58, FP=10, TN=260, FN=8)`.
  - **Multi-Seed `V3.1` Pooled (`3` seeds, `N=225`, `45` positives = `20.00%`, Majority Baseline `80.00%`):** `ROC-AUC = 0.9081 [0.8390, 0.9772]`, `PR-AUC = 0.7387 [0.5588, 0.9186]`, `Pooled Acc = 85.33%`, `FP / 1k Legit = 66.67`, `ECE = 0.0901`, `CM = (TP=24, FP=12, TN=168, FN=21)`.
- **Limitations & Out-of-Scope Uses:** Trained exclusively on synthetic account cohorts; exhibits downward cross-generator drop (`V4 -> V3.1`: `RF d12 ROC-AUC = 0.6785 +/- 0.1421`, `PR-AUC = 0.3259`, `XGBoost reg ROC-AUC = 0.5693 +/- 0.0369`), whereas `V3.1 -> V4` transfers well (`RF d8 ROC-AUC = 0.9325`). Cannot establish real banking fraud accuracy without licensed external money-mule corpora.

---

## Model Card 2: Dataset-Specific Real-World Benchmark (`sup_xgboost_reg` on ULB Credit Card Fraud)

- **Role:** **OFFLINE EXTERNAL BENCHMARK ONLY** (NOT the live AEGlS account-level serving model). Evaluates AEGIS supervised tabular modeling + missing-modality Evidence Fusion V2 on observed genuine transaction telemetry (`ml/models/external_real_world_validation.json`).
- **Dataset & License:** ULB Machine Learning Group Credit Card Fraud (`OpenML data_id=1597`, `data/creditcard.csv`, SHA-256 `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a`, `DbCL v1.0` / `ODbL v1.0`), chronological `60/20/20` split (`284,807` total rows, `492` frauds; test split `N=56,962`, `75` frauds = `0.1317%` prevalence, **Majority-Class Baseline Accuracy = `99.8683%`**).
- **Critical Boundary:** Prediction unit is **individual transaction** (`V1..V28` PCA + `Amount` + `LogAmount`) with **no account IDs, graph edges, or sequence chains** (`graph_and_sequence_applicable = false`). This does **NOT** validate graph/mule detection or temporal neural models.
- **Test Performance (Validation-Selected `sup_xgboost_reg`, `threshold=0.0013`):**
  - `ROC-AUC = 0.9788`, `PR-AUC = 0.7699`, `Precision = 0.0943`, `Recall = 0.8667`, `F1 = 0.1702`, `Acc = 98.89%` *(below `99.8683%` majority baseline at threshold `0.0013` tuned for high recall)*, **`FP / 1k Legit = 10.97`**, `ECE = 0.0002`, `Brier = 0.0004`, `Recall@P>=0.80 = 0.7733`, `CM = (TP=65, FP=624, TN=56263, FN=10)`.
  - Companion tree baseline `sup_random_forest_d8` reached `ROC=0.9686, PR=0.7820, FP/1k=22.03`; `sup_random_forest_d12` reached `ROC=0.9658, PR=0.7744, FP/1k=21.55`.
  - **`evidence_fusion_v2_no_graph` Comparison:** `ROC=0.9788, PR=0.7698, FP/1k=10.99, ECE=0.0002, CM=(TP=65, FP=625, TN=56262, FN=10)` — **performs identically/within noise to single-model `sup_xgboost_reg`** because graph/sequence evidence is unavailable; **no fusion superiority is claimed on ULB**.

---

## Model Card 3: Supporting Evidence Fusion (`EvidenceFusionV2`)

- **Role:** Combines Primary Supervised Champion (`primary_dominance_floor = 0.85`, `residual_alpha = 0.10`) with missing-evidence-aware states (`MISSING`, `UNAVAILABLE`, `LOW_CONFIDENCE`, `NEUTRAL`, `NEGATIVE`, `POSITIVE`) across Behavioral, Temporal, Graph Intelligence V2, and Threat Memory signals.
- **Empirical Behavior (`ml/models/cross_generator_and_fusion_report.json`):**
  - Normal `V4` (`1_normal`): `EvidenceFusionV2` reaches `ROC=0.9174, PR=0.8716` vs `primary_champion_alone` `ROC=0.8722, PR=0.8042`.
  - Missing graph (`2_missing_graph`) matches primary fallback cleanly without crashing; on ULB (`evidence_fusion_v2_no_graph`), produces parity (`PR=0.7698` vs `0.7699`).
  - **Adversarial Contradiction Caveat (`6_contradictory_evidence` on V4):** When multiple secondary feeds are simultaneously corrupted with high-confidence contradictions, `EvidenceFusionV2` degrades from `ROC=0.8722 -> 0.7632` (`PR=0.8042 -> 0.7433`), whereas legacy static fusion collapsed completely (`ROC=0.0296`). Operators can inspect `disagreement` / `missing_layers` in dossiers or bypass secondary weighting when upstream telemetry fails.

---

## Model Card 4: Supporting Unsupervised Behavioral Detector (`IsolationForest`)

- **Serving Status:** Supporting anomaly signal (`behavioral_isolation_forest`), NOT primary decision maker.
- **Artifact & Provenance:** `ml/models/isolation_forest.joblib` — SHA-256 `4f090ee9721c648cf246dc6a9f1c68f343049a13c9df3fb1f08128caa00064cc`, manifest `ml/models/isolation_forest_meta.json` (`6a360662b08179d70024adf6efc8eef5755e0b7f3d043ca25731da716431d04c`).
- **Training & Dependencies:** `scikit-learn IsolationForest` (`n_estimators=100`, `contamination=0.15`, `samples=209`, `synthetic_seed_v1`, 8 behavioral features), stamped with `scikit_learn==1.9.0`. Uncalibrated heuristic score (`ECE=0.2945` on V4 multi-seed). Verified bit-for-bit host vs container parity (`50.80`, diff `0.0`).

---

## Model Card 5: Graph Neural Networks (`GAT`, `GraphSAGE`, `GCN`) & Structural Rules (`GraphIntelligenceV2`)

- **Role:** Offline comparative research models (`ml/graph/gnn_model.py`, 60 epochs) + live structural topology rules (`GraphIntelligenceV2`, `len >= 3` rings excluding 2-node reciprocal loops).
- **Synthetic Benchmark (`V4` 3 seeds, `N=336`, Majority `80.36%`):**
  - `gnn_gat`: `ROC=0.9978 [0.9935, 1.0000]`, `PR=0.9926 [0.9781, 1.0000]`, `Pooled Acc=95.83%`, `FP/1k=48.15`, **`ECE=0.2349`**
  - `gnn_graphsage`: `ROC=0.9941`, `PR=0.9784`, **`ECE=0.2450`**; `gnn_gcn`: `ROC=0.9887`, `PR=0.9709`, **`ECE=0.2383`**
- **CALIBRATION & GENERALIZATION WARNING:** Raw GNN outputs are **severely uncalibrated (`ECE 0.23–0.25`)** and trained solely on synthetic topologies (`V4` / `V3.1`). Never expose raw GNN scores as calibrated fraud probabilities without validation post-hoc scaling and real bank graph corpora.

---

## Model Card 6: Temporal Sequence Models (`TemporalTransformer` V1 & V2 Sequence Baselines)

- **Persisted V1 Artifact (`ml/models/temporal_transformer.pt`):** SHA-256 `0d90243b67eafce51fc1dc9375a92699409c6b9674d644afc2e40f78207bd6e0`, manifest `525a205017986ae669273feca6e1d382a3a823528ef6d8a4d680aef104910255` (`torch==2.11.0+cu128` host training, `2.11.0+cpu` container inference parity = `31.0`, diff `0.0`).
- **Promotion Status:** **`NOT_PROMOTED` (`used_in_fused_score: false`, `AEGIS_ENABLE_TRANSFORMER_FUSION=false`)** — test metrics on `synthetic_bank_v3_1_grounded` (`n_test=64`): `ROC-AUC = 0.7131`, `PR-AUC = 0.4295` *(failed `min_pr_auc >= 0.50` gate)*, `ECE = 0.0730`, `CM = (TP=5, FP=13, TN=39, FN=7)`. Excluded from composite risk scoring.
- **V2 Sequence Research Findings (`ml/temporal/models_v2.py`):** On `V4` (3 seeds), lightweight `1D-TCN` (`temporal_tcn`) achieves `ROC=0.9689 [0.9566, 0.9811]`, `PR=0.9174 [0.8846, 0.9502]`, `ECE=0.0561` (`temporal_transformer_v2`: `ROC=0.9216`, `PR=0.8553`, `ECE=0.0843`); on `V3.1`, variance remains high (`PR=0.4865..0.5447`, `ECE=0.1251..0.2113`). Sequence models remain gated off production fusion pending multi-tx real bank corpora.
