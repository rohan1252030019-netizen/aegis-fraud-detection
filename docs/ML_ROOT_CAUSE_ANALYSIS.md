# AEGIS — ML Root-Cause Analysis of Previous Model Failures

**Date:** December 1, 2026  
**Scope:** Forensic audit of AEGIS V1 detection engines (`ml/behavioral/detector.py`, `ml/temporal/engine.py`, `ml/temporal/transformer.py`, `ml/graph/engine.py`, `ml/graph/engine_v2.py`, `ml/fusion/engine.py`, `ml/fusion/advanced.py`, `ml/evaluation/scientific_validation.py`, `scripts/evaluate_public.py`).

---

## 1. Executive Summary of Root Causes

Previous benchmarks reported severe underperformance across core AEGIS modules:
- `Temporal Transformer`: `ROC-AUC = 0.3894`, `PR-AUC = 0.1596`
- `Graph Engine (v1)`: `ROC-AUC = 0.4182`, `PR-AUC = 0.1875`
- `Evidence Fusion (v1)`: `ROC-AUC = 0.4485`, `PR-AUC = 0.1850` (and `0.4822` in the 3-seed fusion study)
- `Behavioral Isolation Forest`: `ROC-AUC = 0.5461`, `PR-AUC = 0.3333`

Controlled diagnostic execution against `generator_v3_1` (seed `20260101`, `force_archetype="structuring_no_topology"`) revealed **seven concrete code-level and protocol-level defects**—not merely dataset difficulty. In particular, **`ROC-AUC < 0.50` is not an inverted score bug that can be fixed by multiplying by `-1`; rather, it stems from legitimate hub false-positives, 2-node reciprocal refund cycles, threshold-range mismatches, collapsed neural logits, and fusion dilution.**

---

## 2. Diagnostic Evidence (Measured Per-Archetype Scores)

Executing V1 engines on synthetic cohort `generator_v3_1` (seed `20260101`, 120 legitimate + 30 mule accounts, held-out `structuring_no_topology` test archetype) yields:

### Population Mean Scores (0–100 Scale)

| Layer | Mule Mean Score | Legitimate Mean Score | Directionality | Root Defect |
|---|---:|---:|---|---|
| `temporal_only` | `36.83` | `29.50` | Weak positive | Hardcoded `$2k–$9.99k` misses `18k–60k` structuring; `legit_gig_worker` triggers burst rules. |
| `behavioral_only` (IF) | `44.45` | `38.17` | Weak positive | Unsupervised outlier detection flags high-volume `legit_payroll_hub` / `legit_rent_collector` as outliers; only 8 coarse features. |
| `graph_only` (`v1`) | **`48.00`** | **`59.04`** | **INVERTED BY RULE COLLISION** | **Legitimate accounts score +11.04 points HIGHER than mules!** |
| `aegis_full_fusion` | `43.40` | `43.28` | **COLLAPSED (~0.5 AUC)** | Heavy `0.30` Graph weight actively pulls legitimate scores up and non-topological mule scores down. |

### Archetype-Level Score Breakdown (`G_v1`, `G_v2`, `Temporal`)

| Account Archetype | Class | Graph V1 (`G_v1`) | Graph V2 (`G_v2`) | Temporal (`Temp`) | Diagnosis |
|---|---|---:|---:|---:|---|
| `legit_bill_splitter` | Legit | **100.0** | **70.0** | 34.5 | 2-node reciprocal refunds (`A -> B -> A`) trigger `CIRCULAR_FUND_ROUTING (+40)` & `CONDUIT (+55)`. |
| `legit_family_pool` | Legit | **100.0** | **70.0** | 39.5 | Same 2-node cycle bug + shared family device `+30`. |
| `legit_refund_loop` | Legit | **100.0** | **70.0** | 43.5 | Mutual peer refunds falsely classified as wash-trading cycles. |
| `legit_dormant_burst` | Legit | **65.0** | **65.0** | 33.5 | Dormant spend burst across merchants triggers `FAN_OUT (+35)` & `SHARED_DEVICE (+30)`. |
| `legit_shared_device` | Legit | **62.0** | 33.5 | 11.0 | Legitimate household device sharing triggers `+30`. |
| `legit_gig_worker` | Legit | **55.0** | 0.0 | **57.5** | Multiple gig clients + expense payouts trigger `CONDUIT (+55)` and `BURST (+35)`. |
| `legit_business_disburser` | Legit | 51.0 | 7.0 | 29.5 | Supplier payouts trigger `FAN_OUT (+35)`. |
| `legit_payroll_hub` | Legit | 51.0 | 3.5 | 34.0 | Salary disbursements trigger `FAN_OUT (+35)`. |
| `legit_merchant_hub` | Legit | 43.0 | 21.0 | 37.5 | Customer sales trigger `FAN_IN (+35)`. |
| `structuring_no_topology` | **Mule** | **29.0** | **16.0** | **21.0** | Low counterparty count avoids graph rules; `$18k–$60k` amounts bypass Temporal `$2k–$9.99k` rule! |
| `velocity_no_topology` | **Mule** | **20.0** | 51.0 | 40.0 | Repeated payouts to few beneficiaries miss unique-degree rules. |
| `fanout_dispersal` | **Mule** | 55.0 | **0.0** | 28.0 | 7-day dispersal falls outside `G_v2` 24h rolling cutoff (`G_v2 = 0.0`!). |
| `fanin_sweep` | **Mule** | 51.0 | **7.0** | 55.0 | Multi-day collection falls outside `G_v2` 24h window. |

