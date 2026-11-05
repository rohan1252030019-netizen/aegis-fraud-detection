# AEGIS Synthetic Evaluation & Benchmark Report (Phase 2.1)

**Dataset label**: `SYNTHETIC_DETECTOR_ALIGNED_V2` — generated data only, not customer data  
**Evaluation date**: 2026-11-05 18:01:49 UTC  
**Generator**: `scripts/evaluate_pipeline.py`  
**Git commit**: `d1b8a935ec79150030284259449179f3cc59c626` (tracked files dirty: True)  
**Data SHA-256**: `77c74f6e96b07fcf1372f85e7e1f1f46985c7de4905beceb7258fd1812c7add3`  
**Seed**: `20260201`  
**Specification reference**: VIT FF No. 180 (Section 3 Performance Metrics) and Patent Claims 1-8

> **Status: synthetic benchmark, not independent validation.** Mule patterns are generated to match detector heuristics, so the comparison is circular. These numbers describe pipeline behaviour on generated data, not real-world fraud-detection performance. No production, regulatory or sub-100 ms claim is made. Legal/regulatory interpretation needs compliance/legal review.

---

## 1. Evaluation Protocol

| Property | Value |
| :--- | :--- |
| Dataset label | `SYNTHETIC_DETECTOR_ALIGNED_V2` |
| Split type | Three chronological windows, disjoint account namespaces |
| Train window | 2026-10-08T17:03:18.039370+00:00 to 2026-10-14T23:45:56.775528+00:00 |
| Validation window | 2026-10-15T16:49:38.106559+00:00 to 2026-10-21T23:48:42.283906+00:00 |
| Test window | 2026-10-29T17:28:38.681914+00:00 to 2026-11-04T23:11:15.246560+00:00 |
| Accounts per window | 900 (228 mules, 672 legitimate) |
| Test base rate | 25.33% |
| Transactions (train / validation / test) | 6352 / 6298 / 6327 |
| Bootstrap iterations | 1000 |
| Operating prevalence for threshold selection | 1.00% |
| Alert budget | 1.00% of accounts (10 per 1,000) |
| Cost matrix | C_fp = 1.0, C_fn = 25.0 (documented assumption; needs compliance/legal review) |
| precision@k | k = 228 (number of generated mules in test) |
| precision at alert budget | k = 9 |

The train window fits the comparison baselines. The validation window fits every
calibrator and selects every operating threshold. The test window is scored once
per method after the operating points are frozen. No account appears in more
than one window. The deployed AEGIS behavioural artifact is frozen; the report
also includes a train-window refit as a strict out-of-time diagnostic.

## 2. Methods Compared

1. **Siloed Threshold** — Pre-registered single-dimension AML rule: max ticket >= 9,500 or total volume >= 18,000. Not calibrated; its original threshold is kept.
2. **Plain Isolation Forest** — Unsupervised behavioural Isolation Forest fitted on the train window only (1177.5 ms fit, 0.1663 ms/account score).
3. **XGBoost** — Supervised gradient-boosted trees on behavioural features, fitted on train-window labels only (2423.4 ms fit). Reference upper bound, not deployable on unlabelled bank data.
4. **AEGIS Temporal** — Temporal velocity, burst, pass-through and structuring rules alone.
5. **AEGIS Behavioral (deployed B4)** — Hash-verified Isolation Forest artifact from the B4 provenance run, scored unchanged. Its training window overlaps the test window in wall time; see the strict refit row for an out-of-time comparison.
6. **AEGIS Behavioral (train-window refit)** — Evaluation-only Isolation Forest fitted in memory on the train window and never persisted. Strict out-of-time comparison.
7. **AEGIS Graph** — Graph topology rules alone (fan-in, fan-out, conduit, cycle, shared device).
8. **AEGIS Threat Memory** — Threat-memory similarity score alone; synthetic seed records only.
9. **AEGIS Fusion (deployed, raw threshold 40)** — Deployed weighted fusion with the legacy hand-set composite threshold 40/100. Kept as the before-calibration baseline.
10. **AEGIS Fusion (deployed, calibrated)** — Deployed weighted fusion, calibrated on validation, threshold selected on validation under the alert budget and cost matrix.
11. **AEGIS Fusion (train-window refit, calibrated)** — Same fusion formula with the evaluation-only train-window behavioural refit. Strict out-of-time diagnostic.

