# 01 — Money-Mule Detection: State of the Art and Fusion Design

**Status:** Phase 1 research note. No product code changed.
**Date:** 2026-11-05
**Question:** what does the published evidence actually support about detecting money-mule accounts, and what should AEGIS's fusion layer look like given the B7 findings in `00_B7_ANALYSIS.md`?

**Reading convention**

- **Fact** — stated in a source, with a link and date.
- **Inference** — my reasoning from facts; could be wrong.
- **Unknown** — no source found, or `NOT FOUND`.

> **Bottom line.** The literature has converged on one strong claim: mule detection is an
> **account-level relational problem**, and graph-based models beat tabular tree ensembles at the
> deep end of the alert queue. The best public evidence (RBIH NFPC, Oct 2026) reports nine in ten
> held-out mules at 83% precision and a 0.5% false-alarm rate, and explicitly notes that XGBoost and
> LightGBM lead in the first hundred alerts but lose precision deeper in the queue. That is the
> opposite of AEGIS's current behaviour, where the graph layer is inverted and the tree/rule layers
> carry the score. The fix is not "add more graph weight" — it is to **calibrate each detector, make
> graph features relative to peer groups, and learn the fusion weights out-of-time**, with graph
> weight allowed to be zero.

---

## 1. What the task actually is

**Fact.** Most fraud-detection research classifies *transactions*; mule detection classifies
*accounts*. The RBIH study states this explicitly: "most research classifies transactions rather
than accounts, recovering account-level risk only by aggregating afterwards. We instead score the
account directly" — arXiv:2610.21314, 15 Oct 2026,
<https://arxiv.org/abs/2610.21314>.

**Fact.** What marks an account as a mule is not any single transfer but "the counterparties and
addresses its network shares, and in the shape of its activity over time" — same source.

**Inference.** AEGIS is architecturally on the right side of this distinction: `run_account_investigation()`
scores an account, and the graph/behavioural/temporal engines all produce account-level evidence.
The failure in B7 is therefore not "wrong task framing", it is "wrong evidence weighting and a
cohort whose graph signal is label-correlated in the wrong direction".

**Unknown.** There is no public, peer-reviewed, India-specific mule-detection benchmark with a
stable train/test protocol. The RBIH dataset is described in one paper and is not publicly
downloadable as far as I could verify.

---

## 2. Evidence table

All metrics below are **as reported by the authors**. They are not reproduced here, and none of them
are comparable to AEGIS's B7 numbers, because the cohorts, label definitions and prevalence differ.

