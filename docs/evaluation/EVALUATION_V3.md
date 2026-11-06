# AEGIS Synthetic Evaluation & Benchmark Report (Phase 2.1)

**Dataset label**: `SYNTHETIC_BEHAVIOUR_DEFINED_V3` — generated data only, not customer data  
**Evaluation date**: 2026-11-05 18:55:34 UTC  
**Generator**: `v3` (run via `scripts/evaluate_pipeline.py`)  
**Git commit**: `dc154f5b4d2dc0f17bd9017833bc3b22672def62` (tracked files dirty: True)  
**Data SHA-256**: `d872ab7d908576a1a5afeb52a7f20d88275b765c6917ed170e240b871fe9946e`  
**Seed**: `20260201`  
**Specification reference**: VIT FF No. 180 (Section 3 Performance Metrics) and Patent Claims 1-8

> **Status: synthetic benchmark, not independent validation.** The generator
> defines mule archetypes by behaviour; V3.1 additionally removes the identifier
> and timing tells found in V3. The cohort is still generated, not a bank sample.
> These numbers describe pipeline behaviour on generated data, not real-world
> fraud-detection performance. No production, regulatory or sub-100 ms claim is
> made. Legal/regulatory interpretation needs compliance/legal review.

---

## 1. Evaluation Protocol

| Property | Value |
| :--- | :--- |
| Dataset label | `SYNTHETIC_BEHAVIOUR_DEFINED_V3` |
| Generator | `v3` |
| Unseen-typology holdout | `structuring_no_topology` (38 test accounts) |
| Split type | Three chronological windows, disjoint account namespaces |
| Train window | 2026-10-08T16:57:16.050269+00:00 to 2026-10-14T23:57:39.707846+00:00 |
| Validation window | 2026-10-15T17:03:15.402226+00:00 to 2026-10-21T23:59:25.447276+00:00 |
| Test window | 2026-10-29T16:50:08.492173+00:00 to 2026-11-04T23:58:47.338914+00:00 |
| Accounts per window | 900 (228 mules, 672 legitimate) |
| Test base rate | 25.33% |
| Transactions (train / validation / test) | 6299 / 6286 / 6483 |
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
2. **Plain Isolation Forest** — Unsupervised behavioural Isolation Forest fitted on the train window only (167.9 ms fit, 0.0108 ms/account score).
3. **XGBoost** — Supervised gradient-boosted trees on behavioural features, fitted on train-window labels only (184.1 ms fit). Reference upper bound, not deployable on unlabelled bank data.
4. **AEGIS Temporal** — Temporal velocity, burst, pass-through and structuring rules alone.
5. **AEGIS Behavioral (deployed B4)** — Hash-verified Isolation Forest artifact from the B4 provenance run, scored unchanged. Its training window overlaps the test window in wall time; see the strict refit row for an out-of-time comparison.
6. **AEGIS Behavioral (train-window refit)** — Evaluation-only Isolation Forest fitted in memory on the train window and never persisted. Strict out-of-time comparison.
7. **AEGIS Graph** — Graph topology rules alone (fan-in, fan-out, conduit, cycle, shared device).
8. **AEGIS Threat Memory** — Threat-memory similarity score alone; synthetic seed records only.
9. **AEGIS Fusion (deployed, raw threshold 40)** — Deployed weighted fusion with the legacy hand-set composite threshold 40/100. Kept as the before-calibration baseline.
10. **AEGIS Fusion (deployed, calibrated)** — Deployed weighted fusion, calibrated on validation, threshold selected on validation under the alert budget and cost matrix.
11. **AEGIS Fusion (train-window refit, calibrated)** — Same fusion formula with the evaluation-only train-window behavioural refit. Strict out-of-time diagnostic.

## 3. Headline Ranking Results (Test Scored Once)

PR-AUC is the headline. PR points are descriptive summaries of the test ranking,
not operating points selected on test. Every precision figure carries its alert
count and Wilson score interval. `P@R50` means precision when the ranking first
reaches 50% recall; `R@P90` means the highest recall among prefixes whose
precision is at least 90%.