## 3. Test Results at the Cohort Prevalence (25.33% mules)

| Method | Threshold | Precision | Recall | F1 | PR-AUC | FPR | Alerts | precision@k | precision@budget | Tied at cutoff |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 1.0000 | 100.00% | 48.25% | 0.6509 | 1.0000 | 0.00% | 110 | 1.0000 | 1.0000 | 0.11% |
| **Plain Isolation Forest** | 0.0940 | 100.00% | 3.95% | 0.0759 | 0.9587 | 0.00% | 9 | 0.8816 | 1.0000 | 0.11% |
| **XGBoost** | 0.9984 | 100.00% | 3.95% | 0.0759 | 1.0000 | 0.00% | 9 | 1.0000 | 1.0000 | 18.56% |
| **AEGIS Temporal** | 65.0000 | 100.00% | 3.95% | 0.0759 | 1.0000 | 0.00% | 9 | 1.0000 | 1.0000 | 5.44% |
| **AEGIS Behavioral (deployed B4)** | 61.3000 | 85.71% | 2.63% | 0.0511 | 0.6124 | 0.15% | 7 | 0.5482 | 0.8889 | 0.44% |
| **AEGIS Behavioral (train-window refit)** | 61.4000 | 100.00% | 3.95% | 0.0759 | 0.7285 | 0.00% | 9 | 0.6184 | 1.0000 | 0.33% |
| **AEGIS Graph** | 70.0000 | 100.00% | 3.95% | 0.0759 | 0.4164 | 0.00% | 9 | 0.2500 | 1.0000 | 6.33% |
| **AEGIS Threat Memory** | 92.2140 | 100.00% | 3.95% | 0.0759 | 0.8133 | 0.00% | 9 | 0.7500 | 1.0000 | 12.67% |
| **AEGIS Fusion (deployed, raw threshold 40)** | 40.0000 | 100.00% | 62.72% | 0.7709 | 0.9647 | 0.00% | 143 | 0.8553 | 1.0000 | 0.44% |
| **AEGIS Fusion (deployed, calibrated)** | 58.7000 | 100.00% | 3.95% | 0.0759 | 0.9647 | 0.00% | 9 | 0.8553 | 1.0000 | 0.22% |
| **AEGIS Fusion (train-window refit, calibrated)** | 58.8200 | 100.00% | 3.95% | 0.0759 | 0.9860 | 0.00% | 9 | 0.9211 | 1.0000 | 0.11% |

The alert queue is ranked by the raw score and cut at the validation-selected
queue size. "Tied at cutoff" is the fraction of test accounts sharing the cutoff
score; a large tied block means the selection inside that block is arbitrary and
only the score band, not the individual account, is evidence. The operating
point itself was chosen on validation only.

The test cohort is 25.3% mules by construction, and the
1% budget selects only 9 of 900
accounts. Precision at this queue size is therefore a small-sample number: read it
with the Wilson interval and with the prevalence-adjusted rows below, not as a
deployment precision estimate.

### 95% Bootstrap Confidence Intervals

Percentile bootstrap over test accounts (1000 resamples, seed 20260201). The last two columns are Wilson score intervals on the reported TP/FP/FN counts; they are the reliable interval when the alert queue contains only a few accounts.