| Source | Date | Data | Method | Reported result | Notes |
|---|---|---|---|---|---|
| *Money-Mule Detection as a Relational Learning Problem* — arXiv:2610.21314 <https://arxiv.org/abs/2610.21314> | 15 Oct 2026 | RBIH NFPC retail banking, 5 years, **400M transactions, 94,063 labelled accounts, 2.6% mules** | HeteroGraphSAGE over the bank's relational schema (rows = nodes, foreign keys = edges), per-column encoders, relative-time encoding, multi-hop neighbourhood **restricted to rows predating each account's pre-flag cutoff** | **9 in 10 held-out mules at 83% precision, 0.5% false-alarm rate**; 115 more mules than the strongest tree ensemble on identical labels/splits/cutoffs | Compares against RelGNN, XGBoost, LightGBM, CatBoost. States tree models lead in the first 100 alerts but graph models hold precision deep into the queue. |
| *Detection, Attribution, Narration* — arXiv:2607.17586 <https://arxiv.org/abs/2607.17586> | 20 Jul 2026 | Production deployment (bank not named in abstract) | LightGBM on **280 engineered features** (transaction, demographics, network topology, temporal) → **TreeSHAP** attribution → **LLM narrative** | **Yield rate 89%, up from 61%** under the incumbent rule-based system | Evaluated across three open-weight LLM families; explanation quality assessed by analyst feedback. This is the closest published analogue to AEGIS's architecture. |
| *Representation Learning on Large Non-Bipartite Transaction Networks using GraphSAGE* — arXiv:2509.12255 <https://arxiv.org/abs/2509.12255> | 12 Sep 2025 | Anonymised bank customer–merchant transactions | Inductive GraphSAGE node embeddings | Embedding clusters align with geographic and demographic attributes; useful for downstream classification | Exploratory. Does not report mule-level precision/recall. |
| *Graph Neural Networks for Financial Fraud Detection: A Review* — arXiv:2411.05815 <https://arxiv.org/abs/2411.05815> | 1 Nov 2024 | Literature review | Unified framework for GNN fraud detection | Concludes GNNs "significantly outperform traditional fraud detection methods" at capturing relational patterns | Review-level claim; not a benchmark. |
| *Alleviating the Inconsistency Problem…* (GraphConsis) — arXiv:2005.00625 <https://arxiv.org/abs/2005.00625> | 1 May 2020 | Benchmark fraud graphs | GNN with context/feature/relation consistency handling | Shows naive neighbour aggregation is hurt by context, feature and relation inconsistency | Directly relevant: mule accounts deliberately connect to legitimate accounts, so neighbour aggregation is *expected* to be noisy. |
| *Inductive Representation Learning on Large Graphs* (GraphSAGE) — arXiv:1706.02216 <https://arxiv.org/abs/1706.02216> | 7 Jun 2017 | Citation/product graphs | Inductive neighbour sampling + aggregation | Generalises to unseen nodes | The reason GraphSAGE-family models are deployable in banking: new accounts appear daily. |
| *Temporal Graph Networks for Graph Anomaly Detection in Financial Networks* — arXiv:2404.00060 <https://arxiv.org/abs/2404.00060> | 27 Mar 2024 | Financial transaction network | Temporal Graph Networks (TGN) | Frames fraud detection as dynamic edge prediction | Supports time-aware modelling, but no mule-specific benchmark. |
| *The Shape of Money Laundering* (Elliptic2) — arXiv:2404.19109 <https://arxiv.org/abs/2404.19109> | 29 Apr 2024 | **122K labelled subgraphs** of Bitcoin clusters, 49M node clusters, 196M edges | Subgraph representation learning | Argues AML is inherently a subgraph problem | Blockchain, not bank accounts. Useful for method, not for prevalence. |
| *Fraud Detection via Bayesian Positive-Unlabeled Learning…* — arXiv:2609.38586 <https://arxiv.org/abs/2609.38586> | 29 Sep 2026 | Greek energy-market firms (tax fraud) | Bayesian GP + multilayer network, PU labels, non-detection probability | Derives identification bounds for the non-detection rate | Not mule detection. Included because it is the cleanest recent treatment of "confirmed fraud labels are a biased sample". |
| *SAGE: Scalable Automatic Gating Ensemble…* — arXiv:2605.20157 <https://arxiv.org/abs/2605.20157> | 19 May 2026 | Music-streaming fraud | Gating ensemble + confident negative harvesting | Adaptive precision/recall trade-off | Not mule detection. Included for the negative-harvesting idea. |

### 2.1 What the table supports

**Fact.** Account-level relational models are the only published approach that reports strong
precision *deep into the alert queue* on a large real bank dataset (arXiv:2610.21314).

**Fact.** Tree ensembles are competitive at the top of the queue. The same paper: "XGBoost and
LightGBM lead across the first hundred alerts, but only the graph models hold their precision deep
into the queue."

**Inference.** The practical implication is a **two-regime** design: a cheap tabular/rule model for
the top of the queue (analyst triage) and a relational model for the long tail. AEGIS currently
mixes both into one weighted sum and therefore gets neither regime's advantage.

**Fact.** The RBIH study avoids the most common leak in this literature by restricting each
account's neighbourhood to rows that predate its own flag cutoff. That is a *per-account temporal
cutoff*, not a single global train/test date.

**Inference (high confidence).** AEGIS's B7 "time split" (disjoint namespaces, two generator seeds)
does not implement a per-account cutoff. On real data this would leak: an account flagged in March
would be scored using April transactions. This is a design gap to close before any bank pilot.

**Fact.** The production pipeline in arXiv:2607.17586 reports a yield-rate improvement from 61% to
89% with LightGBM + TreeSHAP + LLM narration. It does **not** report recall, false-positive rate, or
the base rate.

**Inference.** "Yield rate" is an analyst-productivity metric, not a detection metric. It is
evidence that explanations help analysts, not evidence that the detector is accurate. AEGIS should
not cite 89% as a detection benchmark.