| Method | PR-AUC (95% CI) | P@R50 (alerts; Wilson) | P@R80 (alerts; Wilson) | R@P90 (alerts; Wilson) | R@P95 (alerts; Wilson) | R@P99 (alerts; Wilson) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 0.7312 [0.6747, 0.7884] | 67.06% (n=170; [59.7%, 73.7%]) | 76.57% (n=239; [70.8%, 81.5%]) | 16.67% (n=38; [12.4%, 22.0%]) | 16.67% (n=38; [12.4%, 22.0%]) | 16.67% (n=38; [12.4%, 22.0%]) |
| **Plain Isolation Forest** | 0.7671 [0.7194, 0.8125] | 63.69% (n=179; [56.4%, 70.4%]) | 62.03% (n=295; [56.4%, 67.4%]) | 35.09% (n=88; [29.2%, 41.5%]) | 27.19% (n=65; [21.8%, 33.3%]) | 17.98% (n=41; [13.5%, 23.5%]) |
| **XGBoost** | 0.9999 [0.9996, 1.0000] | 100.00% (n=114; [96.7%, 100.0%]) | 100.00% (n=183; [97.9%, 100.0%]) | 100.00% (n=230; [98.3%, 100.0%]) | 100.00% (n=230; [98.3%, 100.0%]) | 100.00% (n=230; [98.3%, 100.0%]) |
| **AEGIS Temporal** | 0.8092 [0.7615, 0.8547] | 98.28% (n=116; [93.9%, 99.5%]) | 21.40% (n=855; [18.8%, 24.3%]) | 73.68% (n=170; [67.6%, 79.0%]) | 73.68% (n=170; [67.6%, 79.0%]) | 3.07% (n=7; [1.5%, 6.2%]) |
| **AEGIS Behavioral (deployed B4)** | 0.6585 [0.5986, 0.7163] | 65.90% (n=173; [58.6%, 72.5%]) | 58.28% (n=314; [52.8%, 63.6%]) | 20.18% (n=48; [15.5%, 25.9%]) | 20.18% (n=48; [15.5%, 25.9%]) | 12.72% (n=29; [9.0%, 17.7%]) |
| **AEGIS Behavioral (train-window refit)** | 0.5972 [0.5363, 0.6555] | 53.02% (n=215; [46.4%, 59.6%]) | 56.31% (n=325; [50.9%, 61.6%]) | 16.67% (n=42; [12.4%, 22.0%]) | 12.28% (n=29; [8.6%, 17.2%]) | 5.70% (n=13; [3.4%, 9.5%]) |
| **AEGIS Graph** | 0.4089 [0.3537, 0.4656] | 16.24% (n=702; [13.7%, 19.2%]) | 21.40% (n=855; [18.8%, 24.3%]) | 16.67% (n=38; [12.4%, 22.0%]) | 16.67% (n=38; [12.4%, 22.0%]) | 16.67% (n=38; [12.4%, 22.0%]) |
| **AEGIS Threat Memory** | 0.8463 [0.8055, 0.8821] | 100.00% (n=114; [96.7%, 100.0%]) | 72.05% (n=254; [66.2%, 77.2%]) | 74.12% (n=185; [68.1%, 79.4%]) | 68.42% (n=163; [62.1%, 74.1%]) | 66.67% (n=153; [60.3%, 72.5%]) |
| **AEGIS Fusion (deployed, raw threshold 40)** | 0.8285 [0.7885, 0.8646] | 100.00% (n=114; [96.7%, 100.0%]) | 41.40% (n=442; [36.9%, 46.0%]) | 62.72% (n=153; [56.3%, 68.7%]) | 60.53% (n=145; [54.1%, 66.6%]) | 56.58% (n=130; [50.1%, 62.9%]) |
| **AEGIS Fusion (deployed, calibrated)** | 0.8285 [0.7885, 0.8646] | 100.00% (n=114; [96.7%, 100.0%]) | 41.40% (n=442; [36.9%, 46.0%]) | 62.72% (n=153; [56.3%, 68.7%]) | 60.53% (n=145; [54.1%, 66.6%]) | 56.58% (n=130; [50.1%, 62.9%]) |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.8397 [0.8031, 0.8746] | 98.28% (n=116; [93.9%, 99.5%]) | 57.01% (n=321; [51.5%, 62.3%]) | 65.79% (n=161; [59.4%, 71.6%]) | 64.04% (n=150; [57.6%, 70.0%]) | 46.93% (n=108; [40.6%, 53.4%]) |

### Thresholded Alert Queue at the Validation-Selected Budget

The queue is the top-k ranked by raw score, where k comes from the validation
window only. "Tied at cutoff" is the fraction of test accounts sharing the cutoff
score; a large tied block means the selection inside that block is arbitrary and
only the score band, not the individual account, is evidence.