| Method | AP 95% CI | Precision 95% CI | Recall 95% CI | FPR 95% CI | PPV@1% 95% CI | Alerts/case@1% 95% CI | Precision Wilson 95% | Recall Wilson 95% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | [1.0000, 1.0000] | [100.0%, 100.0%] | [41.8%, 55.2%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [96.6%, 100.0%] | [41.8%, 54.7%] |
| **Plain Isolation Forest** | [0.9396, 0.9748] | [100.0%, 100.0%] | [1.5%, 6.9%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **XGBoost** | [1.0000, 1.0000] | [100.0%, 100.0%] | [1.5%, 6.8%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Temporal** | [1.0000, 1.0000] | [100.0%, 100.0%] | [1.7%, 6.7%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Behavioral (deployed B4)** | [0.5469, 0.6832] | [50.0%, 100.0%] | [0.9%, 4.8%] | [0.0%, 0.6%] | [3.0%, 100.0%] | [1.0000, 33.6198] | [48.7%, 97.4%] | [1.2%, 5.6%] |
| **AEGIS Behavioral (train-window refit)** | [0.6780, 0.7807] | [100.0%, 100.0%] | [1.7%, 6.8%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Graph** | [0.3669, 0.4672] | [100.0%, 100.0%] | [1.7%, 6.9%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Threat Memory** | [0.7706, 0.8533] | [100.0%, 100.0%] | [1.6%, 6.7%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Fusion (deployed, raw threshold 40)** | [0.9493, 0.9771] | [100.0%, 100.0%] | [56.3%, 68.7%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [97.4%, 100.0%] | [56.3%, 68.7%] |
| **AEGIS Fusion (deployed, calibrated)** | [0.9493, 0.9771] | [100.0%, 100.0%] | [1.4%, 6.5%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Fusion (train-window refit, calibrated)** | [0.9780, 0.9926] | [100.0%, 100.0%] | [1.7%, 6.6%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |

PR-AUC is reported at the cohort's own prevalence. The prevalence-adjusted
columns below re-weight the measured TPR/FPR analytically; they are extrapolations
and are labeled as such.

## 4. Prevalence-Adjusted Results (25%, 5%, 1%)

For each prevalence the table shows: PPV, alerts per true case, alerts per 1,000
accounts, and prevalence-adjusted PR-AUC. Recall does not depend on prevalence and
is in Section 3.

| Method | PPV@25% | Alerts/case@25% | Alerts/1k@25% | AP@25% | PPV@5% | Alerts/case@5% | Alerts/1k@5% | AP@5% | PPV@1% | Alerts/case@1% | Alerts/1k@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 100.00% | 1.0000 | 120.6250 | 1.0000 | 100.00% | 1.0000 | 24.1250 | 1.0000 | 100.00% | 1.0000 | 4.8250 | 1.0000 |
| **Plain Isolation Forest** | 100.00% | 1.0000 | 9.8750 | 0.9580 | 100.00% | 1.0000 | 1.9750 | 0.8196 | 100.00% | 1.0000 | 0.3950 | 0.6155 |
| **XGBoost** | 100.00% | 1.0000 | 9.8750 | 1.0000 | 100.00% | 1.0000 | 1.9750 | 1.0000 | 100.00% | 1.0000 | 0.3950 | 1.0000 |
| **AEGIS Temporal** | 100.00% | 1.0000 | 9.8750 | 1.0000 | 100.00% | 1.0000 | 1.9750 | 1.0000 | 100.00% | 1.0000 | 0.3950 | 1.0000 |
| **AEGIS Behavioral (deployed B4)** | 85.39% | 1.1711 | 7.7000 | 0.6098 | 47.99% | 2.0837 | 2.7400 | 0.3378 | 15.05% | 6.6464 | 1.7480 | 0.1212 |
| **AEGIS Behavioral (train-window refit)** | 100.00% | 1.0000 | 9.8750 | 0.7266 | 100.00% | 1.0000 | 1.9750 | 0.5420 | 100.00% | 1.0000 | 0.3950 | 0.3562 |
| **AEGIS Graph** | 100.00% | 1.0000 | 9.8750 | 0.4142 | 100.00% | 1.0000 | 1.9750 | 0.2821 | 100.00% | 1.0000 | 0.3950 | 0.2564 |
| **AEGIS Threat Memory** | 100.00% | 1.0000 | 9.8750 | 0.8125 | 100.00% | 1.0000 | 1.9750 | 0.7625 | 100.00% | 1.0000 | 0.3950 | 0.7525 |
| **AEGIS Fusion (deployed, raw threshold 40)** | 100.00% | 1.0000 | 156.8000 | 0.9641 | 100.00% | 1.0000 | 31.3600 | 0.8723 | 100.00% | 1.0000 | 6.2720 | 0.7894 |
| **AEGIS Fusion (deployed, calibrated)** | 100.00% | 1.0000 | 9.8750 | 0.9641 | 100.00% | 1.0000 | 1.9750 | 0.8723 | 100.00% | 1.0000 | 0.3950 | 0.7894 |
| **AEGIS Fusion (train-window refit, calibrated)** | 100.00% | 1.0000 | 9.8750 | 0.9858 | 100.00% | 1.0000 | 1.9750 | 0.9347 | 100.00% | 1.0000 | 0.3950 | 0.8481 |

## 5. Recall at Fixed FPR

Each threshold is selected on the validation window to meet the target FPR, then
applied once to the test window. The test FPR is shown in parentheses.

| Method | Recall@1% FPR | Recall@5% FPR | Recall@10% FPR | Recall@25% FPR |
| :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 100.00% (0.60% test FPR) | 100.00% (4.76% test FPR) | 100.00% (8.93% test FPR) | 100.00% (23.07% test FPR) |
| **Plain Isolation Forest** | 62.72% (0.89% test FPR) | 100.00% (5.36% test FPR) | 100.00% (9.82% test FPR) | 100.00% (28.42% test FPR) |
| **XGBoost** | 100.00% (0.74% test FPR) | 100.00% (4.17% test FPR) | 100.00% (4.17% test FPR) | 100.00% (26.34% test FPR) |
| **AEGIS Temporal** | 100.00% (0.00% test FPR) | 100.00% (0.00% test FPR) | 100.00% (0.00% test FPR) | 100.00% (0.00% test FPR) |
| **AEGIS Behavioral (deployed B4)** | 41.23% (1.34% test FPR) | 52.19% (5.95% test FPR) | 53.95% (10.57% test FPR) | 56.58% (28.12% test FPR) |
| **AEGIS Behavioral (train-window refit)** | 54.82% (0.74% test FPR) | 57.89% (5.65% test FPR) | 60.96% (10.42% test FPR) | 70.61% (28.42% test FPR) |
| **AEGIS Graph** | 25.00% (0.00% test FPR) | 25.00% (0.00% test FPR) | 25.00% (0.00% test FPR) | 25.00% (0.00% test FPR) |
| **AEGIS Threat Memory** | 75.00% (0.00% test FPR) | 75.00% (0.00% test FPR) | 75.00% (0.00% test FPR) | 75.00% (0.00% test FPR) |
| **AEGIS Fusion (deployed, raw threshold 40)** | 75.00% (1.04% test FPR) | 86.40% (4.91% test FPR) | 100.00% (9.52% test FPR) | 100.00% (27.23% test FPR) |
| **AEGIS Fusion (deployed, calibrated)** | 75.00% (1.04% test FPR) | 86.40% (4.91% test FPR) | 100.00% (9.52% test FPR) | 100.00% (27.23% test FPR) |
| **AEGIS Fusion (train-window refit, calibrated)** | 78.07% (0.30% test FPR) | 100.00% (5.80% test FPR) | 100.00% (10.86% test FPR) | 100.00% (28.12% test FPR) |

## 6. Paired Comparisons

Paired bootstrap over the same test accounts (2000 resamples). AP differences use the full ranking. McNemar is the exact two-sided test on the two frozen alert queues. The primary method's queue already contains only 9 accounts (the 1% budget), so a recall comparison against a method that alerts far more accounts is not a like-for-like comparison; both views are shown.

| Comparison | ΔAP | ΔAP 95% CI | ΔAP p | McNemar p |
| :--- | ---: | ---: | ---: | ---: |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Fusion (deployed, raw threshold 40)** | 0.0000 | [0.0000, 0.0000] | 1.0000 | 0.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Fusion (train-window refit, calibrated)** | -0.0213 | [-0.0324, -0.0131] | 0.0000 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **Plain Isolation Forest** | 0.0060 | [-0.0149, 0.0276] | 0.6050 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **XGBoost** | -0.0353 | [-0.0509, -0.0226] | 0.0000 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Graph** | 0.5483 | [0.5003, 0.5947] | 0.0000 | 1.0000 |

Recall on the frozen decisions. "Own queue" compares each method's own validation-selected queue (paired bootstrap over the reported decisions). "At matched k" cuts **both** rankings to the primary queue size of 9 accounts and is a descriptive point estimate, not a significance test.

| Method vs primary | ΔRecall own queue | 95% CI | p | Primary recall@k | Method recall@k | ΔRecall@k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **AEGIS Fusion (deployed, raw threshold 40)** | -0.5877 | [-0.6495, -0.5221] | 0.0000 | 3.95% | 3.95% | 0.0000 |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.0000 | [-0.0129, 0.0126] | 1.0000 | 3.95% | 3.95% | 0.0000 |
| **Plain Isolation Forest** | 0.0000 | [-0.0363, 0.0342] | 1.0000 | 3.95% | 3.95% | 0.0000 |
| **XGBoost** | 0.0000 | [-0.0374, 0.0354] | 1.0000 | 3.95% | 3.95% | 0.0000 |
| **AEGIS Graph** | 0.0000 | [-0.0356, 0.0357] | 1.0000 | 3.95% | 3.95% | 0.0000 |

## 7. Threshold Sensitivity (Primary AEGIS Fusion)

Thresholds are validation quantiles at the stated alert rates, plus the
validation-selected operating point. Metrics are measured on test only. Every
row uses `score >= threshold` semantics, so a row can alert more accounts than
the deployed queue: the queue is cut at the validation-selected top-k and breaks
ties deterministically. The selected row and the 1% row therefore share the same
threshold but not the same alert count.

| Threshold | Source alert rate | Test alert rate | Precision | Recall | FPR | PPV@1% | Alerts/1k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `59.600000` | 0.001 | 0.44% | 100.00% | 1.75% | 0.00% | 100.00% | 4.4440 |
| `59.400000` | 0.005 | 0.78% | 100.00% | 3.07% | 0.00% | 100.00% | 7.7780 |
| `58.700000` | 0.01 | 1.22% | 100.00% | 4.82% | 0.00% | 100.00% | 12.2220 |
| `57.900000` | 0.02 | 3.33% | 100.00% | 13.16% | 0.00% | 100.00% | 33.3330 |
| `57.100000` | 0.05 | 5.11% | 100.00% | 20.18% | 0.00% | 100.00% | 51.1110 |
| `49.800000` | 0.1 | 12.67% | 100.00% | 50.00% | 0.00% | 100.00% | 126.6670 |
| `58.700000` | selected | 1.22% | 100.00% | 4.82% | 0.00% | 100.00% | 12.2220 |

## 8. Ablation (Diagnostic)

The deployed formula is a fixed weighted sum with weights 0.25 temporal, 0.25
behavioral, 0.30 graph, 0.10 historical and 0.10 contextual; the contextual
score is currently always zero, so the deployed maximum is 90. The "minus"
variants renormalise the remaining weights and are **diagnostics, not the
deployed formula**.

| Variant | AP | Recall | FPR | PPV@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **AEGIS Fusion minus Graph (diagnostic)** | 1.0000 | 3.95% | 0.00% | 100.00% | 1.0000 |
| **AEGIS Fusion minus Behavioral (diagnostic)** | 0.8186 | 3.95% | 0.00% | 100.00% | 0.7528 |
| **AEGIS Fusion minus Temporal (diagnostic)** | 0.6312 | 3.95% | 0.00% | 100.00% | 0.5056 |
| **AEGIS Fusion minus Threat Memory (diagnostic)** | 0.8595 | 3.95% | 0.00% | 100.00% | 0.5505 |

**Best single signal selected on validation AP**: XGBoost
(validation AP = 1.0000, test AP = 1.0000).
Signals tied at the same validation AP: XGBoost, AEGIS Temporal.
The primary fusion test AP is 0.9647. The paired comparison table above
states whether the difference is distinguishable from zero. A tie on validation AP is
reported explicitly so a single name is not presented as a unique winner.

## 9. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator.
Stage keys come from `config/pipeline_stages.json`; an unknown stage aborts the
run. With a batch context, preprocessing is amortised across accounts and the
graph is built once per window.

| Pipeline Stage | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **1. Preprocessing & Data Quality** (`PREPROCESSING`) | `0.21` | `0.21` | `0.21` | `0.21` | 900 |
| **2. Temporal Velocity & Structuring Rules** (`TEMPORAL_ANALYSIS`) | `21.17` | `18.85` | `54.84` | `67.41` | 900 |
| **3. Transformer Sequence Inference** (`TRANSFORMER_INFERENCE`) | `0.05` | `0.04` | `0.11` | `0.14` | 900 |
| **4. Behavioral Outlier Detection (Isolation Forest)** (`BEHAVIORAL_ANALYSIS`) | `46.02` | `44.22` | `116.33` | `129.53` | 900 |
| **5. Graph Correlation & Cycle Analysis** (`GRAPH_CORRELATION`) | `0.30` | `0.24` | `0.81` | `1.20` | 900 |
| **6. SHAP Feature Attribution (TreeExplainer)** (`SHAP_EXPLANATION`) | `20.43` | `19.27` | `54.59` | `60.23` | 900 |
| **7. Rule-Based Evidence Verification** (`FORMAL_VERIFICATION`) | `0.10` | `0.07` | `0.28` | `0.44` | 900 |
| **8. Threat Memory Retrieval & Vector Search** (`THREAT_MEMORY`) | `0.20` | `0.18` | `0.57` | `0.75` | 900 |
| **9. Multi-Layer Evidence Fusion** (`EVIDENCE_FUSION`) | `0.15` | `0.13` | `0.37` | `0.55` | 900 |
| **10. Local Investigation Intelligence (Ollama)** (`OLLAMA_INVESTIGATION`) | `5.95` | `5.50` | `15.35` | `16.81` | 900 |
| **Total full pipeline (mean per account)** | **`99.86`** | **`99.14`** | **`220.08`** | **`270.09`** | **900** |

Batch context timings (milliseconds, one build per window):

| Window | Preprocessing | Graph build | Verification index | Accounts |
| :--- | ---: | ---: | ---: | ---: |
| Validation | `437.22` | `475.83` | `496.12` | 1661 |
| Test | `341.67` | `513.00` | `509.59` | 1661 |

`n/a` means the stage produced no samples in this run.

## 10. Calibration Details

| Method | Calibration | Selection | Validation Brier | Test Brier | Selected threshold | Validation alert rate |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | none | n/a | n/a | n/a | 1.000000 | 11.00% |
| **Plain Isolation Forest** | isotonic | isotonic | 0.0256 | 0.0253 | 0.094032 | 1.00% |
| **XGBoost** | platt | platt | 0.0000 | 0.0000 | 0.998410 | 1.00% |
| **AEGIS Temporal** | isotonic | isotonic | 0.0000 | 0.0000 | 65.000000 | 1.00% |
| **AEGIS Behavioral (deployed B4)** | isotonic | isotonic | 0.1191 | 0.1262 | 61.300000 | 0.78% |
| **AEGIS Behavioral (train-window refit)** | isotonic | isotonic | 0.1035 | 0.1029 | 61.400000 | 1.00% |
| **AEGIS Graph** | isotonic | isotonic | 0.1515 | 0.1515 | 70.000000 | 1.00% |
| **AEGIS Threat Memory** | platt | platt | 0.0584 | 0.0584 | 92.214000 | 1.00% |
| **AEGIS Fusion (deployed, raw threshold 40)** | none | n/a | n/a | n/a | 40.000000 | 16.11% |
| **AEGIS Fusion (deployed, calibrated)** | isotonic | isotonic | 0.0272 | 0.0281 | 58.700000 | 1.00% |
| **AEGIS Fusion (train-window refit, calibrated)** | isotonic | isotonic | 0.0187 | 0.0215 | 58.820000 | 1.00% |

## 11. Machine and Reproduction

| Property | Value |
| :--- | :--- |
| Platform | `Windows-11-10.0.26300-SP0` |
| Machine | `AMD64` |
| Processor | `Intel64 Family 6 Model 154 Stepping 3, GenuineIntel` |
| CPU count | 12 |
| Memory (GB) | 16.87 |
| Python | `3.13.14` |
| numpy | `2.5.1` |
| pandas | `3.0.3` |
| scikit-learn | `1.9.0` |
| xgboost | `3.4.1` |
| Runtime (s) | 552.78 |

Reproduce with:

```bash
python scripts/evaluate_pipeline.py --accounts 900 --mules 228 --seed 20260201 --end-time 2026-11-05T00:00:00+00:00
```

`seed` plus `--end-time` fully describes the synthetic cohort; the data SHA-256
above pins the exact transactions.

The JSON artifact is stored at `C:\Users\ADMIN\Documents\EDI PROJECT\aegis\docs\evaluation\phase2_1_artifact.json`. Regenerate this
report from the artifact with:

```bash
python scripts/render_evaluation.py --artifact C:\Users\ADMIN\Documents\EDI PROJECT\aegis\docs\evaluation\phase2_1_artifact.json
```

## 12. What Is Still Circular or Unresolved

- The generator emits mule patterns that match the detector's own rules (fan-in, fan-out, cycle, burst). This is a detector-aligned cohort, not an independent sample.
- The supervised XGBoost baseline is fitted on the generated labels and is an upper-bound reference, not a deployable comparator on unlabelled bank data.
- The graph rules count unique counterparties. Legitimate retail spending at a small merchant set can therefore trigger fan-out; the graph root-cause note quantifies this and the ablation shows its effect. The graph weight was not tuned on test.
- The deployed B4 behavioural artifact was created before this run but its synthetic training window overlaps the test window in wall time. The train-window refit row is the strict out-of-time diagnostic.
- Threat-memory matches come from synthetic seed records. A similarity match is not evidence of a real prior case.
- The transformer checkpoint remains unverified and its output is excluded from the fused score.
- Prevalence-adjusted PPV/AP at 5% and 1% are analytic extrapolations from measured TPR/FPR; they are not a re-labelled test set.
- No public dataset is loaded in this phase. Phase 2.1e adds the local-data loader and its leak warnings.

## 13. What This Run Shows

1. **Measurement is now train/validation/test separated.** Baselines are fitted on
   train, calibrators and thresholds on validation, and test is scored once.
2. **Prevalence is reported honestly.** Cohort metrics and analytic 25%/5%/1%
   PPV are shown side by side, with bootstrap intervals.
3. **The graph engine is not assumed to help.** It is evaluated alone and in
   ablations. Its weight is not tuned on the test window.
4. **The supervised baseline is an upper bound.** XGBoost sees the generated
   labels and is not a deployable comparator on unlabelled bank data.
5. **The cohort is circular.** Mule patterns are constructed to match detector
   rules. An independent labelled dataset has not been used, so no external
   validity is claimed.
6. **The transformer remains experimental.** Its checkpoint is unverified and its
   output is not used in the fused score.
