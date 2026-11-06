# AEGIS Synthetic Evaluation & Benchmark Report (Phase 2.2)

**Dataset label**: `SYNTHETIC_BEHAVIOUR_DEFINED_V3_1` — generated data only, not customer data  
**Evaluation date**: 2026-11-06 08:32:26 UTC  
**Generator**: `v3_1` (run via `scripts/evaluate_pipeline.py`)  
**Git commit**: `903905316ed178ef19c22f51461b802407312e77` (tracked files dirty: True)  
**Data SHA-256**: `60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454`  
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
| Dataset label | `SYNTHETIC_BEHAVIOUR_DEFINED_V3_1` |
| Generator | `v3_1` |
| Unseen-typology holdout | `structuring_no_topology` (38 test accounts) |
| Split type | Three chronological windows, disjoint account namespaces |
| Train window | 2026-10-08T03:22:09.039841+00:00 to 2026-10-14T23:59:19.805206+00:00 |
| Validation window | 2026-10-15T03:21:21.563272+00:00 to 2026-10-21T23:58:20.984028+00:00 |
| Test window | 2026-10-29T03:21:17.911693+00:00 to 2026-11-04T23:59:33.348622+00:00 |
| Accounts per window | 900 (228 mules, 672 legitimate) |
| Test base rate | 25.33% |
| Transactions (train / validation / test) | 13072 / 13050 / 13211 |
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
2. **Plain Isolation Forest** — Unsupervised behavioural Isolation Forest fitted on the train window only (355.4 ms fit, 0.0190 ms/account score).
3. **XGBoost** — Supervised gradient-boosted trees on behavioural features, fitted on train-window labels only (258.0 ms fit). Reference upper bound, not deployable on unlabelled bank data.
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
| **Siloed Threshold** | 0.3599 [0.3075, 0.4175] | 32.85% (n=347; [28.1%, 38.0%]) | 26.26% (n=697; [23.1%, 29.6%]) | 2.63% (n=6; [1.2%, 5.6%]) | 2.63% (n=6; [1.2%, 5.6%]) | 2.63% (n=6; [1.2%, 5.6%]) |
| **Plain Isolation Forest** | 0.3625 [0.3047, 0.4272] | 28.64% (n=398; [24.4%, 33.3%]) | 26.37% (n=694; [23.2%, 29.8%]) | 1.75% (n=4; [0.7%, 4.4%]) | 1.75% (n=4; [0.7%, 4.4%]) | 1.75% (n=4; [0.7%, 4.4%]) |
| **XGBoost** | 0.7935 [0.7437, 0.8381] | 85.07% (n=134; [78.1%, 90.1%]) | 58.28% (n=314; [52.8%, 63.6%]) | 46.49% (n=117; [40.1%, 53.0%]) | 35.96% (n=86; [30.0%, 42.4%]) | 13.16% (n=30; [9.4%, 18.2%]) |
| **AEGIS Temporal** | 0.2775 [0.2425, 0.3207] | 31.58% (n=361; [27.0%, 36.5%]) | 27.69% (n=661; [24.4%, 31.2%]) | n/a | n/a | n/a |
| **AEGIS Behavioral (deployed B4)** | 0.2698 [0.2338, 0.3191] | 27.80% (n=410; [23.7%, 32.3%]) | 26.68% (n=686; [23.5%, 30.1%]) | n/a | n/a | n/a |
| **AEGIS Behavioral (train-window refit)** | 0.2765 [0.2351, 0.3302] | 26.89% (n=424; [22.9%, 31.3%]) | 25.45% (n=719; [22.4%, 28.8%]) | 1.32% (n=3; [0.4%, 3.8%]) | 1.32% (n=3; [0.4%, 3.8%]) | 1.32% (n=3; [0.4%, 3.8%]) |
| **AEGIS Graph** | 0.2215 [0.1956, 0.2512] | 21.97% (n=519; [18.6%, 25.7%]) | 24.70% (n=741; [21.7%, 27.9%]) | n/a | n/a | n/a |
| **AEGIS Threat Memory** | 0.3833 [0.3293, 0.4555] | 33.53% (n=340; [28.7%, 38.7%]) | 29.95% (n=611; [26.5%, 33.7%]) | n/a | n/a | n/a |
| **AEGIS Fusion (deployed, raw threshold 40)** | 0.2399 [0.2105, 0.2741] | 26.03% (n=438; [22.1%, 30.3%]) | 27.40% (n=668; [24.1%, 30.9%]) | n/a | n/a | n/a |
| **AEGIS Fusion (deployed, calibrated)** | 0.2399 [0.2105, 0.2741] | 26.03% (n=438; [22.1%, 30.3%]) | 27.40% (n=668; [24.1%, 30.9%]) | n/a | n/a | n/a |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.2314 [0.2023, 0.2646] | 25.73% (n=443; [21.9%, 30.0%]) | 27.15% (n=674; [23.9%, 30.6%]) | n/a | n/a | n/a |