| Method | Threshold | Precision (alerts; Wilson) | Recall (Wilson) | F1 | PR-AUC | FPR | Alerts | precision@k | precision@budget | Tied at cutoff |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 1.0000 | 73.08% (208 alerts; [66.7%, 78.6%]) | 66.67% ([60.3%, 72.5%]) | 0.6972 | 0.7312 | 8.33% | 208 | 0.7544 | 1.0000 | 0.11% |
| **Plain Isolation Forest** | 0.1216 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.7671 | 0.00% | 9 | 0.6579 | 1.0000 | 0.22% |
| **XGBoost** | 0.9991 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.9999 | 0.00% | 9 | 0.9912 | 1.0000 | 6.22% |
| **AEGIS Temporal** | 80.0000 | 77.78% (9 alerts; [45.3%, 93.7%]) | 3.07% ([1.5%, 6.2%]) | 0.0591 | 0.8092 | 0.30% | 9 | 0.7368 | 0.7778 | 7.33% |
| **AEGIS Behavioral (deployed B4)** | 75.2000 | 100.00% (7 alerts; [64.6%, 100.0%]) | 3.07% ([1.5%, 6.2%]) | 0.0596 | 0.6585 | 0.00% | 7 | 0.7149 | 1.0000 | 0.44% |
| **AEGIS Behavioral (train-window refit)** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.5972 | 0.00% | 0 | 0.5044 | 1.0000 | 0.00% |
| **AEGIS Graph** | 85.0000 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.4089 | 0.00% | 9 | 0.4035 | 1.0000 | 4.22% |
| **AEGIS Threat Memory** | 94.0000 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.8463 | 0.00% | 9 | 0.7632 | 1.0000 | 1.00% |
| **AEGIS Fusion (deployed, raw threshold 40)** | 40.0000 | 98.55% (138 alerts; [94.9%, 99.6%]) | 59.65% ([53.2%, 65.8%]) | 0.7432 | 0.8285 | 0.30% | 138 | 0.7368 | 1.0000 | 0.11% |
| **AEGIS Fusion (deployed, calibrated)** | 65.5000 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.8285 | 0.00% | 9 | 0.7368 | 1.0000 | 0.11% |
| **AEGIS Fusion (train-window refit, calibrated)** | 63.1700 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.8397 | 0.00% | 9 | 0.6623 | 1.0000 | 0.11% |

The test cohort is 25.3% mules by construction, and the
1% budget selects only 9 of
900 accounts. Precision at this queue size is a small-sample
number; read it with the Wilson interval and with the prevalence-matched rows
below, not as a deployment precision estimate.

### 95% Bootstrap Confidence Intervals

Percentile bootstrap over test accounts (1000 resamples, seed 20260201). The last two columns are Wilson score intervals on the reported TP/FP/FN counts; they are the reliable interval when the alert queue contains only a few accounts.