---

## 3. Where AEGIS sits relative to the literature

| AEGIS engine | Closest literature analogue | Gap |
|---|---|---|
| `ml/temporal/engine.py` (rules) | Hand-crafted transaction-pattern rules; the "incumbent rule-based system" in arXiv:2607.17586 | Rules are the baseline the literature is trying to beat, not the ceiling. AEGIS currently gets its best recall from rules. |
| `ml/behavioral/detector.py` (Isolation Forest) | Tabular anomaly detection | Unsupervised IF is a legitimate baseline; it is not a mule-specific model. |
| `ml/graph/engine.py` (fan-in/out, cycles, conduits) | GraphSAGE / HeteroGraphSAGE in arXiv:2610.21314 | AEGIS uses **hand-written topology rules**, not learned embeddings. That is a 2015-era graph layer applied to a 2026 problem. |
| `ml/threat_memory/store.py` | Case-based reasoning / known-fraud lookup | No public analogue found. **Unknown** whether retrieval-based threat memory generalises. |
| `ml/fusion/engine.py` | Late fusion / stacking | Fixed hand weights, no calibration, no learned stacking. The literature uses learned models or per-detector reliability. |
| `ml/verification/engine.py` | Evidence grounding / claim checking | Close in spirit to arXiv:2607.17586's attribution layer, but AEGIS verifies rule citations rather than model attributions. |

**Inference.** AEGIS's architecture is defensible as a *product* (evidence, verification, narrative)
but its *detection core* is behind the published state of the art by roughly one model generation:
rule graph instead of learned graph, fixed weights instead of calibrated fusion.

---

## 4. Why the current fusion loses — restated from B7

From `00_B7_ANALYSIS.md` §2, on the B7 test window:

| Detector | Recall | PR-AUC | FPR | Problem |
|---|---|---|---|---|
| Temporal rules | 76% | 1.0000 | 0% | Perfect separation is a generator artifact |
| Behavioral IF | 68% | 0.6265 | 46.25% | Scores legit higher than expected |
| Graph | 52% | 0.3981 | 87.5% | **Inverted**: legit mean 60.62 > mule mean 49.40 |
| Threat memory | 76% | 0.8171 | 0% | Redundant with temporal |
| Current fusion | **64%** | 0.9804 | 0% | 30% graph weight costs 3 TP |

**Fact.** Every equal-weight combination containing graph except one loses recall relative to
temporal alone; `all_four_equal` (76%) beats the production weights (64%).

**Inference.** The production weights are not just suboptimal, they are *worse than doing nothing
clever*. That is a strong signal that the weights were never fitted to any held-out data.

### 4.1 Three independent causes, three different fixes

| Cause | Evidence | Fix | Effort |
|---|---|---|---|
| **Scale dominance** — graph scores span 49–70, temporal 0–65, threat 0–92; a fixed weighted sum lets the widest, highest-mean detector dominate | B7 distributions, §2.3 | Normalise each detector to a calibrated probability (isotonic/Platt) before combining | Medium |
| **Inverted graph signal** — degree is a legitimate-account property on this cohort | legit 60.62 vs mule 49.40 | Make graph features **relative to a peer group** (degree vs cohort median for similar account age/type), and allow weight 0 | Medium |
| **Redundancy** — behavioural and threat add no recall once temporal is present | `temporal+behavioral` = `temporal+threat` = `temporal` = 76% | Use diversity-aware selection (correlation pruning) before fusion | Low |

---

## 5. Fusion designs, ranked

### Option A — Learned stacking on out-of-time data (recommended)

**Design.** Fit a logistic regression (or shallow GBM) on detector scores that have first been
calibrated to probabilities. Train on a window strictly before the evaluation window. Include
detector × account-age interactions. Constrain coefficients to be non-negative only if domain
knowledge justifies it; otherwise let graph go to zero.

**Evidence for.** The RBIH study shows learned relational models hold precision deep in the queue;
the B7 grid search already discovers `graph weight = 0.0` and `temporal 0.1 / threat 0.8` when tuned
on train. That is a learned stacking result in miniature.