---

## 3. Concrete Root Causes by Component

### Root Cause 1 — Graph Cycle Rule Misclassifies 2-Node Reciprocity as Laundering (`ml/graph/engine.py`)
- **Code Location:** `ml/graph/engine.py`, lines 287–288 (`_find_target_cycles`):
  ```python
  if neighbor == target and len(path) >= 2:
      found.append(list(path))
  ```
- **Mechanism:** `len(path) >= 2` treats a direct two-party edge `A -> B -> A` (bill split, merchant refund, family transfer) identically to a 3–5 hop laundering ring (`A -> B -> C -> D -> A`). This awards `+40` cycle points and combines with `in_deg >= 3 and out_deg >= 3` (`+55` conduit), giving `legit_bill_splitter`, `legit_family_pool`, and `legit_refund_loop` a saturated **100.0/100** risk score.
- **Why V2 (`ml/graph/engine_v2.py`) Only Partially Helped & Broke Other Mules:** `engine_v2.py` lines 269–276 copy-pasted cycles directly from `v1` without filtering 2-node cycles, while replacing 7-day fan-in/fan-out with strict 24h windows (`_c2_fan_in`, `_c2_fan_out`) that dropped multi-day `fanout_dispersal` to `0.0` and `fanin_sweep` to `7.0`.

### Root Cause 2 — Temporal Structuring Range Mismatch (`ml/temporal/engine.py`)
- **Code Location:** `ml/temporal/engine.py`, lines 98–99:
  ```python
  small_txs = acc_txs[(acc_txs["amount"] >= 2000) & (acc_txs["amount"] <= 9999)]
  ```
- **Mechanism:** Real and `generator_v3_1` structuring thresholds occur across multiple round internal review tiers (`20k, 25k, 40k, 50k, 60k` * `0.90–0.998`, i.e., `$18,000–$59,880`). Hardcoding `2000–9999` produces **0% sensitivity** to higher-tier structuring while firing false positives on routine consumer bills (`$2,500`) and business payments (`$8,000`). Furthermore, Temporal `RAPID_PASSTHROUGH` (`0.85 <= total_sent/total_recv <= 1.15`) fires on symmetric legitimate `bill_splitter` / `refund_loop` accounts without checking directional counterparty divergence (sender set vs receiver set).

### Root Cause 3 — Temporal Transformer Logit Collapse & Protocol Mismatch (`ml/temporal/transformer.py`)
- **Measured Evidence:** Live inspection of `TemporalTransformerEngine` predictions across 150 cohort accounts yielded `probabilities = [0.2224, 0.2644]`, `mean = 0.2378`, **`std = 0.0081`** (literally collapsed onto the dataset positive prior `70/320 = 0.2188`).
- **Four Compounding Bugs in `ml/temporal/transformer.py`:**
  1. **Unweighted Binary Cross-Entropy (Line 540):** `nn.BCEWithLogitsLoss()` without `pos_weight` on an imbalanced training split (`~21%` positive) pushes the classifier bias directly to negative log-odds.
  2. **Premature Early Stopping / Underfitting (Lines 548–575):** Full-batch optimization over `N=192` sequences performed only 1 gradient step per epoch, terminating at **`best_epoch = 3`** (`epochs_run = 9`). Three gradient updates left encoder weights near random initialization, making small-sample `N_test = 64` (12 positives) AUC (`0.3894`) pure variance around `0.50`.
  3. **Saturated Feature Clipping (Lines 391–397):** `min(1.0, amount / 10000.0)` clips every transfer `>= $10,000` (routine salaries, structuring transfers, rent, business inflows) to `1.0`, erasing magnitude differences between `$10,000` and `$180,000`.
  4. **Mean-Pooling Dilution (Lines 132–136):** Uniform average pooling across non-padded timesteps dilutes a 4-tx anomalous burst buried among 15 cover transactions.
- **Evaluation Protocol Non-Comparability:** `scripts/reproduce_transformer_training.py` trained/evaluated on a single seed (`2026`), random account-level split (`192/64/64`), without chronological separation or the `structuring_no_topology` holdout—making its `0.3894` ROC-AUC non-comparable with the 3-seed chronological benchmark in `ml/evaluation/scientific_validation.py`.

