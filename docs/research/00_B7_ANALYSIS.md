# 00 — B7 Evaluation Analysis (Evidence-Based Self-Audit)

**Status:** internal analysis, Phase 1 research. No product code was changed to produce this document.
**Date:** 2026-11-05
**Scope:** explain the B7 benchmark numbers (`docs/EVALUATION.md`) from code and data, not from narrative.
**Commits examined:** `e182764` (pre-B1), `7194a1f` (B1), `a4f15e9` (B4), `59329c9` (B7).

> **Bottom line up front.** The jump from 24.05% precision to 100% precision was **not** caused by the
> time split, the generator, the label definition, or a smarter detector. It was caused by removing a
> **degenerate transformer** that emitted an almost constant score and contributed a **+2.5 point
> constant offset** to every account. On the old cohort, 60 of 80 legitimate accounts sat inside a
> 1.7-point band just below the 40 threshold, so that constant offset flipped exactly those 60 accounts.
> The B7 100% precision is real *on that cohort*, but the cohort is detector-aligned and the margin is
> thin. The 64% recall is a genuine ranking weakness relative to the temporal rules alone.

---

## 0. Reproduction method

Historical numbers were reproduced in temporary git worktrees so the product repository was not
modified:

| Worktree | Commit | Purpose |
|---|---|---|
| `%TEMP%\opencode\aegis_e182764` | `e182764` | pre-B1 baseline, B4 2×2 isolation |
| `%TEMP%\opencode\aegis_7194a1f` | `7194a1f` | B1-only check |
| `%TEMP%\opencode\aegis_a4f15e9` | `a4f15e9` | B4 check |
| product repo | `59329c9` | B7 time-split run |

