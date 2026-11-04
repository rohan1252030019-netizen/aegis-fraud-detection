# AEGIS Synthetic Evaluation & Benchmark Report

**Specification Reference**: VIT FF No. 180 (Section 3 Performance Metrics) & Patent Claims 1-8  
**Evaluation Date**: 2026-11-04 19:19:30 UTC  
**Evaluator**: `scripts/evaluate_pipeline.py` (synthetic, detector-aligned cohort)  

> **Status: synthetic benchmark, not independent validation.** Mule accounts are generated to match detector heuristics, so the comparison is circular. These numbers describe pipeline behaviour, not real-world fraud-detection performance.

---

## 1. Executive Summary

This report compares the **AEGIS multi-layer pipeline** with a **siloed threshold baseline** on a generated cohort.

The baseline flags single transactions above a fixed amount. AEGIS combines temporal rules, an Isolation Forest, graph topology, threat-memory similarity, SHAP attribution and a weighted fusion score.

The current operating point is **high recall / low precision**: AEGIS catches more synthetic mules, but also raises many false positives. It is not a production-ready detector.

Components exercised:
1. Data quality preprocessing
2. Temporal rules (the sequence transformer is experimental and not used in the fused score)
3. Behavioral Isolation Forest with SHAP attributions
4. Graph correlation (fan-in/fan-out/cycle detection)
5. Weighted evidence fusion
6. Rule-based evidence verification (ledger assertions, not theorem proving)
7. Threat memory over stored patterns (seed records are synthetic)

---

## 2. Quantitative Comparative Benchmark

Evaluated over a cohort of **105 accounts** (80 generated legitimate accounts and 25 generated mule accounts) encompassing **762 transactions**.

| Metric | Siloed Baseline | AEGIS Multi-Layer |
| :--- | ---: | ---: |
| **Precision** | `100.00%` | `24.05%` |
| **Recall (Sensitivity)** | `52.00%` | `76.00%` |
| **F1-Score** | `0.6842` | `0.3654` |
| **False Positive Rate (FPR)** | `0.00%` | `75.00%` |
| **False Negative Rate (FNR)** | `48.00%` | `24.00%` |
| **Accuracy** | `88.57%` | `37.14%` |

### Confusion Matrix Breakdown

#### Siloed Baseline
- **True Positives (TP)**: 13 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 12 / 25

#### AEGIS Framework
- **True Positives (TP)**: 19 / 25
- **False Positives (FP)**: 60 / 80
- **True Negatives (TN)**: 20 / 80
- **False Negatives (FN)**: 6 / 25

The baseline's zero false positives are an artefact of the generated cohort, not evidence of real-world baseline performance.

---

## 3. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator. Stage keys are derived from `config/pipeline_stages.json`, so the report cannot silently drop a stage. Percentiles over **105** investigated accounts:

| Pipeline Stage | Avg (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **1. Preprocessing & Data Quality** | `22.96` | `22.70` | `24.16` | `30.92` | `105` |
| **2. Temporal Velocity & Structuring Rules** | `5.44` | `5.35` | `6.31` | `6.68` | `105` |
| **3. Transformer Sequence Inference** | `6.26` | `6.22` | `7.07` | `7.74` | `105` |
| **4. Behavioral Outlier Detection (Isolation Forest)** | `13.70` | `13.12` | `14.52` | `15.05` | `105` |
| **5. Graph Correlation & Cycle Analysis** | `35.68` | `36.01` | `38.00` | `39.61` | `105` |
| **6. SHAP Feature Attribution (TreeExplainer)** | `5.25` | `4.58` | `5.24` | `5.82` | `105` |
| **7. Rule-Based Evidence Verification** | `2.49` | `2.29` | `3.90` | `4.04` | `105` |
| **8. Threat Memory Retrieval & Vector Search** | `0.06` | `0.06` | `0.09` | `0.10` | `105` |
| **9. Multi-Layer Evidence Fusion** | `0.05` | `0.05` | `0.07` | `0.08` | `105` |
| **10. Local Investigation Intelligence (Ollama)** | `19.69` | `0.01` | `0.01` | `0.02` | `105` |
| **Total full pipeline** | **`112.84`** | **`91.58`** | **`95.47`** | **`140.33`** | **105** |

`n/a` means the stage produced no samples for this run. No real-time or sub-100 ms claim is made.

---

## 4. What This Run Actually Shows

1. **Recall vs precision trade-off.** AEGIS catches more synthetic mules than the threshold baseline, but it also flags many legitimate accounts. The exact precision/FPR values are in the table above; they are not a production operating point.
2. **The benchmark is circular.** Mule patterns are constructed to match the detector's rules, which inflates recall. An independent labelled dataset has not been used.
3. **The transformer is experimental.** Its output is not used in the fused score and its checkpoint has no provenance metadata.
4. **Evidence verification is partial.** Explicit transaction/account citations can be checked, but narrative verification is not wired into the pipeline and no anti-hallucination rate has been measured.
