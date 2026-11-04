# AEGIS Synthetic Evaluation & Benchmark Report

**Specification Reference**: VIT FF No. 180 (Section 3 Performance Metrics) & Patent Claims 1-8  
**Evaluation Date**: 2026-11-04 19:38:55 UTC  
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
| **Precision** | `100.00%` | `100.00%` |
| **Recall (Sensitivity)** | `52.00%` | `56.00%` |
| **F1-Score** | `0.6842` | `0.7179` |
| **False Positive Rate (FPR)** | `0.00%` | `0.00%` |
| **False Negative Rate (FNR)** | `48.00%` | `44.00%` |
| **Accuracy** | `88.57%` | `89.52%` |

### Confusion Matrix Breakdown

#### Siloed Baseline
- **True Positives (TP)**: 13 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 12 / 25

#### AEGIS Framework
- **True Positives (TP)**: 14 / 25
- **False Positives (FP)**: 0 / 80
- **True Negatives (TN)**: 80 / 80
- **False Negatives (FN)**: 11 / 25

The baseline's zero false positives are an artefact of the generated cohort, not evidence of real-world baseline performance.

---

## 3. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator. Stage keys are derived from `config/pipeline_stages.json`, so the report cannot silently drop a stage. Percentiles over **105** investigated accounts:

| Pipeline Stage | Avg (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **1. Preprocessing & Data Quality** | `45.13` | `39.76` | `90.48` | `99.08` | `105` |
| **2. Temporal Velocity & Structuring Rules** | `10.84` | `9.21` | `26.16` | `28.55` | `105` |
| **3. Transformer Sequence Inference** | `0.03` | `0.02` | `0.07` | `0.11` | `105` |
| **4. Behavioral Outlier Detection (Isolation Forest)** | `24.61` | `20.13` | `56.85` | `69.79` | `105` |
| **5. Graph Correlation & Cycle Analysis** | `70.47` | `64.27` | `135.46` | `162.21` | `105` |
| **6. SHAP Feature Attribution (TreeExplainer)** | `20.60` | `9.27` | `26.17` | `32.61` | `105` |
| **7. Rule-Based Evidence Verification** | `55.52` | `43.03` | `130.75` | `244.06` | `105` |
| **8. Threat Memory Retrieval & Vector Search** | `0.15` | `0.12` | `0.34` | `0.42` | `105` |
| **9. Multi-Layer Evidence Fusion** | `0.11` | `0.09` | `0.24` | `0.26` | `105` |
| **10. Local Investigation Intelligence (Ollama)** | `81.29` | `50.88` | `121.59` | `267.00` | `105` |
| **Total full pipeline** | **`311.32`** | **`278.78`** | **`479.06`** | **`598.62`** | **105** |

`n/a` means the stage produced no samples for this run. No real-time or sub-100 ms claim is made.

---

## 4. What This Run Actually Shows

1. **Recall vs precision trade-off.** AEGIS catches more synthetic mules than the threshold baseline, but it also flags many legitimate accounts. The exact precision/FPR values are in the table above; they are not a production operating point.
2. **The benchmark is circular.** Mule patterns are constructed to match the detector's rules, which inflates recall. An independent labelled dataset has not been used.
3. **The transformer is experimental.** Its output is not used in the fused score and its checkpoint has no provenance metadata.
4. **Evidence verification is partial.** Explicit transaction/account citations can be checked, but narrative verification is not wired into the pipeline and no anti-hallucination rate has been measured.