**Risk.** With 105 accounts, a learned stack will overfit exactly as the B7 logistic did (100%
recall by exploiting perfect separability). **It is not safe until the cohort is larger and harder**
(see Topic 2). This is the single most important dependency.

### Option B — Calibrated noisy-OR / Bayesian evidence combination

**Design.** Convert each detector to `P(mule | detector)` via isotonic regression on a validation
window, then combine as `1 - Π(1 - p_i * r_i)` where `r_i` is a reliability factor.

**Evidence for.** Standard calibration theory; the review arXiv:2411.05815 notes GNNs capture
relational signal that tabular models miss, so independent evidence exists in principle.

**Risk.** Assumes conditional independence of detectors. Temporal rules and threat memory are
plainly not independent on the B7 cohort (both 76% recall, both exactly 0 on legitimate accounts).
Noisy-OR will double-count them.

### Option C — Rank-based fusion with alert budget

**Design.** Convert each detector to a percentile within the scored batch, combine by rank, and cut
at the bank's alert budget (e.g. top 200 accounts/day) rather than a fixed score of 40.

**Evidence for.** Directly addresses the B7 finding that threshold 40 is 44% of the live maximum and
that the legitimate band sits 0.8–5 points below it. Alert-budget framing is how bank ops actually
works.

**Risk.** Rank fusion is batch-dependent: an account's score changes if the batch composition
changes. Needs a stable reference distribution.

### Option D — Replace rule-graph with learned graph embeddings

**Design.** HeteroGraphSAGE or TGN over the transaction graph, node = account, edges = transfers,
features = amount/velocity/recency, trained with PU learning or weak labels.

**Evidence for.** arXiv:2610.21314 is the strongest public result; arXiv:1706.02216 establishes
inductiveness; arXiv:2404.00060 supports temporal edges.

**Risk.** High effort, needs a graph store, needs labels, and on AEGIS's current synthetic cohort
would learn the generator's topology (the same trap as the transformer). **Do not start here.**

### Option E — Keep rules, add peer-relative graph features

**Design.** Keep `ml/graph/engine.py` but replace absolute degree thresholds with z-scores against
a peer cohort (same account-age bucket, same product type). Score fan-in *relative to expected*.

**Evidence for.** The B7 inversion is a baseline-rate problem: legitimate accounts in the generator
have a star topology with high degree. Relative features remove the baseline.

**Risk.** Needs a peer-cohort definition. On real data, "expected degree" varies by segment; a bad
peer definition can invert the signal again.

### Recommendation

1. **Now:** Option E + Option C. Cheap, testable, no new infrastructure, directly targets the two
   measured defects.
2. **After the cohort is fixed (Topic 2):** Option A, with graph weight allowed to be zero.
3. **Only with real bank data and labels:** Option D.

---

## 6. Detection signals the literature says matter and AEGIS does not yet use

**Fact.** arXiv:2610.21314 builds features from "counterparties and addresses its network shares,
and the shape of its activity over time", using the bank's relational schema directly.

**Fact.** arXiv:2607.17586 uses 280 engineered features spanning "transaction patterns, account
demographics, network topology, and temporal behaviour".

**Inference.** AEGIS's feature set is narrower. Candidate additions, all offline-feasible:

| Signal | Why | AEGIS module |
|---|---|---|
| **Counterparty novelty rate** — share of first-seen counterparties in last N days | Mule accounts receive from many new senders, then drain | `ml/graph/engine.py` or a new feature builder |
| **Pass-through ratio** — outflow within 24h of inflow | Core mule behaviour; AEGIS has velocity rules but not a ratio | `ml/temporal/engine.py` |
| **Dormancy-then-burst** | Accounts opened, left idle, then used | `ml/temporal/engine.py` |
| **Device / IP sharing across accounts** | Strong mule-network signal in industry practice | Not implemented; would need data AEGIS may not receive |
| **Peer-relative degree** | Removes the B7 inversion | `ml/graph/engine.py` |
| **Structuring near reporting thresholds** | India-specific (PMLA ₹10 lakh cash) | `ml/temporal/engine.py` |
| **Beneficiary diversity vs account age** | New account with many beneficiaries is suspicious | `ml/behavioral/detector.py` features |

