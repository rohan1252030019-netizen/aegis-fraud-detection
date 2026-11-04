# AEGIS Synthetic Evaluation & Benchmark Report

> **Status: synthetic, detector-aligned benchmark — not independent validation.**
> The cohort is generated inside `scripts/evaluate_pipeline.py`, and mule accounts are constructed to match detector thresholds. These numbers show that the pipeline runs end to end and expose its precision/recall trade-off; they do not establish real-world fraud-detection performance.
>
> **Harness status:** the report generator currently crashes on a stage-name mismatch while computing per-layer latency. Classification metrics below were printed before that failure. Latency percentiles are therefore not reported here; the fix is tracked as B7 in the correctness sprint.

**Evaluation Date**: 2026-11-05 (latest reproducible local run)
**Evaluator**: `scripts/evaluate_pipeline.py` on the current machine

---

## 1. Executive Summary

This report measures the behaviour of the **AEGIS multi-layer pipeline** against a **siloed threshold baseline** on a generated cohort.

The baseline flags single-transaction amounts above a fixed threshold. AEGIS combines temporal rules, an Isolation Forest behavioral model, graph topology, threat-memory similarity, SHAP attribution and a weighted fusion score.

The current result is a **high-recall, low-precision** operating point: AEGIS catches more synthetic mule accounts than the baseline, but raises many more false positives. It is not a production-ready detector.

1. **Pre-processing data quality checks**
2. **Temporal rules** (the sequence transformer is experimental and does not contribute to the fused score)
3. **Behavioral Isolation Forest profiling** with SHAP attributions
4. **Graph correlation** (fan-in/fan-out/cycle detection)
5. **Weighted evidence fusion** ($R = w_T T + w_A A + w_G G + w_H H$)
6. **Rule-based evidence verification** (ledger assertions, not theorem proving)
7. **Threat memory** (cosine similarity over stored patterns; seeds are synthetic)

---

## 2. Quantitative Comparative Benchmark

Evaluated over a cohort of **105 accounts** (80 legitimate entities, 25 synthetic mule accounts) encompassing **762 transactions**.

| Metric | Siloed Baseline | AEGIS Multi-Layer |
| :--- | :--- | :--- |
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

The baseline's perfect precision is an artefact of the synthetic cohort: no legitimate account crosses the fixed threshold. It is not evidence of real-world baseline performance.

---

## 3. End-to-End Pipeline Latency

The harness reported an **average full-pipeline time of 73.89 ms per account** before crashing during report generation. Percentiles are withheld because the current code looks up the wrong stage name (`BEHAVIORAL_ANOMALY` instead of `BEHAVIORAL_ANALYSIS`), producing an empty latency array and an invalid p95.

No sub-100 ms or real-time claim is made. B7 will fix the stage mapping and report p50/p95/p99 from a reproducible run.

---

## 4. What This Run Actually Shows

1. **Higher recall, much lower precision.**
   The baseline caught 13 of 25 synthetic mules; AEGIS caught 19 of 25. AEGIS also flagged 60 of 80 legitimate accounts, so three out of four alerts are false positives on this cohort. Any operational deployment would need threshold tuning and analyst capacity planning first.

2. **The benchmark is circular.**
   Mule behaviour is generated to match the detector's heuristics, which inflates recall. An independent dataset with realistic label noise has not been used.

3. **Evidence verification is partial.**
   The verification engine checks explicit transaction/account citations against the ledger, but LLM narrative verification is not wired into the pipeline. No measured anti-hallucination rate exists. The earlier `100%` claim has been removed.

4. **The transformer is not part of the score.**
   The shipped checkpoint has no provenance metadata and is treated as experimental. B4 will either give it a documented training set and metadata or mark it explicitly unused.

---

## 5. Reproduction

```bash
python -m pytest -q
python scripts/evaluate_pipeline.py
```

The second command currently exits non-zero after printing the classification table. That failure is expected until B7 lands.