### Thresholded Alert Queue at the Validation-Selected Budget

The queue is the top-k ranked by raw score, where k comes from the validation
window only. "Tied at cutoff" is the fraction of test accounts sharing the cutoff
score; a large tied block means the selection inside that block is arbitrary and
only the score band, not the individual account, is evidence.

| Method | Threshold | Precision (alerts; Wilson) | Recall (Wilson) | F1 | PR-AUC | FPR | Alerts | precision@k | precision@budget | Tied at cutoff |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 1.0000 | 26.47% (665 alerts; [23.3%, 29.9%]) | 77.19% ([71.3%, 82.2%]) | 0.3942 | 0.3599 | 72.77% | 665 | 0.2719 | 0.8889 | 0.11% |
| **Plain Isolation Forest** | 0.1645 | 100.00% (2 alerts; [34.2%, 100.0%]) | 0.88% ([0.2%, 3.1%]) | 0.0174 | 0.3625 | 0.00% | 2 | 0.3553 | 0.6667 | 0.11% |
| **XGBoost** | 0.9648 | 100.00% (9 alerts; [70.1%, 100.0%]) | 3.95% ([2.1%, 7.3%]) | 0.0759 | 0.7935 | 0.00% | 9 | 0.7061 | 1.0000 | 0.11% |
| **AEGIS Temporal** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.2775 | 0.00% | 0 | 0.2807 | 0.2222 | 0.00% |
| **AEGIS Behavioral (deployed B4)** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.2698 | 0.00% | 0 | 0.2544 | 0.2222 | 0.00% |
| **AEGIS Behavioral (train-window refit)** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.2765 | 0.00% | 0 | 0.2237 | 0.4444 | 0.00% |
| **AEGIS Graph** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.2215 | 0.00% | 0 | 0.1535 | 0.0000 | 0.00% |
| **AEGIS Threat Memory** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.3833 | 0.00% | 0 | 0.3553 | 0.5556 | 0.00% |
| **AEGIS Fusion (deployed, raw threshold 40)** | 40.0000 | 26.75% (613 alerts; [23.4%, 30.4%]) | 71.93% ([65.8%, 77.4%]) | 0.3900 | 0.2399 | 66.82% | 613 | 0.2018 | 0.0000 | 0.44% |
| **AEGIS Fusion (deployed, calibrated)** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.2399 | 0.00% | 0 | 0.2018 | 0.0000 | 0.00% |
| **AEGIS Fusion (train-window refit, calibrated)** | inf | 0.00% (0 alerts; n/a) | 0.00% ([0.0%, 1.7%]) | 0.0000 | 0.2314 | 0.00% | 0 | 0.1579 | 0.0000 | 0.00% |

The test cohort is 25.3% mules by construction, and the
1% budget selects only 0 of
900 accounts. Precision at this queue size is a small-sample
number; read it with the Wilson interval and with the prevalence-matched rows
below, not as a deployment precision estimate.

### 95% Bootstrap Confidence Intervals

Percentile bootstrap over test accounts (1000 resamples, seed 20260201). The last two columns are Wilson score intervals on the reported TP/FP/FN counts; they are the reliable interval when the alert queue contains only a few accounts.