**Unknown.** Whether the target bank will supply device/IP data. Without it, the strongest industry
signals are unavailable. This is an open question for the bank (see `SUMMARY.md`).

---

## 7. Evaluation requirements implied by the literature

**Fact.** arXiv:2610.21314 reports precision, false-alarm rate, and *recall at a fixed alert budget*
("115 more mules than the strongest tree ensemble given the same evidence"). It also uses a
per-account pre-flag cutoff.

**Fact.** arXiv:2607.17586 reports a production yield rate, not recall.

**Inference.** AEGIS should report, at minimum:

1. Precision / recall / FPR at the operating threshold.
2. PR-AUC (already done in B7).
3. Precision@k for k ∈ {25, 100, 500} — this is the metric that separates tree from graph models.
4. Recall at fixed alert budget, per segment.
5. Per-account temporal cutoff, not just a global split.
6. Paired McNemar counts against each baseline (see `00_B7_ANALYSIS.md` §3.4).

B7 has (1), (2) and a version of (3) at k=25. It lacks (4), (5) and (6).

---

## 8. What would change my mind

- If a bank pilot shows graph degree is *positively* associated with mules (the opposite of B7),
  Option E's peer-relative correction is unnecessary and the graph weight should rise.
- If PU learning on unlabelled data recovers the RBIH result at AEGIS's scale, Option D becomes
  urgent rather than later.
- If the 89% yield in arXiv:2607.17586 does not replicate, the LLM-narration value proposition is
  weaker than it looks (Topic 5).

---

## 9. Open questions (Topic 1)

1. What is the target bank's mule prevalence? Sample size and threshold both depend on it.
2. Will the bank provide device/IP/beneficiary data, or only transaction rows?
3. Is there an internal confirmed-mule label set, and how biased is it toward already-detected typologies?
4. Does the bank already run MuleHunter.AI or an equivalent? If so, AEGIS is a challenger, not a
   primary detector, and the evaluation must be against that incumbent.
5. Is the bank willing to accept a graph weight of zero if the data says so?

---

## 10. Sources

All accessed 2026-11-05.

1. Ahmad, O.; Deodhar, A. *Money-Mule Detection as a Relational Learning Problem: A Study on the
   RBIH NFPC Dataset.* arXiv:2610.21314, 15 Oct 2026. <https://arxiv.org/abs/2610.21314>
2. *Detection, Attribution, Narration: An End-to-End Pipeline for Explainable Money Mule
   Identification.* arXiv:2607.17586, 20 Jul 2026. <https://arxiv.org/abs/2607.17586>
3. *Representation Learning on Large Non-Bipartite Transaction Networks using GraphSAGE.*
   arXiv:2509.12255, 12 Sep 2025. <https://arxiv.org/abs/2509.12255>
4. *Graph Neural Networks for Financial Fraud Detection: A Review.* arXiv:2411.05815, 1 Nov 2024.
   <https://arxiv.org/abs/2411.05815>
5. *Alleviating the Inconsistency Problem of Applying Graph Neural Network to Fraud Detection.*
   arXiv:2005.00625, 1 May 2020. <https://arxiv.org/abs/2005.00625>
6. Hamilton, W. L.; Ying, R.; Leskovec, J. *Inductive Representation Learning on Large Graphs.*
   arXiv:1706.02216, 7 Jun 2017 (v4 10 Sep 2018). <https://arxiv.org/abs/1706.02216>
7. *Temporal Graph Networks for Graph Anomaly Detection in Financial Networks.* arXiv:2404.00060,
   27 Mar 2024. <https://arxiv.org/abs/2404.00060>
8. *The Shape of Money Laundering: Subgraph Representation Learning on the Blockchain with the
   Elliptic2 Dataset.* arXiv:2404.19109, 29 Apr 2024. <https://arxiv.org/abs/2404.19109>
9. *Fraud Detection via Bayesian Positive-Unlabeled Learning with Gaussian Processes and Multilayer
   Networks.* arXiv:2609.38586, 29 Sep 2026. <https://arxiv.org/abs/2609.38586>
10. *SAGE: Scalable Automatic Gating Ensemble for Confident Negative Harvesting in Fraud Detection.*
    arXiv:2605.20157, 19 May 2026. <https://arxiv.org/abs/2605.20157>