Analysis scripts (`b7_ablation.py`, `transformer_diag.py`, `threshold_diag.py`,
`b7_engine_ablation.py`, `b7_sample_size.py`, `b7_margin.py`) live only in
`%TEMP%\opencode\` and are **not committed**.

---

## 1. (a) Why precision moved from 24.05% to 100%

### 1.1 The exact numbers

All runs use the same cohort generator (`generate_benchmark_dataset(80, 25, seed=42)`,
762 transactions, 105 accounts, 25 mules).

| Commit | What changed | Precision | Recall | FPR | TP | FP | FN | TN |
|---|---|---|---|---|---|---|---|---|
| `e182764` | pre-B1 | 24.05% | 76.00% | 75.00% | 19 | 60 | 6 | 20 |
| `7194a1f` | B1 verification gate | 24.05% | 76.00% | 75.00% | 19 | 60 | 6 | 20 |
| `a4f15e9` | B4 artifact verification + transformer excluded | **100.00%** | 56.00% | **0.00%** | 14 | 0 | 11 | 80 |
| `59329c9` | B7 time split + ranking metrics | **100.00%** | 64.00% | **0.00%** | 16 | 0 | 9 | 80 |

**Fact (reproduced):** B1 alone changed nothing. The entire precision move happens at B4.

### 1.2 2×2 isolation: it is the transformer, not the Isolation Forest

Holding the cohort, generator seed, threshold (composite ≥ 40 or risk level HIGH/CRITICAL) and
label definition constant, and varying only (i) which Isolation Forest artifact is used and
(ii) whether the transformer score is blended:

| Isolation Forest | Transformer | Precision | Recall | FPR | TP | FP | FN |
|---|---|---|---|---|---|---|---|
| old (batch-trained, pre-B4) | **on** | 24.05% | 76.00% | 75.00% | 19 | 60 | 6 |
| old (batch-trained) | off (B4 semantics) | **100.00%** | 76.00% | 0.00% | 19 | 0 | 6 |
| new (verified artifact) | on | 100.00% | 68.00% | 0.00% | 17 | 0 | 8 |
| new (verified artifact) | off (B4) | 100.00% | 56.00% | 0.00% | 14 | 0 | 11 |

Reading the table:

- Turning the transformer **off** with the old IF: FP 60 → 0, recall unchanged at 76%. That is the
  whole precision jump.
- Swapping to the **new** IF: recall 76% → 56% at the same 0 FP. The new IF is more conservative and
  buys precision partly by losing recall.
- Therefore the reported `24.05% → 100%` is a **two-cause** change: (1) transformer removal produced
  the FP collapse, (2) the retrained IF produced the recall drop. The precision gain is not evidence
  that the multi-layer ranking improved.

### 1.3 Root cause: the transformer was degenerate

`ml/temporal/transformer.py` (pre-B4) loads `ml/models/temporal_transformer.pt` in
`_load_or_initialize()`. There is **no** `temporal_transformer_meta.json` in `e182764`
(`Test-Path` → `False`), so the artifact has no provenance. The training entry point,
`train_baseline()`, assigns labels by a proxy rule:

```python
label = 1.0 if len(acc_txs) >= 15 else 0.0
```

then runs 5 epochs of Adam/BCELoss with no validation, no held-out set, and no calibration, and
saves the state dict.

Measured score distribution of that artifact on the cohort:

| Quantity | Legitimate (n=80) | Mule (n=25) |
|---|---|---|
| Transformer score, mean | **50.17** | **50.08** |
| Transformer score, max | 50.6 | 51.0 |
| Share ≥ 50 | **85.0%** | 52.0% |

**Fact:** the transformer output is effectively a constant ≈ 50.1 for every account. It collapsed to
the majority class and carries no discriminative signal.

**Fact:** the pre-B4 blend in `ml/temporal/engine.py` was
`0.65 * rule_score + 0.35 * t_score`, and for `rule_score == 0` it was
`min(20.0, 0.2 * t_score)`. With `t_score ≈ 50`, a legitimate account with no rule hits received
`min(20, 10.04) = 10.04` temporal points instead of 0.

### 1.4 Why +10 temporal points was enough to create 60 false positives

Temporal carries weight 0.25, so the offset is `0.25 × 10.04 = 2.51` composite points. Measured
per-account composite delta on legitimate accounts (transformer on minus transformer off):

- min **+2.40**, median **+2.50**, max **+2.60**

And the legitimate composite distribution without the transformer:

- mean 37.31, p50 38.00, **max 39.20**
- **60 of 80 legitimate accounts lie in [37.5, 40.0)**
- 0 legitimate accounts ≥ 40

So the cohort's legitimate class sits in a **1.7-point band, 0.8 points below the decision
threshold**, and a constant +2.5 offset moves 60 of them across. FPR becomes 60/80 = 75%.

**Inference (high confidence):** the pre-B4 24.05% precision is a threshold artifact, not a ranking
failure. The pipeline's ranking may have been reasonable; the operating point was placed inside the
legitimate score band by a constant noise term.

### 1.5 Was it the time split, the generator, the threshold, the labels, or the test-set size?

| Candidate cause | Verdict | Evidence |
|---|---|---|
| Time split | **No** | `7194a1f` uses the same single-window cohort as `e182764` and still reports 24.05%. The jump happens at `a4f15e9`, before B7 introduced the split. |
| Generator | **No (for this jump)** | The 2×2 uses one generator seed (`seed=42`) and changes only IF artifact and transformer blending. Precision still moves 24.05% → 100%. |
| Threshold | **Contributory, not causal** | Threshold is unchanged at 40. But the cohort is threshold-fragile: 60/80 legitimate accounts are within 2.5 points of it. The threshold did not move; the scores did. |
| Label definition | **No** | `ground_truth[acc] = True/False` is unchanged across all four commits; the prediction predicate (`composite ≥ 40 or risk_level in {HIGH, CRITICAL}`) is also unchanged. |
| Smaller test set | **No** | Cohort size is constant at 105 accounts / 25 mules for all four runs. |
| Bug/leak | **Yes — transformer artifact** | Degenerate constant output, no provenance metadata, proxy labels (`tx_count ≥ 15`) trained on the same synthetic cohort, blended at 35% weight. |

### 1.6 Is the B7 100% precision equally fragile?

Measured on the B7 test window (`seed=1042`, namespace `TE`):

- legitimate composite: mean 28.46, max **35.00**, p95 31.61, 0 accounts ≥ 40
- mule composite: mean 45.56, min 31.90, 16 accounts ≥ 40
- margin from the highest legitimate account to the threshold: **5.0 points**
- 0 legitimate accounts in [37, 40)

**Fact:** B7's 0% FPR has a healthier 5-point margin than pre-B4's 0.8-point margin.
**Inference:** B7 precision is less threshold-fragile than the old run, but it is still one synthetic
draw of 80 legitimate accounts; a 5-point margin on n=80 is not a guarantee.

### 1.7 Leaks and bugs found in (a) — reported, not fixed

1. **Degenerate model in the risk path (critical).** A collapsed transformer with no provenance
   metadata contributed 35% of the temporal score. Any output from it is noise.
2. **Proxy-label training (high).** `label = len(acc_txs) >= 15` trains the model to detect
   "high transaction count", which is also how mule accounts are generated. This is circular even
   before the collapse.
3. **No artifact metadata (high).** The `.pt` file has no companion meta file in `e182764`, so the
   training data, date and label rule cannot be audited.
4. **Train-on-score in the old IF (high).** Pre-B4 `assess_account()` called `self.train(df)` on the
   first account of the batch being scored. The 76% recall of the old IF is therefore an in-batch fit,
   not an out-of-sample result. This is why B4's verified artifact drops recall to 56%.
5. **Dead contextual weight (medium, already documented).** `fuse()` accepts `contextual_score` but the
   orchestrator never passes it, so 0.10 of the weight mass is always zero. Effective maximum
   composite is 90, not 100, and the "contextual layer" in the architecture diagram has no runtime
   implementation. `docs/CLAIMS_REGISTER.md` line 28 already discloses this ("Contextual weight is
   reserved and receives no score").

---

## 2. (b) Why AEGIS (64%) underperforms plain IF (76%) and XGBoost (100%)

### 2.1 The comparison is not apples-to-apples

| Baseline | Training data | Labels | Nature |
|---|---|---|---|
| Plain Isolation Forest | B7 training window only | unsupervised (contamination 0.15) | out-of-sample, unsupervised |
| XGBoost | B7 training window only | **supervised on generated labels** | out-of-sample, but labels are generator outputs |
| AEGIS Multi-Layer | no learned fusion; hand-set weights | none | rule + artifact + hand weights |

**Fact:** XGBoost at 100% is a supervised upper bound on labels that the generator produced. It
learns the generator, not fraud. It is not a deployable comparator for unlabelled bank data.
**Fact:** plain IF at 76% is a legitimate unsupervised baseline on the same test window.

So the honest framing is: **AEGIS fusion (64%) is 12 points worse than its own best single component
(temporal rules, 76%) and 12 points worse than plain IF (76%) on the same window.** That is the
finding to explain, and the ablation below does explain it.

### 2.2 Per-engine ablation, B7 test window (threshold 40)

| Detector | Precision | Recall | F1 | PR-AUC | FPR | P@25 | TP | FP | FN |
|---|---|---|---|---|---|---|---|---|---|
| Temporal rules | 100.00% | **76.00%** | 0.8636 | **1.0000** | 0.00% | 1.0000 | 19 | 0 | 6 |
| Behavioral IF (verified) | 31.48% | 68.00% | 0.4304 | 0.6265 | 46.25% | 0.5600 | 17 | 37 | 8 |
| Graph topology | 15.66% | 52.00% | 0.2407 | 0.3981 | 87.50% | 0.2400 | 13 | 70 | 12 |
| Threat memory | 100.00% | 76.00% | 0.8636 | 0.8171 | 0.00% | 0.7600 | 19 | 0 | 6 |
| **Current fusion** (0.25/0.25/0.30/0.10) | 100.00% | **64.00%** | 0.7805 | 0.9804 | 0.00% | 0.9200 | 16 | 0 | 9 |
| Learned logistic (fit on train) | 100.00% | 100.00% | 1.0000 | 1.0000 | 0.00% | 1.0000 | 25 | 0 | 0 |
| Grid-tuned weights (fit on train) | 100.00% | 76.00% | 0.8636 | 1.0000 | 0.00% | 1.0000 | 19 | 0 | 6 |

Fixed equal-weight combinations (diagnostic only, not tuned):

| Combination | Precision | Recall | PR-AUC | FPR | TP | FP |
|---|---|---|---|---|---|---|
| temporal + behavioral | 100.00% | 76.00% | 1.0000 | 0.00% | 19 | 0 |
| temporal + graph | 100.00% | 52.00% | 0.8232 | 0.00% | 13 | 0 |
| temporal + threat | 100.00% | 76.00% | 1.0000 | 0.00% | 19 | 0 |
| behavioral + graph | 21.98% | 80.00% | 0.4051 | 88.75% | 20 | 71 |
| temporal + behavioral + graph | 95.45% | 84.00% | 0.9630 | 1.25% | 21 | 1 |
| temporal + behavioral + threat | 100.00% | 76.00% | 1.0000 | 0.00% | 19 | 0 |
| all four equal | 100.00% | 76.00% | 0.9898 | 0.00% | 19 | 0 |

**Facts from the table:**

- **Every combination that includes graph loses recall relative to temporal alone**, except
  `temporal+behavioral+graph` which gains 2 TP and 1 FP. The current 30% graph weight costs
  3 mules (19 → 16 TP) with no precision benefit.
- **`behavioral+graph` is the worst pair** (21.98% precision, 88.75% FPR): both scores are higher for
  legitimate accounts than for mules on this cohort, so they reinforce each other in the wrong
  direction.
- **`all_four_equal` beats the production weights** (76% vs 64% recall, same 100% precision). The
  hand-set 0.30 graph weight is worse than equal weighting.
- **`temporal+behavioral` and `temporal+threat` both match temporal alone exactly.** Behavioral and
  threat memory add no recall on this cohort once temporal is present.

### 2.3 Why graph hurts: the score is inverted on this cohort

Test-window score distributions:

| Detector | All mean | Legit mean | Mule mean | Share ≥ 40 |
|---|---|---|---|---|
| Temporal | 11.29 | **0.00** | **47.40** | 18.1% |
| Behavioral | 42.94 | 41.07 | 48.94 | 51.4% |
| Graph | 57.95 | **60.62** | **49.40** | 79.0% |
| Threat memory | 15.87 | **0.00** | **66.66** | 18.1% |

**Fact:** graph score is **higher for legitimate accounts (60.62) than for mules (49.40)**. Graph alone
flags 70 of 80 legitimate accounts.

**Inference (high confidence):** the graph rules reward high in-degree/out-degree and cycles. The
generator gives legitimate accounts a star topology (salary from 5 employers, spend to 15 merchants),
which produces high degree; mule accounts are generated as short pass-through chains with lower
degree. The graph layer is measuring "connectedness", and on this cohort connectedness is a
legitimate-account property. This is a **generator/topology mismatch**, not necessarily a graph-method
failure — but it is fatal to the current 30% weight.

### 2.4 Why temporal rules are perfect (and why that is a warning, not a win)

**Fact:** temporal rules separate the classes perfectly on the test window: legitimate mean 0.00, mule
mean 47.40, PR-AUC 1.0000, zero false positives at threshold 40.

**Fact:** `generate_benchmark_dataset()` constructs mule accounts with structured fan-in, rapid
pass-through and high velocity — the exact patterns the temporal rules test for. The mule generator
and the detector share a specification.

**Inference:** PR-AUC 1.0 is a **circularity leak**, not evidence of rule quality. It is the single
most important caveat in the B7 report, because every fusion result inherits it.

### 2.5 Why the learned logistic fusion reaching 100% is not a win

Logistic regression fit on the training window, evaluated on test:

- coefficients: temporal **+0.3895**, behavioral −0.0412, graph −0.1399, threat +0.0430
- test: precision 100%, recall **100%**, PR-AUC 1.0000, 25/25 TP

**Fact:** the model achieves 100% recall with 0 FP.

**Inference (high confidence):** this is not a modelling breakthrough. Temporal and threat scores are
**exactly 0.00 for every legitimate account** and strictly positive for most mules, so a linear model
can place a separating hyperplane trivially. The 100% is a restatement of the generator leak in
§2.4, with extra parameters. It must not be reported as a fusion improvement.

The **grid-tuned weights** result is more informative because it is constrained: the best
train-PR-AUC weights are **temporal 0.1, behavioral 0.1, graph 0.0, threat 0.8**, giving test
100% / 76%. That is the same as temporal alone. Tuning on train independently discovers that **graph
should receive zero weight** and that temporal/threat are redundant.

### 2.6 Direct answer to "why does fusion lose to plain IF"

1. **The graph weight is harmful and large.** 30% of the score is an inverted signal; it costs 3 TP
   and buys nothing. This alone explains most of the 64% vs 76% gap.
2. **The fusion is a fixed weighted sum, not a calibrated combination.** There is no per-detector
   reliability estimate, no score normalization, and no learned stacking. Scores on different scales
   (temporal 0–65, behavioral 41–63, graph 49–70, threat 0–92) are added with hand-set weights, so the
   detector with the largest numeric range (graph) dominates.
3. **Behavioral and threat are redundant with temporal on this cohort.** Adding them cannot raise
   recall above temporal's 76% and can only dilute it.
4. **Plain IF is not actually "one model" in the same sense.** It is a single 8-feature unsupervised
   model; AEGIS is a fixed sum of four heterogeneous heuristics with no calibration. More layers only
   help if each layer adds independent, calibrated evidence. Here two layers add no recall and one is
   inverted.

**Conclusion:** on this cohort, AEGIS < plain IF is a **fusion-design failure plus a graph/cohort
mismatch**, not evidence that multi-layer detection is intrinsically worse. The correct test of the
multi-layer hypothesis requires a cohort where graph and behavioral signals are not redundant with
temporal rules.

---

## 3. (c) Sample size: 64% vs 76% recall at 95% confidence

### 3.1 What the current test window can and cannot say

Wilson 95% confidence intervals at n = 25 mules:

| Detector | Recall | 95% CI |
|---|---|---|
| AEGIS | 16/25 = 64% | **44.5% – 79.8%** |
| Plain IF | 19/25 = 76% | **56.6% – 88.5%** |
| XGBoost | 25/25 = 100% | **86.7% – 100.0%** |

**Fact:** the AEGIS and plain-IF intervals overlap heavily (44.5–79.8 vs 56.6–88.5). The observed
12-point gap is **not statistically distinguishable** at n=25.

### 3.2 Required sample size

Two-proportion z-test, two-sided α = 0.05, equal groups, p₁ = 0.64, p₂ = 0.76:

| Power | Mules per arm | Total mules | Total accounts at 25% mule prevalence |
|---|---|---|---|
| 80% | **228** | 455 | **≈ 911** |
| 90% | **304** | 609 | **≈ 1,218** |

So to distinguish 64% from 76% recall with 95% confidence and 80% power, you need **about 228 mules
per arm, roughly 455 mules in total, or ~900–1,200 accounts at a 25% mule rate**. The current 25
mules is roughly **one-ninth** of the required sample.

### 3.3 What is detectable at n=25

Minimum detectable difference at 25 per group, 80% power:

| Difference | Mules needed per arm |
|---|---|
| 10 pp | 330 |
| 12 pp | 229 |
| 15 pp | 147 |
| 20 pp | 82 |
| 25 pp | 53 |
| 30 pp | 37 |

At n=25 you can only reliably detect differences of roughly **30 percentage points or more**. The
64% vs 76% question is unanswerable at this sample size.

### 3.4 Paired framing (McNemar) is more efficient — but still underpowered

Because both detectors score the same 25 mules, a paired test is the correct design. Only discordant
mules carry information. Required mules for 80% power at α = 0.05:

| Discordant share of mules | Mules needed |
|---|---|
| 10% | ~33 |
| 15% | ~22 |
| 20% | ~17 |
| 30% | ~11 |

This looks affordable, but the discordant count is the binding constraint. With 25 mules, if only
3–5 mules differ between AEGIS and plain IF, McNemar's exact test cannot reach significance. **Report
the discordant counts explicitly** (AEGIS-only TP vs IF-only TP) in every future evaluation; the
marginal recalls hide the pairing.

### 3.5 Practical recommendation

- Do **not** claim AEGIS is worse than IF, or better, from n=25. Claim only "not distinguishable".
- For Phase 2, target **≥ 200 mules** (paired design) before making any ranking claim.
- Always report Wilson or bootstrap CIs, PR-AUC, and precision@k alongside point estimates.
- Keep the paired McNemar table in the report even when underpowered; it shows the direction and
  size of disagreement.

---

## 4. (d) Latency: why Graph (~99 ms) and Verification (~65 ms) dominate

### 4.1 Measurement semantics

**Fact:** `docs/EVALUATION.md` states "Latency is measured per account with `time.monotonic()` inside
the orchestrator." Each of the 105 accounts is timed independently, and the reported mean 370.21 ms is
the arithmetic mean of 105 per-account durations. Total wall-clock for the cohort is therefore
approximately `105 × 370 ms ≈ 38.9 s`, not 370 ms.

**Fact:** stage rows in the report have `n = 105` each. They are per-account stage durations, not
batch durations.

### 4.2 Graph: 98.98 ms mean — full graph rebuild per account

`FinancialGraphEngine.analyze_account(account_id, df)` begins with:

```python
if df is not None:
    self.build_graph(df)
