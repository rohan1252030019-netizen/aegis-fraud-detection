# AEGIS Synthetic Evaluation & Benchmark Report

**Dataset label**: `SYNTHETIC_DETECTOR_ALIGNED` — generated data only, not customer data  
**Evaluation date**: 2026-11-04 20:17:07 UTC  
**Generator**: `scripts/evaluate_pipeline.py`  
**Specification reference**: VIT FF No. 180 (Section 3 Performance Metrics) and Patent Claims 1-8

> **Status: synthetic benchmark, not independent validation.** Mule patterns are generated to match detector heuristics, so the comparison is circular. These numbers describe pipeline behaviour on generated data, not real-world fraud-detection performance. No production, regulatory or sub-100 ms claim is made.

---

## 1. Evaluation Protocol

| Property | Value |
| :--- | :--- |
| Dataset label | `SYNTHETIC_DETECTOR_ALIGNED` |
| Split type | Time-based, disjoint account namespaces |
| Train window | 2026-10-15T16:03:39.485048+00:00 to 2026-10-21T20:17:07.372967+00:00 |
| Test window | 2026-10-29T14:28:35.610043+00:00 to 2026-11-04T20:17:07.372967+00:00 |
| Train accounts | 105 (25 generated mules) |
| Test accounts | 105 (25 generated mules) |
| Train transactions | 725 |
| Test transactions | 718 |
| Positive-class base rate (test) | 23.81% |
| Bootstrap iterations | 1000 |
| precision@k | k = 25 (number of generated mules in the test window) |

The earlier window is used only to fit the two comparison baselines. The
deployed AEGIS artifacts are frozen from the B4 provenance run and are never
fitted on either window. No account appears in both windows.

## 2. Methods Compared

1. **Siloed Threshold** — Single-dimension AML rule: transaction above 9,500 or total volume above 18,000.
2. **Plain Isolation Forest** — Unsupervised behavioural Isolation Forest (contamination 0.15), fitted only on the training window (954.3 ms fit).
3. **XGBoost** — Supervised gradient-boosted trees on behavioural features, fitted only on training-window labels (2131.3 ms fit). Reference upper bound, not deployable on unlabelled bank data.
4. **AEGIS Multi-Layer** — Temporal rules, verified behavioural Isolation Forest, graph topology, threat memory, SHAP attribution and weighted evidence fusion, plus the rule-based evidence verifier.

## 3. Comparative Results

Point estimates on the time-later test window:

| Method | Precision | Recall | F1 | PR-AUC | FPR | FNR | precision@25 | precision@10 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | `100.00%` | `52.00%` | `0.6842` | `1.0000` | `0.00%` | `48.00%` | `1.0000` | `1.0000` |
| **Plain Isolation Forest** | `100.00%` | `76.00%` | `0.8636` | `0.9908` | `0.00%` | `24.00%` | `0.9600` | `1.0000` |
| **XGBoost** | `100.00%` | `100.00%` | `1.0000` | `1.0000` | `0.00%` | `0.00%` | `1.0000` | `1.0000` |
| **AEGIS Multi-Layer** | `100.00%` | `64.00%` | `0.7805` | `0.9804` | `0.00%` | `36.00%` | `0.9200` | `1.0000` |

### 95% Bootstrap Confidence Intervals

Percentile bootstrap over test accounts (1000 resamples, seed 20260101):

| Method | Precision 95% CI | Recall 95% CI | F1 95% CI | PR-AUC 95% CI |
| :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | [1.0000, 1.0000] | [0.3157, 0.7200] | [0.4799, 0.8372] | [1.0000, 1.0000] |
| **Plain Isolation Forest** | [1.0000, 1.0000] | [0.5861, 0.9167] | [0.7391, 0.9565] | [0.9649, 1.0000] |
| **XGBoost** | [1.0000, 1.0000] | [1.0000, 1.0000] | [1.0000, 1.0000] | [1.0000, 1.0000] |
| **AEGIS Multi-Layer** | [1.0000, 1.0000] | [0.4399, 0.8261] | [0.6110, 0.9048] | [0.9353, 1.0000] |

PR-AUC is the area under the precision-recall curve and is the primary ranking
metric for this imbalanced cohort. F1 is computed at each method's stated
operating threshold.

### Confusion Matrices

#### Siloed Threshold
- **True Positives (TP)**: 13 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 12 / 25

#### Plain Isolation Forest
- **True Positives (TP)**: 19 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 6 / 25

#### XGBoost
- **True Positives (TP)**: 25 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 0 / 25

#### AEGIS Multi-Layer
- **True Positives (TP)**: 16 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 9 / 25

## 4. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator.
Stage keys come from `config/pipeline_stages.json`; an unknown stage aborts the
run. "Mean per-account latency" is the arithmetic mean, not a median.

| Pipeline Stage | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **1. Preprocessing & Data Quality** (`PREPROCESSING`) | `53.10` | `41.30` | `100.92` | `133.62` | 105 |
| **2. Temporal Velocity & Structuring Rules** (`TEMPORAL_ANALYSIS`) | `15.45` | `10.43` | `29.63` | `40.96` | 105 |
| **3. Transformer Sequence Inference** (`TRANSFORMER_INFERENCE`) | `0.04` | `0.03` | `0.08` | `0.12` | 105 |
| **4. Behavioral Outlier Detection (Isolation Forest)** (`BEHAVIORAL_ANALYSIS`) | `34.97` | `30.25` | `63.43` | `85.84` | 105 |
| **5. Graph Correlation & Cycle Analysis** (`GRAPH_CORRELATION`) | `98.98` | `84.28` | `192.35` | `243.88` | 105 |
| **6. SHAP Feature Attribution (TreeExplainer)** (`SHAP_EXPLANATION`) | `30.95` | `12.78` | `35.08` | `47.25` | 105 |
| **7. Rule-Based Evidence Verification** (`FORMAL_VERIFICATION`) | `65.15` | `49.02` | `147.61` | `245.98` | 105 |
| **8. Threat Memory Retrieval & Vector Search** (`THREAT_MEMORY`) | `0.18` | `0.14` | `0.33` | `0.44` | 105 |
| **9. Multi-Layer Evidence Fusion** (`EVIDENCE_FUSION`) | `0.13` | `0.09` | `0.24` | `0.33` | 105 |
| **10. Local Investigation Intelligence (Ollama)** (`OLLAMA_INVESTIGATION`) | `67.26` | `53.64` | `123.18` | `167.87` | 105 |
| **Total full pipeline (mean per account)** | **`370.21`** | **`326.56`** | **`669.29`** | **`768.77`** | **105** |

`n/a` means the stage produced no samples in this run.

## 5. What This Run Shows

1. **Ranking quality is reported honestly.** PR-AUC and precision@k are shown next to thresholded F1 so a high-recall/low-precision operating point cannot be hidden by a single aggregate.
2. **The supervised baseline is expected to be strong.** XGBoost sees the same generated ground-truth labels used to build the cohort, so it is an upper-bound reference, not a deployable comparison on unlabelled bank data.
3. **The cohort is circular.** Mule patterns are constructed to match the detector's rules. An independent labelled dataset has not been used, so no external validity is claimed.
4. **The transformer is experimental.** Its checkpoint remains unverified and its output is not used in the fused score.
5. **Verification is wired.** Dossier narratives now pass through the rule-based evidence verifier; ungrounded narratives are withheld and confidence is capped (B1).

## 6. Reproduction

```bash
python scripts/evaluate_pipeline.py
```

The command regenerates this file. Every table above is produced from the run;
no metric is handwritten.