| Method | AP 95% CI | Precision 95% CI | Recall 95% CI | FPR 95% CI | PPV@1% 95% CI | Alerts/case@1% 95% CI | Precision Wilson 95% | Recall Wilson 95% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | [0.6747, 0.7884] | [66.8%, 79.3%] | [60.5%, 72.9%] | [6.3%, 10.7%] | [5.8%, 9.9%] | [10.0851, 17.1557] | [66.7%, 78.6%] | [60.3%, 72.5%] |
| **Plain Isolation Forest** | [0.7194, 0.8125] | [100.0%, 100.0%] | [1.7%, 6.7%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **XGBoost** | [0.9996, 1.0000] | [100.0%, 100.0%] | [1.5%, 6.8%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Temporal** | [0.7615, 0.8547] | [50.0%, 100.0%] | [1.2%, 5.4%] | [0.0%, 0.7%] | [2.7%, 100.0%] | [1.0000, 37.2049] | [45.3%, 93.7%] | [1.5%, 6.2%] |
| **AEGIS Behavioral (deployed B4)** | [0.5986, 0.7163] | [100.0%, 100.0%] | [0.9%, 5.5%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [64.6%, 100.0%] | [1.5%, 6.2%] |
| **AEGIS Behavioral (train-window refit)** | [0.5363, 0.6555] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Graph** | [0.3537, 0.4656] | [100.0%, 100.0%] | [1.6%, 6.5%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Threat Memory** | [0.8055, 0.8821] | [100.0%, 100.0%] | [1.7%, 6.9%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Fusion (deployed, raw threshold 40)** | [0.7885, 0.8646] | [96.4%, 100.0%] | [53.2%, 66.0%] | [0.0%, 0.7%] | [44.6%, 100.0%] | [1.0000, 2.2422] | [94.9%, 99.6%] | [53.2%, 65.8%] |
| **AEGIS Fusion (deployed, calibrated)** | [0.7885, 0.8646] | [100.0%, 100.0%] | [1.7%, 6.7%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Fusion (train-window refit, calibrated)** | [0.8031, 0.8746] | [100.0%, 100.0%] | [1.7%, 6.7%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |

## 4. Held-Out Typology (Unseen Archetype)

The generator holds one behavioural archetype out of train and validation and
injects it only into test: **`structuring_no_topology`**.
No model, threshold or calibrator saw this archetype before the test scoring.
Recall is measured on each method's own frozen queue.

| Method | Seen-archetype recall | Unseen-archetype recall | Mean score, seen | Mean score, unseen |
| :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 60.00% (114/190) | 100.00% (38/38) | 1.3412 | 45.3739 |
| **Plain Isolation Forest** | 0.00% (0/190) | 23.68% (9/38) | 0.0103 | 0.1498 |
| **XGBoost** | 4.74% (9/190) | 0.00% (0/38) | 0.9840 | 0.9928 |
| **AEGIS Temporal** | 3.68% (7/190) | 0.00% (0/38) | 47.2895 | 0.0000 |
| **AEGIS Behavioral (deployed B4)** | 0.00% (0/190) | 18.42% (7/38) | 56.9500 | 74.7789 |
| **AEGIS Behavioral (train-window refit)** | 0.00% (0/190) | 0.00% (0/38) | 50.8447 | 81.9289 |
| **AEGIS Graph** | 4.74% (9/190) | 0.00% (0/38) | 42.7895 | 6.3158 |
| **AEGIS Threat Memory** | 4.74% (9/190) | 0.00% (0/38) | 66.6712 | 85.3372 |
| **AEGIS Fusion (deployed, raw threshold 40)** | 71.58% (136/190) | 0.00% (0/38) | 45.5558 | 29.1289 |
| **AEGIS Fusion (deployed, calibrated)** | 4.74% (9/190) | 0.00% (0/38) | 45.5558 | 29.1289 |
| **AEGIS Fusion (train-window refit, calibrated)** | 4.74% (9/190) | 0.00% (0/38) | 44.0383 | 30.9108 |

## 5. Prevalence-Matched Alert Budgets and Prevalence-Adjusted PPV

A prevalence-matched budget cuts the queue at the same fraction as the cohort
prevalence. At a 5% budget on a 5%-prevalence cohort a random ranker would fill
the queue with about one mule per twenty alerts. Values are
`precision / recall`; precision is followed by its alert count and Wilson interval.

| Method | 25% budget (P / R) | 5% budget (P / R) | 1% budget (P / R) |
| :--- | ---: | ---: | ---: |
| **Siloed Threshold** | 75.11% (225 alerts; [69.1%, 80.3%]) / 74.12% | 84.44% (45 alerts; [71.2%, 92.3%]) / 16.67% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **Plain Isolation Forest** | 66.67% (225 alerts; [60.3%, 72.5%]) / 65.79% | 97.78% (45 alerts; [88.4%, 99.6%]) / 19.30% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **XGBoost** | 100.00% (225 alerts; [98.3%, 100.0%]) / 98.68% | 100.00% (45 alerts; [92.1%, 100.0%]) / 19.74% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Temporal** | 74.67% (225 alerts; [68.6%, 79.9%]) / 73.68% | 95.56% (45 alerts; [85.2%, 98.8%]) / 18.86% | 77.78% (9 alerts; [45.3%, 93.7%]) / 3.07% |
| **AEGIS Behavioral (deployed B4)** | 71.56% (225 alerts; [65.3%, 77.1%]) / 70.61% | 97.78% (45 alerts; [88.4%, 99.6%]) / 19.30% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Behavioral (train-window refit)** | 51.11% (225 alerts; [44.6%, 57.6%]) / 50.44% | 84.44% (45 alerts; [71.2%, 92.3%]) / 16.67% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Graph** | 40.89% (225 alerts; [34.7%, 47.4%]) / 40.35% | 84.44% (45 alerts; [71.2%, 92.3%]) / 16.67% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Threat Memory** | 77.33% (225 alerts; [71.4%, 82.3%]) / 76.32% | 100.00% (45 alerts; [92.1%, 100.0%]) / 19.74% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Fusion (deployed, raw threshold 40)** | 74.67% (225 alerts; [68.6%, 79.9%]) / 73.68% | 100.00% (45 alerts; [92.1%, 100.0%]) / 19.74% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Fusion (deployed, calibrated)** | 74.67% (225 alerts; [68.6%, 79.9%]) / 73.68% | 100.00% (45 alerts; [92.1%, 100.0%]) / 19.74% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Fusion (train-window refit, calibrated)** | 67.11% (225 alerts; [60.7%, 72.9%]) / 66.23% | 100.00% (45 alerts; [92.1%, 100.0%]) / 19.74% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |

For each prevalence the table below shows: PPV, alerts per true case, alerts per
1,000 accounts, and prevalence-adjusted PR-AUC. Recall does not depend on
prevalence and is in Section 3.

| Method | PPV@25% | Alerts/case@25% | Alerts/1k@25% | AP@25% | PPV@5% | Alerts/case@5% | Alerts/1k@5% | AP@5% | PPV@1% | Alerts/case@1% | Alerts/1k@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 72.74% | 1.3748 | 229.1500 | 0.7281 | 29.64% | 3.3739 | 112.4700 | 0.3862 | 7.48% | 13.3694 | 89.1340 | 0.2221 |
| **Plain Isolation Forest** | 100.00% | 1.0000 | 9.8750 | 0.7644 | 100.00% | 1.0000 | 1.9750 | 0.4628 | 100.00% | 1.0000 | 0.3950 | 0.2884 |
| **XGBoost** | 100.00% | 1.0000 | 9.8750 | 0.9999 | 100.00% | 1.0000 | 1.9750 | 0.9993 | 100.00% | 1.0000 | 0.3950 | 0.9970 |
| **AEGIS Temporal** | 77.33% | 1.2932 | 9.9250 | 0.8081 | 35.01% | 2.8567 | 4.3850 | 0.6818 | 9.37% | 10.6743 | 3.2770 | 0.4699 |
| **AEGIS Behavioral (deployed B4)** | 100.00% | 1.0000 | 7.6750 | 0.6554 | 100.00% | 1.0000 | 1.5350 | 0.3479 | 100.00% | 1.0000 | 0.3070 | 0.2039 |
| **AEGIS Behavioral (train-window refit)** | n/a | n/a | 0.0000 | 0.5935 | n/a | n/a | 0.0000 | 0.2614 | n/a | n/a | 0.0000 | 0.1230 |
| **AEGIS Graph** | 100.00% | 1.0000 | 9.8750 | 0.4060 | 100.00% | 1.0000 | 1.9750 | 0.2198 | 100.00% | 1.0000 | 0.3950 | 0.1776 |
| **AEGIS Threat Memory** | 100.00% | 1.0000 | 9.8750 | 0.8454 | 100.00% | 1.0000 | 1.9750 | 0.7545 | 100.00% | 1.0000 | 0.3950 | 0.6975 |
| **AEGIS Fusion (deployed, raw threshold 40)** | 98.51% | 1.0151 | 151.3750 | 0.8271 | 91.28% | 1.0956 | 32.6750 | 0.6867 | 66.76% | 1.4979 | 8.9350 | 0.6078 |
| **AEGIS Fusion (deployed, calibrated)** | 100.00% | 1.0000 | 9.8750 | 0.8271 | 100.00% | 1.0000 | 1.9750 | 0.6867 | 100.00% | 1.0000 | 0.3950 | 0.6078 |
| **AEGIS Fusion (train-window refit, calibrated)** | 100.00% | 1.0000 | 9.8750 | 0.8382 | 100.00% | 1.0000 | 1.9750 | 0.6905 | 100.00% | 1.0000 | 0.3950 | 0.5909 |

## 6. Recall at Fixed FPR

Each threshold is selected on the validation window to meet the target FPR, then
applied once to the test window. The test FPR is shown in parentheses.

| Method | Recall@1% FPR | Recall@5% FPR | Recall@10% FPR | Recall@25% FPR |
| :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 16.67% (2.38% test FPR) | 16.67% (5.06% test FPR) | 98.25% (9.08% test FPR) | 100.00% (27.53% test FPR) |
| **Plain Isolation Forest** | 32.46% (1.04% test FPR) | 40.79% (6.25% test FPR) | 65.35% (9.67% test FPR) | 91.67% (22.92% test FPR) |
| **XGBoost** | 100.00% (0.45% test FPR) | 100.00% (5.36% test FPR) | 100.00% (9.38% test FPR) | 100.00% (24.85% test FPR) |
| **AEGIS Temporal** | 73.68% (0.30% test FPR) | 73.68% (0.30% test FPR) | 77.63% (9.23% test FPR) | 77.63% (9.23% test FPR) |
| **AEGIS Behavioral (deployed B4)** | 20.61% (0.89% test FPR) | 25.44% (4.46% test FPR) | 71.05% (9.67% test FPR) | 82.89% (26.79% test FPR) |
| **AEGIS Behavioral (train-window refit)** | 16.67% (1.79% test FPR) | 16.67% (5.80% test FPR) | 44.30% (9.67% test FPR) | 83.33% (25.00% test FPR) |
| **AEGIS Graph** | 16.67% (0.00% test FPR) | 16.67% (0.00% test FPR) | 16.67% (0.00% test FPR) | 40.35% (14.43% test FPR) |
| **AEGIS Threat Memory** | 66.67% (0.45% test FPR) | 69.30% (1.93% test FPR) | 76.32% (7.59% test FPR) | 83.33% (24.70% test FPR) |
| **AEGIS Fusion (deployed, raw threshold 40)** | 62.72% (2.08% test FPR) | 70.18% (5.80% test FPR) | 73.68% (11.46% test FPR) | 73.68% (26.19% test FPR) |
| **AEGIS Fusion (deployed, calibrated)** | 62.72% (2.08% test FPR) | 70.18% (5.80% test FPR) | 73.68% (11.46% test FPR) | 73.68% (26.19% test FPR) |
| **AEGIS Fusion (train-window refit, calibrated)** | 65.79% (1.64% test FPR) | 66.23% (7.14% test FPR) | 66.23% (11.61% test FPR) | 86.84% (26.19% test FPR) |

## 7. Paired Comparisons

Paired bootstrap over the same test accounts (2000 resamples). AP differences use the full ranking. McNemar is the exact two-sided test on the two frozen alert queues. The primary method's queue already contains only 9 accounts (the 1% budget), so a recall comparison against a method that alerts far more accounts is not a like-for-like comparison; both views are shown.

| Comparison | ΔAP | ΔAP 95% CI | ΔAP p | McNemar p |
| :--- | ---: | ---: | ---: | ---: |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Fusion (deployed, raw threshold 40)** | 0.0000 | [0.0000, 0.0000] | 1.0000 | 0.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Fusion (train-window refit, calibrated)** | -0.0112 | [-0.0237, 0.0010] | 0.0730 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **Plain Isolation Forest** | 0.0614 | [-0.0074, 0.1338] | 0.0820 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **XGBoost** | -0.1713 | [-0.2113, -0.1349] | 0.0000 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Graph** | 0.4196 | [0.3750, 0.4640] | 0.0000 | 1.0000 |

Recall on the frozen decisions. "Own queue" compares each method's own validation-selected queue (paired bootstrap over the reported decisions). "At matched k" cuts **both** rankings to the primary queue size of 9 accounts and is a descriptive point estimate, not a significance test.

| Method vs primary | ΔRecall own queue | 95% CI | p | Primary recall@k | Method recall@k | ΔRecall@k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **AEGIS Fusion (deployed, raw threshold 40)** | -0.5570 | [-0.6219, -0.4927] | 0.0000 | 3.95% | 3.95% | 0.0000 |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.0000 | [0.0000, 0.0000] | 1.0000 | 3.95% | 3.95% | 0.0000 |
| **Plain Isolation Forest** | 0.0000 | [-0.0378, 0.0360] | 1.0000 | 3.95% | 3.95% | 0.0000 |
| **XGBoost** | 0.0000 | [-0.0367, 0.0385] | 1.0000 | 3.95% | 3.95% | 0.0000 |
| **AEGIS Graph** | 0.0000 | [-0.0356, 0.0357] | 1.0000 | 3.95% | 3.95% | 0.0000 |

## 8. Threshold Sensitivity (Primary AEGIS Fusion)

Thresholds are validation quantiles at the stated alert rates, plus the
validation-selected operating point. Metrics are measured on test only. Every
row uses `score >= threshold` semantics, so a row can alert more accounts than
the deployed queue: the queue is cut at the validation-selected top-k and breaks
ties deterministically. The selected row and the 1% row therefore share the same
threshold but not the same alert count.

| Threshold | Source alert rate | Test alert rate | Alerts | Precision (Wilson) | Recall | FPR | PPV@1% | Alerts/1k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `71.100000` | 0.001 | 0.00% | 0 | 0.00% ([0.0%, 0.0%]) | 0.00% | 0.00% | n/a | 0.0000 |
| `68.600000` | 0.005 | 0.11% | 1 | 100.00% ([20.7%, 100.0%]) | 0.44% | 0.00% | 100.00% | 1.1110 |
| `65.500000` | 0.01 | 0.11% | 1 | 100.00% ([20.7%, 100.0%]) | 0.44% | 0.00% | 100.00% | 1.1110 |
| `64.600000` | 0.02 | 0.11% | 1 | 100.00% ([20.7%, 100.0%]) | 0.44% | 0.00% | 100.00% | 1.1110 |
| `57.100000` | 0.05 | 1.22% | 11 | 100.00% ([74.1%, 100.0%]) | 4.82% | 0.00% | 100.00% | 12.2220 |
| `50.400000` | 0.1 | 11.22% | 101 | 100.00% ([96.3%, 100.0%]) | 44.30% | 0.00% | 100.00% | 112.2220 |
| `65.500000` | selected | 0.11% | 1 | 100.00% ([20.7%, 100.0%]) | 0.44% | 0.00% | 100.00% | 1.1110 |

## 9. Ablation (Diagnostic)

The deployed formula is a fixed weighted sum with weights 0.25 temporal, 0.25
behavioral, 0.30 graph, 0.10 historical and 0.10 contextual; the contextual
score is currently always zero, so the deployed maximum is 90. The "minus"
variants renormalise the remaining weights and are **diagnostics, not the
deployed formula**. They are not a basis for changing graph rules, its weight or
its inclusion: any such decision must come from train/validation evidence on V3
and public datasets, with patent approval for rule changes.

| Variant | AP | Recall | FPR | PPV@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **AEGIS Fusion minus Graph (diagnostic)** | 0.9905 | 3.95% | 0.00% | 100.00% | 0.7863 |
| **AEGIS Fusion minus Behavioral (diagnostic)** | 0.7504 | 3.95% | 0.00% | 100.00% | 0.5701 |
| **AEGIS Fusion minus Temporal (diagnostic)** | 0.7323 | 3.95% | 0.00% | 100.00% | 0.2765 |
| **AEGIS Fusion minus Threat Memory (diagnostic)** | 0.7885 | 3.95% | 0.00% | 100.00% | 0.5900 |

**Best single signal selected on validation AP**: XGBoost
(validation AP = 1.0000, test AP = 0.9999).
Signals tied at the same validation AP: XGBoost.
The primary fusion test AP is 0.8285. The paired comparison table above
states whether the difference is distinguishable from zero. A tie on validation AP is
reported explicitly so a single name is not presented as a unique winner.

## 10. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator.
Stage keys come from `config/pipeline_stages.json`; an unknown stage aborts the
run. With a batch context, preprocessing is amortised across accounts and the
graph is built once per window.

| Pipeline Stage | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **1. Preprocessing & Data Quality** (`PREPROCESSING`) | `0.03` | `0.03` | `0.03` | `0.03` | 900 |
| **2. Temporal Velocity & Structuring Rules** (`TEMPORAL_ANALYSIS`) | `4.11` | `4.06` | `5.13` | `5.66` | 900 |
| **3. Transformer Sequence Inference** (`TRANSFORMER_INFERENCE`) | `0.01` | `0.01` | `0.02` | `0.04` | 900 |
| **4. Behavioral Outlier Detection (Isolation Forest)** (`BEHAVIORAL_ANALYSIS`) | `8.49` | `8.39` | `10.00` | `10.87` | 900 |
| **5. Graph Correlation & Cycle Analysis** (`GRAPH_CORRELATION`) | `0.06` | `0.06` | `0.09` | `0.16` | 900 |
| **6. SHAP Feature Attribution (TreeExplainer)** (`SHAP_EXPLANATION`) | `4.43` | `4.39` | `5.41` | `6.19` | 900 |
| **7. Rule-Based Evidence Verification** (`FORMAL_VERIFICATION`) | `0.02` | `0.02` | `0.04` | `0.06` | 900 |
| **8. Threat Memory Retrieval & Vector Search** (`THREAT_MEMORY`) | `0.04` | `0.04` | `0.07` | `0.14` | 900 |
| **9. Multi-Layer Evidence Fusion** (`EVIDENCE_FUSION`) | `0.04` | `0.03` | `0.05` | `0.11` | 900 |
| **10. Local Investigation Intelligence (Ollama)** (`OLLAMA_INVESTIGATION`) | `1.36` | `1.31` | `1.78` | `2.06` | 900 |
| **Total full pipeline (mean per account)** | **`19.78`** | **`19.91`** | **`22.39`** | **`23.44`** | **900** |

Batch context timings (milliseconds, one build per window):

| Window | Preprocessing | Graph build | Verification index | Accounts |
| :--- | ---: | ---: | ---: | ---: |
| Validation | `48.62` | `59.80` | `64.43` | 2072 |
| Test | `53.88` | `69.84` | `66.17` | 2035 |

`n/a` means the stage produced no samples in this run.

## 11. Calibration Details

| Method | Calibration | Selection | Validation Brier | Test Brier | Selected threshold | Validation alert rate |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | none | n/a | n/a | n/a | 1.000000 | 21.44% |
| **Plain Isolation Forest** | isotonic | isotonic | 0.1064 | 0.0982 | 0.121601 | 1.00% |
| **XGBoost** | platt | platt | 0.0000 | 0.0033 | 0.999121 | 1.00% |
| **AEGIS Temporal** | isotonic | isotonic | 0.0248 | 0.0674 | 80.000000 | 1.00% |
| **AEGIS Behavioral (deployed B4)** | isotonic | isotonic | 0.1166 | 0.1120 | 75.200000 | 0.78% |
| **AEGIS Behavioral (train-window refit)** | isotonic | isotonic | 0.1307 | 0.1275 | inf | 0.00% |
| **AEGIS Graph** | isotonic | isotonic | 0.1387 | 0.1615 | 85.000000 | 1.00% |
| **AEGIS Threat Memory** | isotonic | isotonic | 0.0768 | 0.0719 | 94.000000 | 1.00% |
| **AEGIS Fusion (deployed, raw threshold 40)** | none | n/a | n/a | n/a | 40.000000 | 17.56% |
| **AEGIS Fusion (deployed, calibrated)** | isotonic | isotonic | 0.0523 | 0.0821 | 65.500000 | 1.00% |
| **AEGIS Fusion (train-window refit, calibrated)** | isotonic | isotonic | 0.0566 | 0.0777 | 63.170000 | 1.00% |

## 12. Machine and Reproduction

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
| Runtime (s) | 132.08 |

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

## 13. What Is Still Circular or Unresolved

- V3 archetypes are behaviour-defined and one archetype is held out, but the cohort is still synthetic. No independent labelled bank dataset has been used.
- The held-out archetype was fixed by the generator before any model was fitted, yet only one archetype is unseen; other archetypes share generator conventions.
- The supervised XGBoost baseline is fitted on the generated labels and is an upper-bound reference, not a deployable comparator on unlabelled bank data.
- Legitimate merchant, payroll, shared-device and fan-out structures are deliberately present, so a naive topology rule can flag them. That is the point of V3; the graph result is experimental and no rule or weight was changed.
- The deployed B4 behavioural artifact was created before this run but its synthetic training window overlaps the test window in wall time. The train-window refit row is the strict out-of-time diagnostic.
- Threat-memory matches come from synthetic seed records. A similarity match is not evidence of a real prior case.
- The transformer checkpoint remains unverified and its output is excluded from the fused score.
- Prevalence-adjusted PPV/AP at 5% and 1% are analytic extrapolations from measured TPR/FPR; they are not a re-labelled test set.
- Public datasets are not part of this synthetic run. `scripts/evaluate_public.py` reports each dataset as 'not run' until the documented local files exist.

## 14. What This Run Shows

1. **Measurement is train/validation/test separated.** Baselines are fitted on
   train, calibrators and thresholds on validation, and test is scored once.
2. **The generator no longer copies detector thresholds.** V3 defines archetypes
   by behaviour and holds one archetype out of train and validation. Device ids
   belong to the sending account, and the legitimate population includes
   merchant, payroll, shared-device and fan-out structures.
3. **The held-out archetype is the generalisation probe.** Seen versus unseen
   recall is in Section 4. A method that only works on the archetypes it was
   tuned for will show a gap there.
4. **Prevalence is reported honestly.** PR-AUC with CI is the headline, followed
   by precision at fixed recall, recall at fixed precision, prevalence-matched
   alert budgets and analytic 25%/5%/1% PPV. Every precision figure carries its
   alert count and Wilson interval.
5. **The graph engine remains experimental.** Its rule score is evaluated alone
   and in ablations, and its wording is marked experimental/unproven for
   performance claims. No graph rule, threshold or weight was changed, and no
   graph decision is taken from the test window.
6. **The supervised baseline is an upper bound.** XGBoost sees the generated
   labels and is not a deployable comparator on unlabelled bank data.
7. **The cohort is still synthetic.** V3 reduces generator circularity; it does
   not create external validity. Public-dataset status is reported separately and
   is "not run" until the local files exist.
8. **The transformer remains experimental.** Its checkpoint is unverified and its
   output is not used in the fused score.