### Root Cause 4 — Evidence Fusion Dilution & Missing vs Zero Conflation (`ml/fusion/engine.py` & `pipeline_orchestrator.py`)
- **Code Location:** `apps/api/app/services/pipeline_orchestrator.py` line 415 and `ml/evaluation/scientific_validation.py` lines 127–133:
  ```python
  available_layers={"temporal": True, "behavioral": True, "graph": True, ...}
  ```
- **Mechanism:**
  1. `EvidenceFusionEngine` assigns the highest fixed weight (`0.30` raw -> `0.375` effective when `historical` and `contextual` are inactive) to the Graph engine. Because Graph V1 has an inverted signal (`59.04` legit vs `48.00` mule), weighting Graph at `37.5%` actively degrades `aegis_full_fusion` (`0.4485`) below `behavioral_only` (`0.5461`).
  2. For non-topological fraud archetypes (`structuring_no_topology`, `velocity_no_topology`), low/absent graph connectivity is passed as `available=True, score=0.0`—which mathematically pushes the weighted average down as strong negative evidence of innocence rather than neutral/uninformative topology.
  3. Supervised OOF stacking in `ml/fusion/advanced.py` only achieved `0.5652` ROC-AUC because it stacked **solely on the 3 weak rule/unsupervised outputs** `[t_rule, b_iforest, g_rule]`, instead of incorporating a calibrated supervised primary detector and Version-2 causal features.

### Root Cause 5 — Unsupervised Behavioral Detector & Coarse Feature Space (`ml/behavioral/detector.py`)
- **Code Location:** `ml/behavioral/detector.py` lines 36–45 (`BEHAVIORAL_FEATURES`):
  - Only 8 raw unscaled aggregates (`tx_count, avg_amount, amount_std, send_recv_ratio, unique_counterparties, tx_velocity_per_day, max_amount_ratio, weekend_tx_ratio`).
  - Unsupervised `IsolationForest` cannot distinguish **high-magnitude legitimate hubs** (`legit_payroll_hub` with `$160k` inflows, `legit_rent_collector`) from fraud—it flags any large/active account as an outlier while missing subtle near-threshold structuring (`amount_cv`, `near_threshold_ratio`, `reciprocity_ratio`, rolling window bursts).

### Root Cause 6 — Unscaled Synthetic Standard Deviations Reported as `0.0000` (Prior Docs)
- Root cause confirmed in documentation pass: `ml/models/scientific_validation_report.json` computed true non-zero multi-seed variance (`roc_auc_std = 0.0856, 0.0617, 0.0482`), whereas the earlier hand-written summary table hardcoded `± 0.0000`. Future experimental tables must be generated programmatically from JSON artifacts.

### Root Cause 7 — External Dataset Unit & Grouping Bugs (`scripts/evaluate_public.py`)
- **Code Location:** `scripts/evaluate_public.py` lines 358–432:
  1. `load_creditcard` (ULB Credit Card Fraud) synthesized artificial accounts via `CARD_{(idx % 2000):04d}`, merging unrelated legitimate and fraudulent transactions into arbitrary modulo buckets and dropping PCA features `V1..V28`.
  2. `load_ieee_cis` grouped all rows sharing `card1` (a card BIN/prefix, not a unique cardholder) and collapsed all receivers to `"MERCHANT_ONLINE"`.
  3. All loaders used unbounded `pd.read_csv(path)` before row sampling, risking OOM on 16 GB RAM laptops when loading multi-hundred-MB datasets (e.g., PaySim or IBM AML Medium).

---

## 4. Corrective Engineering Plan (Verified in Subsequent Phases)

1. **Feature Engineering V2 (`ml/features/extractor_v2.py`):** Causal (timestamp-bounded) 30+ feature extractor adding reciprocity separation, structuring proximity, rolling 1h/24h velocity/sums, inter-event CV, counterparty HHI, PageRank, clustering, and 3+-hop cycle counts.
2. **Graph Intelligence V2 (`ml/graph/engine_v2.py` + `ml/graph/gnn_model.py`):** Exclude 2-node reciprocal loops from laundering cycles; preserve multi-day structural sweeps while discounting high-reciprocity refund/split loops; add causal GraphSAGE baseline.
3. **Temporal Engine & Transformer V2:** Fix structuring detection across multi-tier limits; fix Transformer `pos_weight`, robust log-scaling, dual attention/max+mean pooling, mini-batch training + LR scheduler; benchmark fairly against GRU, 1D-TCN, and Aggregated Temporal XGBoost on the unified chronological split.
4. **Primary Supervised Detection Engine + Champion/Challenger:** Benchmark Logistic Regression, Random Forest, XGBoost, and HistGradientBoosting (LightGBM-equivalent) with class weighting and validation-tuned hyperparameters on Feature Schema V2.
5. **Evidence Fusion V2:** Missing-evidence-aware gating & Graph-assisted residual / calibrated champion preservation so weak or absent layers never dilute stronger predictions.
6. **Chunked Public Dataset Adapters:** Fix ULB Credit Card & IEEE-CIS prediction units and add streaming chunked ingestion.