| Method | AP 95% CI | Precision 95% CI | Recall 95% CI | FPR 95% CI | PPV@1% 95% CI | Alerts/case@1% 95% CI | Precision Wilson 95% | Recall Wilson 95% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | [0.3075, 0.4175] | [23.3%, 29.8%] | [71.4%, 82.3%] | [69.2%, 76.1%] | [1.0%, 1.2%] | [86.4732, 102.5884] | [23.3%, 29.9%] | [71.3%, 82.2%] |
| **Plain Isolation Forest** | [0.3047, 0.4272] | [0.0%, 100.0%] | [0.0%, 2.3%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [34.2%, 100.0%] | [0.2%, 3.1%] |
| **XGBoost** | [0.7437, 0.8381] | [100.0%, 100.0%] | [1.8%, 6.6%] | [0.0%, 0.0%] | [100.0%, 100.0%] | [1.0000, 1.0000] | [70.1%, 100.0%] | [2.1%, 7.3%] |
| **AEGIS Temporal** | [0.2425, 0.3207] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Behavioral (deployed B4)** | [0.2338, 0.3191] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Behavioral (train-window refit)** | [0.2351, 0.3302] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Graph** | [0.1956, 0.2512] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Threat Memory** | [0.3293, 0.4555] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Fusion (deployed, raw threshold 40)** | [0.2105, 0.2741] | [23.4%, 30.2%] | [65.9%, 77.5%] | [63.4%, 70.3%] | [1.0%, 1.2%] | [84.9089, 102.9252] | [23.4%, 30.4%] | [65.8%, 77.4%] |
| **AEGIS Fusion (deployed, calibrated)** | [0.2105, 0.2741] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |
| **AEGIS Fusion (train-window refit, calibrated)** | [0.2023, 0.2646] | [0.0%, 0.0%] | [0.0%, 0.0%] | [0.0%, 0.0%] | n/a | n/a | n/a | [0.0%, 1.7%] |

## 4. Held-Out Typology (Unseen Archetype)

The generator holds one behavioural archetype out of train and validation and
injects it only into test: **`structuring_no_topology`**.
No model, threshold or calibrator saw this archetype before the test scoring.
Recall is measured on each method's own frozen queue.

| Method | Seen-archetype recall | Unseen-archetype recall | Mean score, seen | Mean score, unseen |
| :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 72.63% (138/190) | 100.00% (38/38) | 4.0546 | 55.5829 |
| **Plain Isolation Forest** | 0.00% (0/190) | 5.26% (2/38) | -0.0581 | 0.0474 |
| **XGBoost** | 4.74% (9/190) | 0.00% (0/38) | 0.7365 | 0.2915 |
| **AEGIS Temporal** | 0.00% (0/190) | 0.00% (0/38) | 36.7632 | 32.8947 |
| **AEGIS Behavioral (deployed B4)** | 0.00% (0/190) | 0.00% (0/38) | 59.5179 | 71.5579 |
| **AEGIS Behavioral (train-window refit)** | 0.00% (0/190) | 0.00% (0/38) | 61.2284 | 84.7947 |
| **AEGIS Graph** | 0.00% (0/190) | 0.00% (0/38) | 51.0263 | 46.0526 |
| **AEGIS Threat Memory** | 0.00% (0/190) | 0.00% (0/38) | 62.6010 | 47.9647 |
| **AEGIS Fusion (deployed, raw threshold 40)** | 71.58% (136/190) | 73.68% (28/38) | 45.6405 | 44.7237 |
| **AEGIS Fusion (deployed, calibrated)** | 0.00% (0/190) | 0.00% (0/38) | 45.6405 | 44.7237 |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.00% (0/190) | 0.00% (0/38) | 46.0661 | 48.0337 |

## 5. Prevalence-Matched Alert Budgets and Prevalence-Adjusted PPV

A prevalence-matched budget cuts the queue at the same fraction as the cohort
prevalence. At a 5% budget on a 5%-prevalence cohort a random ranker would fill
the queue with about one mule per twenty alerts. Values are
`precision / recall`; precision is followed by its alert count and Wilson interval.

| Method | 25% budget (P / R) | 5% budget (P / R) | 1% budget (P / R) |
| :--- | ---: | ---: | ---: |
| **Siloed Threshold** | 26.22% (225 alerts; [20.9%, 32.3%]) / 25.88% | 64.44% (45 alerts; [49.8%, 76.8%]) / 12.72% | 88.89% (9 alerts; [56.5%, 98.0%]) / 3.51% |
| **Plain Isolation Forest** | 35.11% (225 alerts; [29.2%, 41.6%]) / 34.65% | 53.33% (45 alerts; [39.1%, 67.1%]) / 10.53% | 66.67% (9 alerts; [35.4%, 87.9%]) / 2.63% |
| **XGBoost** | 71.56% (225 alerts; [65.3%, 77.1%]) / 70.61% | 97.78% (45 alerts; [88.4%, 99.6%]) / 19.30% | 100.00% (9 alerts; [70.1%, 100.0%]) / 3.95% |
| **AEGIS Temporal** | 28.00% (225 alerts; [22.5%, 34.2%]) / 27.63% | 22.22% (45 alerts; [12.5%, 36.3%]) / 4.39% | 22.22% (9 alerts; [6.3%, 54.7%]) / 0.88% |
| **AEGIS Behavioral (deployed B4)** | 24.89% (225 alerts; [19.7%, 30.9%]) / 24.56% | 28.89% (45 alerts; [17.7%, 43.4%]) / 5.70% | 22.22% (9 alerts; [6.3%, 54.7%]) / 0.88% |
| **AEGIS Behavioral (train-window refit)** | 22.67% (225 alerts; [17.7%, 28.6%]) / 22.37% | 40.00% (45 alerts; [27.0%, 54.5%]) / 7.89% | 44.44% (9 alerts; [18.9%, 73.3%]) / 1.75% |
| **AEGIS Graph** | 14.67% (225 alerts; [10.6%, 19.9%]) / 14.47% | 6.67% (45 alerts; [2.3%, 17.9%]) / 1.32% | 0.00% (9 alerts; [0.0%, 29.9%]) / 0.00% |
| **AEGIS Threat Memory** | 36.00% (225 alerts; [30.0%, 42.5%]) / 35.53% | 60.00% (45 alerts; [45.5%, 73.0%]) / 11.84% | 55.56% (9 alerts; [26.7%, 81.1%]) / 2.19% |
| **AEGIS Fusion (deployed, raw threshold 40)** | 19.56% (225 alerts; [14.9%, 25.2%]) / 19.30% | 0.00% (45 alerts; [0.0%, 7.9%]) / 0.00% | 0.00% (9 alerts; [0.0%, 29.9%]) / 0.00% |
| **AEGIS Fusion (deployed, calibrated)** | 19.56% (225 alerts; [14.9%, 25.2%]) / 19.30% | 0.00% (45 alerts; [0.0%, 7.9%]) / 0.00% | 0.00% (9 alerts; [0.0%, 29.9%]) / 0.00% |
| **AEGIS Fusion (train-window refit, calibrated)** | 15.56% (225 alerts; [11.4%, 20.9%]) / 15.35% | 0.00% (45 alerts; [0.0%, 7.9%]) / 0.00% | 0.00% (9 alerts; [0.0%, 29.9%]) / 0.00% |

For each prevalence the table below shows: PPV, alerts per true case, alerts per
1,000 accounts, and prevalence-adjusted PR-AUC. Recall does not depend on
prevalence and is in Section 3.

| Method | PPV@25% | Alerts/case@25% | Alerts/1k@25% | AP@25% | PPV@5% | Alerts/case@5% | Alerts/1k@5% | AP@5% | PPV@1% | Alerts/case@1% | Alerts/1k@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 26.12% | 3.8282 | 738.7500 | 0.3563 | 5.29% | 18.9120 | 729.9100 | 0.1099 | 1.06% | 94.3311 | 728.1420 | 0.0449 |
| **Plain Isolation Forest** | 100.00% | 1.0000 | 2.2000 | 0.3588 | 100.00% | 1.0000 | 0.4400 | 0.0992 | 100.00% | 1.0000 | 0.0880 | 0.0348 |
| **XGBoost** | 100.00% | 1.0000 | 9.8750 | 0.7913 | 100.00% | 1.0000 | 1.9750 | 0.5319 | 100.00% | 1.0000 | 0.3950 | 0.3057 |
| **AEGIS Temporal** | n/a | n/a | 0.0000 | 0.2740 | n/a | n/a | 0.0000 | 0.0564 | n/a | n/a | 0.0000 | 0.0113 |
| **AEGIS Behavioral (deployed B4)** | n/a | n/a | 0.0000 | 0.2663 | n/a | n/a | 0.0000 | 0.0544 | n/a | n/a | 0.0000 | 0.0109 |
| **AEGIS Behavioral (train-window refit)** | n/a | n/a | 0.0000 | 0.2731 | n/a | n/a | 0.0000 | 0.0669 | n/a | n/a | 0.0000 | 0.0240 |
| **AEGIS Graph** | n/a | n/a | 0.0000 | 0.2185 | n/a | n/a | 0.0000 | 0.0429 | n/a | n/a | 0.0000 | 0.0086 |
| **AEGIS Threat Memory** | n/a | n/a | 0.0000 | 0.3794 | n/a | n/a | 0.0000 | 0.0981 | n/a | n/a | 0.0000 | 0.0213 |
| **AEGIS Fusion (deployed, raw threshold 40)** | 26.41% | 3.7869 | 680.9750 | 0.2368 | 5.36% | 18.6502 | 670.7550 | 0.0473 | 1.08% | 92.9669 | 668.7110 | 0.0095 |
| **AEGIS Fusion (deployed, calibrated)** | n/a | n/a | 0.0000 | 0.2368 | n/a | n/a | 0.0000 | 0.0473 | n/a | n/a | 0.0000 | 0.0095 |
| **AEGIS Fusion (train-window refit, calibrated)** | n/a | n/a | 0.0000 | 0.2283 | n/a | n/a | 0.0000 | 0.0453 | n/a | n/a | 0.0000 | 0.0090 |

## 6. Recall at Fixed FPR

Each threshold is selected on the validation window to meet the target FPR, then
applied once to the test window. The test FPR is shown in parentheses.

| Method | Recall@1% FPR | Recall@5% FPR | Recall@10% FPR | Recall@25% FPR |
| :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | 5.70% (0.89% test FPR) | 14.91% (3.87% test FPR) | 16.23% (7.59% test FPR) | 27.63% (24.70% test FPR) |
| **Plain Isolation Forest** | 2.63% (0.45% test FPR) | 12.28% (4.46% test FPR) | 24.12% (8.93% test FPR) | 37.72% (23.81% test FPR) |
| **XGBoost** | 38.60% (0.89% test FPR) | 63.16% (5.65% test FPR) | 71.05% (10.42% test FPR) | 82.02% (25.45% test FPR) |
| **AEGIS Temporal** | 0.00% (0.00% test FPR) | 4.39% (5.21% test FPR) | 10.53% (8.78% test FPR) | 10.53% (8.78% test FPR) |
| **AEGIS Behavioral (deployed B4)** | 0.88% (1.04% test FPR) | 5.70% (4.46% test FPR) | 8.77% (9.97% test FPR) | 27.63% (26.49% test FPR) |
| **AEGIS Behavioral (train-window refit)** | 2.19% (0.74% test FPR) | 7.02% (3.42% test FPR) | 11.40% (8.04% test FPR) | 21.05% (23.81% test FPR) |
| **AEGIS Graph** | 0.00% (0.00% test FPR) | 0.00% (0.00% test FPR) | 0.00% (0.00% test FPR) | 5.26% (25.00% test FPR) |
| **AEGIS Threat Memory** | 1.75% (0.45% test FPR) | 12.28% (2.68% test FPR) | 21.93% (7.29% test FPR) | 32.02% (20.24% test FPR) |
| **AEGIS Fusion (deployed, raw threshold 40)** | 0.00% (1.04% test FPR) | 0.00% (4.32% test FPR) | 2.19% (9.52% test FPR) | 15.79% (24.11% test FPR) |
| **AEGIS Fusion (deployed, calibrated)** | 0.00% (1.04% test FPR) | 0.00% (4.32% test FPR) | 2.19% (9.52% test FPR) | 15.79% (24.11% test FPR) |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.00% (0.89% test FPR) | 0.00% (3.72% test FPR) | 2.19% (9.67% test FPR) | 12.28% (25.00% test FPR) |

## 7. Paired Comparisons

Paired bootstrap over the same test accounts (2000 resamples). AP differences use the full ranking. McNemar is the exact two-sided test on the two frozen alert queues. The primary method's queue already contains only 0 accounts (the 1% budget), so a recall comparison against a method that alerts far more accounts is not a like-for-like comparison; both views are shown.

| Comparison | ΔAP | ΔAP 95% CI | ΔAP p | McNemar p |
| :--- | ---: | ---: | ---: | ---: |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Fusion (deployed, raw threshold 40)** | 0.0000 | [0.0000, 0.0000] | 1.0000 | 0.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Fusion (train-window refit, calibrated)** | 0.0085 | [0.0043, 0.0132] | 0.0010 | 1.0000 |
| **AEGIS Fusion (deployed, calibrated)** vs **Plain Isolation Forest** | -0.1226 | [-0.1817, -0.0684] | 0.0000 | 0.5000 |
| **AEGIS Fusion (deployed, calibrated)** vs **XGBoost** | -0.5535 | [-0.5951, -0.5078] | 0.0000 | 0.0039 |
| **AEGIS Fusion (deployed, calibrated)** vs **AEGIS Graph** | 0.0184 | [0.0060, 0.0345] | 0.0050 | 1.0000 |

Recall on the frozen decisions. "Own queue" compares each method's own validation-selected queue (paired bootstrap over the reported decisions). "At matched k" cuts **both** rankings to the primary queue size of 0 accounts and is a descriptive point estimate, not a significance test.

| Method vs primary | ΔRecall own queue | 95% CI | p | Primary recall@k | Method recall@k | ΔRecall@k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **AEGIS Fusion (deployed, raw threshold 40)** | -0.7193 | [-0.7759, -0.6587] | 0.0000 | 0.00% | 0.00% | 0.0000 |
| **AEGIS Fusion (train-window refit, calibrated)** | 0.0000 | [0.0000, 0.0000] | 1.0000 | 0.00% | 0.00% | 0.0000 |
| **Plain Isolation Forest** | -0.0088 | [-0.0235, 0.0000] | 0.2650 | 0.00% | 0.00% | 0.0000 |
| **XGBoost** | -0.0395 | [-0.0658, -0.0170] | 0.0010 | 0.00% | 0.00% | 0.0000 |
| **AEGIS Graph** | 0.0000 | [0.0000, 0.0000] | 1.0000 | 0.00% | 0.00% | 0.0000 |

## 8. Threshold Sensitivity (Primary AEGIS Fusion)

Thresholds are validation quantiles at the stated alert rates, plus the
validation-selected operating point. Metrics are measured on test only. Every
row uses `score >= threshold` semantics, so a row can alert more accounts than
the deployed queue: the queue is cut at the validation-selected top-k and breaks
ties deterministically. The selected row and the 1% row therefore share the same
threshold but not the same alert count.

| Threshold | Source alert rate | Test alert rate | Alerts | Precision (Wilson) | Recall | FPR | PPV@1% | Alerts/1k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `79.500000` | 0.001 | 0.00% | 0 | 0.00% ([0.0%, 0.0%]) | 0.00% | 0.00% | n/a | 0.0000 |
| `77.500000` | 0.005 | 0.56% | 5 | 0.00% ([0.0%, 43.4%]) | 0.00% | 0.74% | 0.00% | 5.5560 |
| `76.400000` | 0.01 | 0.78% | 7 | 0.00% ([0.0%, 35.4%]) | 0.00% | 1.04% | 0.00% | 7.7780 |
| `69.600000` | 0.02 | 1.56% | 14 | 0.00% ([0.0%, 21.5%]) | 0.00% | 2.08% | 0.00% | 15.5560 |
| `66.400000` | 0.05 | 5.00% | 45 | 0.00% ([0.0%, 7.9%]) | 0.00% | 6.70% | 0.00% | 50.0000 |
| `59.800000` | 0.1 | 8.89% | 80 | 12.50% ([6.9%, 21.5%]) | 4.39% | 10.42% | 0.42% | 88.8890 |
| `inf` | selected | 0.00% | 0 | 0.00% ([0.0%, 0.0%]) | 0.00% | 0.00% | n/a | 0.0000 |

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
| **AEGIS Fusion minus Graph (diagnostic)** | 0.3158 | 0.44% | 0.15% | 2.88% | 0.0138 |
| **AEGIS Fusion minus Behavioral (diagnostic)** | 0.2430 | 0.00% | 0.00% | n/a | 0.0097 |
| **AEGIS Fusion minus Temporal (diagnostic)** | 0.2320 | 0.00% | 0.00% | n/a | 0.0091 |
| **AEGIS Fusion minus Threat Memory (diagnostic)** | 0.2172 | 0.00% | 0.00% | n/a | 0.0083 |

**Best single signal selected on validation AP**: XGBoost
(validation AP = 0.8591, test AP = 0.7935).
Signals tied at the same validation AP: XGBoost.
The primary fusion test AP is 0.2399. The paired comparison table above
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
| **2. Temporal Velocity & Structuring Rules** (`TEMPORAL_ANALYSIS`) | `7.61` | `7.75` | `9.74` | `11.87` | 900 |
| **3. Transformer Sequence Inference** (`TRANSFORMER_INFERENCE`) | `0.02` | `0.02` | `0.02` | `0.03` | 900 |
| **4. Behavioral Outlier Detection (Isolation Forest)** (`BEHAVIORAL_ANALYSIS`) | `15.26` | `15.98` | `18.62` | `21.22` | 900 |
| **5. Graph Correlation & Cycle Analysis** (`GRAPH_CORRELATION`) | `0.10` | `0.09` | `0.17` | `0.26` | 900 |
| **6. SHAP Feature Attribution (TreeExplainer)** (`SHAP_EXPLANATION`) | `7.38` | `7.65` | `9.32` | `10.23` | 900 |
| **7. Rule-Based Evidence Verification** (`FORMAL_VERIFICATION`) | `0.04` | `0.04` | `0.07` | `0.09` | 900 |
| **8. Threat Memory Retrieval & Vector Search** (`THREAT_MEMORY`) | `0.08` | `0.08` | `0.11` | `0.16` | 900 |
| **9. Multi-Layer Evidence Fusion** (`EVIDENCE_FUSION`) | `0.05` | `0.06` | `0.08` | `0.10` | 900 |
| **10. Local Investigation Intelligence (Ollama)** (`OLLAMA_INVESTIGATION`) | `4.24` | `4.39` | `5.20` | `6.27` | 900 |
| **Total full pipeline (mean per account)** | **`36.98`** | **`37.41`** | **`43.78`** | **`49.28`** | **900** |

Batch context timings (milliseconds, one build per window):

| Window | Preprocessing | Graph build | Verification index | Accounts |
| :--- | ---: | ---: | ---: | ---: |
| Validation | `217.87` | `532.37` | `329.23` | 7807 |
| Test | `216.14` | `378.45` | `331.11` | 7805 |

`n/a` means the stage produced no samples in this run.

## 11. Calibration Details

| Method | Calibration | Selection | Validation Brier | Test Brier | Selected threshold | Validation alert rate |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| **Siloed Threshold** | none | n/a | n/a | n/a | 1.000000 | 74.22% |
| **Plain Isolation Forest** | platt | platt | 0.1883 | 0.1858 | 0.164525 | 0.22% |
| **XGBoost** | isotonic | isotonic | 0.0773 | 0.1067 | 0.964819 | 1.00% |
| **AEGIS Temporal** | isotonic | isotonic | 0.1796 | 0.1896 | inf | 0.00% |
| **AEGIS Behavioral (deployed B4)** | platt | platt | 0.1889 | 0.1888 | inf | 0.00% |
| **AEGIS Behavioral (train-window refit)** | platt | platt | 0.1876 | 0.1907 | inf | 0.00% |
| **AEGIS Graph** | isotonic | isotonic | 0.1872 | 0.1891 | inf | 0.00% |
| **AEGIS Threat Memory** | platt | platt | 0.1832 | 0.1815 | inf | 0.00% |
| **AEGIS Fusion (deployed, raw threshold 40)** | none | n/a | n/a | n/a | 40.000000 | 69.33% |
| **AEGIS Fusion (deployed, calibrated)** | isotonic | isotonic | 0.1811 | 0.1870 | inf | 0.00% |
| **AEGIS Fusion (train-window refit, calibrated)** | isotonic | isotonic | 0.1822 | 0.1854 | inf | 0.00% |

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
| Runtime (s) | 229.9 |

Reproduce with:

```bash
python scripts/evaluate_pipeline.py --accounts 900 --mules 228 --seed 20260201 --end-time 2026-11-05T00:00:00+00:00
```

`seed` plus `--end-time` fully describes the synthetic cohort; the data SHA-256
above pins the exact transactions.

The JSON artifact is stored at `C:\Users\ADMIN\Documents\EDI PROJECT\aegis\docs\evaluation\phase2_2_artifact.json`. Regenerate this
report from the artifact with:

```bash
python scripts/render_evaluation.py --artifact C:\Users\ADMIN\Documents\EDI PROJECT\aegis\docs\evaluation\phase2_2_artifact.json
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