```

and `build_graph()` does `self.G.clear()` followed by `for _, row in df.iterrows()` over **all 762
transactions**, rebuilding every edge, every weight, and every per-edge transaction list.

**Fact:** the graph is rebuilt **once per account**, so the cohort performs
`105 × 762 = 80,010` `iterrows()` row constructions plus 105 full NetworkX graph rebuilds, to answer
105 questions about a graph that does not change between accounts.

**Fact:** this is `O(N × T)` where N = accounts and T = transactions. It is not a per-batch cost.

**Inference (high confidence):** the 98.98 ms is almost entirely redundant work. Building the graph
once per batch and reusing it would reduce graph cost by a factor of ~N (105× on this cohort), leaving
only the per-account degree/cycle queries. This is the single largest and cheapest latency win
available, and it does not require a new graph database.

Secondary cost inside the same stage: `_find_target_cycles()` runs a bounded DFS per account
(`max_len=5`, `max_count=3`) over the rebuilt graph. That part is genuinely per-account and should
remain, but it should run on a shared graph.

### 4.3 Verification: 65.15 ms mean — transaction map rebuilt per account, twice

`FormalVerificationEngine.verify_evidence()` calls:

```python
tx_map = self._build_tx_map(df)
```

and `_build_tx_map()` is:

```python
return {str(row["transaction_id"]): row for _, row in df.iterrows()}
```

**Fact:** this builds a 762-entry dict from a full `iterrows()` pass **for every account**. That is
another `105 × 762 = 80,010` row constructions.

**Fact:** `verify_llm_claims()` also calls `_build_tx_map(df)` (line 293). It runs per account in the
narrative stage, so the map can be built **twice per account** — up to `2 × 105 × 762 = 160,020` row
constructions per cohort.

**Inference (high confidence):** like graph, this is `O(N × T)` for an `O(T)` object. Build the map
once per batch (or index it as a dict keyed by transaction id at ingestion) and pass it in.

### 4.4 Where the remaining ~206 ms goes

Total mean 370.21 ms minus graph 98.98 minus verification 65.15 leaves **206.08 ms** across the other
ten stages, including preprocessing, temporal rules, behavioral IF + feature extraction, threat-memory
search, SHAP, LLM narrative and dossier assembly.

**Unknown / needs measurement:** the report does not break out SHAP, LLM narrative or dossier
assembly separately in the excerpt reviewed. Before Phase 2 optimization, capture a full per-stage
table with `n`, mean, p50, p95, p99 for all 12 stages from `config/pipeline_stages.json`. Do not guess
which of the remaining stages dominates.

### 4.5 Latency conclusion

| Stage | Mean | Cause | Complexity | Fix class |
|---|---|---|---|---|
| Graph | 98.98 ms | `build_graph(df)` inside `analyze_account()` | O(N × T) | Build once per batch |
| Verification | 65.15 ms | `_build_tx_map(df)` per account, possibly twice | O(N × T) | Build/index once per batch |
| Other 10 stages | ~206 ms | not yet broken out | unknown | measure first |

**Fact:** both dominant stages are algorithmic redundancy, not model inference cost. Neither requires
a graph database, a faster CPU, or a smaller model to fix.
**Inference:** fixing the two `O(N × T)` loops should take the per-account mean well below 200 ms on
this cohort without changing any detection logic. That is an engineering claim to be verified by
measurement in Phase 2, not a promise.

---

## 5. Consolidated list of leaks, bugs and invalid comparisons

Reported here; **not fixed in Phase 1**.

| # | Severity | Finding | Where | Effect on B7 numbers |
|---|---|---|---|---|
| 1 | Critical | Transformer emitted a near-constant ≈ 50.1 for all accounts | `ml/temporal/transformer.py` (`e182764`) | Caused 60 FP and the 24.05% precision |
| 2 | Critical | Proxy labels `tx_count ≥ 15` used to train the transformer on the same generator | `train_baseline()` | Circular; model learned generator volume, then collapsed |
| 3 | High | Transformer artifact has no provenance metadata | `ml/models/` at `e182764` | Cannot audit what it was trained on |
| 4 | High | Old IF trained on the batch being scored | `assess_account()` at `e182764` | Inflated old-IF recall to 76%; B4's 56% is the honest number |
| 5 | High | Graph score is inverted on the B7 cohort (legit 60.62 > mule 49.40) | `ml/graph/engine.py` + generator topology | 30% weight costs 3 TP; graph alone has 87.5% FPR |
| 6 | High | Mule generator is written to match detector rules | `scripts/evaluate_pipeline.py` | Temporal PR-AUC 1.0 and threat-memory separation are circular |
| 7 | High | XGBoost 100% is supervised on generated labels | `scripts/evaluate_pipeline.py` | Not a valid production comparator |
| 8 | Medium | Learned logistic 100% exploits perfect separability | ablation only | Must not be reported as a fusion win |
| 9 | Medium | "Time split" uses disjoint account namespaces and two generator seeds | `generate_benchmark_dataset(..., namespace=...)` | Tests generator variance, not temporal drift on a stable population |
| 10 | Medium | `contextual_score` never passed; 0.10 weight always zero | `pipeline_orchestrator.py` line 289 | Effective max composite is 90; threshold 40 = 44% of live max |
| 11 | Medium | Verification map rebuilt per account, up to twice | `ml/verification/engine.py` | 65.15 ms/account of redundant work |
| 12 | Low | Graph rebuilt per account | `ml/graph/engine.py` | 98.98 ms/account of redundant work |

---

## 6. What this means for the research phase

The B7 numbers cannot be used to argue that multi-layer fusion beats a single model, and they cannot
be used to argue that it loses either — the cohort is too small, too aligned, and too threshold-
fragile. What they *can* support is a set of concrete engineering and evaluation conclusions:

1. **Fix the evaluation cohort before tuning the model.** An evasive generator that does not share
   the detector's specification is the highest-value change (Topic 2).
2. **Normalize and calibrate before fusing.** The current weighted sum lets graph dominate by scale
   and by weight; graph should not receive 30% without a reliability estimate (Topic 1).
3. **Fix the two `O(N × T)` loops.** They are the dominant latency and the cheapest win (Topic 6).
4. **Never report point estimates at n=25.** Use CIs, PR-AUC, P@k and paired McNemar (Topic 2).
5. **Treat the transformer as untrained.** Either train it with real labels and a proper split, or
   replace it with gradient boosting, or keep it experimental and out of the score (Topic 1).

---

## 7. Open questions raised by this analysis

1. What was `temporal_transformer.pt` actually trained on, and when? No metadata exists. *(Only the
   author can answer.)*
2. Was the pre-B4 IF ever intended to train on the evaluation batch, or was that a cold-start
   accident? *(Only the author can answer.)*
3. Is the star topology in the legitimate generator meant to represent real retail accounts, or was it
   chosen for convenience? It is the direct cause of the graph inversion. *(Only the author can
   answer.)*
4. Which real bank data, if any, will be available for Phase 2, and at what mule prevalence? Sample
   size depends on it. *(Only a target bank can answer.)*
5. Is the 40 threshold a business alert-budget decision or an arbitrary constant? *(Requires bank
   input; see Topic 3 and SUMMARY.)*
