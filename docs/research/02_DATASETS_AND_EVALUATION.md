# 02 — Datasets and Evaluation Protocol

**Status:** Phase 1 research note. No product code changed.
**Date:** 2026-11-05
**Question:** which datasets can AEGIS legitimately learn from, what are their documented traps, and what evaluation protocol would make the next benchmark credible?

**Reading convention:** **Fact** = stated in a linked source; **Inference** = my reasoning; **Unknown** = `NOT FOUND`.

> **Bottom line.** There is no public, India-specific, account-level money-mule dataset. Every public
> option is either synthetic (PaySim, IBM AML, BAF, FiFAR), anonymised and transaction-level
> (creditcardfraud), or blockchain (Elliptic2). The B7 cohort is synthetic *and* generated from the
> same specification as the detector, which is why temporal PR-AUC is 1.0. The next benchmark must
> (a) separate the generator from the detector specification, (b) use a per-account temporal cutoff,
> and (c) report precision@k and paired tests, not a single point estimate at n=25.

---

## 1. What B7 actually measured

**Fact.** `scripts/evaluate_pipeline.py::generate_benchmark_dataset()` builds mule accounts with
structured fan-in, rapid pass-through and high velocity — the patterns `ml/temporal/engine.py` tests
for. Legitimate accounts get a star topology (many employers, many merchants).

**Fact.** On the B7 test window, temporal rules separate the classes perfectly (legitimate mean 0.00,
mule mean 47.40, PR-AUC 1.0000) while graph is inverted (legitimate 60.62, mule 49.40).

**Inference.** This is not a benchmark; it is a **consistency check between two artefacts written by
the same author**. It can catch regressions. It cannot estimate field performance, rank detectors, or
justify a precision/recall claim. Every number in `docs/EVALUATION.md` inherits this limitation, and
the report already says so.

**Unknown.** Whether any part of the generator was derived from real transaction statistics. The
function uses hand-set distributions; I found no citation to a real data source in it.

---

## 2. Public datasets: what exists

| Dataset | Owner / paper | Date | Size | Labels | Prevalence | License | Good for | Fatal trap |
|---|---|---|---|---|---|---|---|---|
| **PaySim** | Lopez-Rojas; Kaggle `ealaxi/paysim1` <https://www.kaggle.com/datasets/ealaxi/paysim1> | 2016 (Kaggle listing) | 493,534,783 bytes; 30 simulated days, 744 hourly steps; "scaled down 1/4 of the original dataset" | Transaction-level fraud flag | Not stated in the listing | **CC BY-SA 4.0** | Mobile-money transaction patterns, velocity, balance-drain typologies | Kaggle note: "Transactions which are detected as fraud are cancelled, so for fraud detection these columns (oldbalanceOrg, newbalanceOrig, oldbalanceDest, newbalanceDest) must not be used." Balances are therefore unusable. |
| **IBM AML (AMLSim / AML-Data)** | IBM; Kaggle `ealtman2019/ibm-transactions-for-anti-money-laundering-aml` <https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml>; repo <https://github.com/IBM/AML-Data> | 2023 | 6 datasets. HI/LI small: 515K/705K accounts, **5M/7M txns**, 5.1K/4.0K laundering, rate 1-in-981 / 1-in-1942. Medium: 2,077K/2,028K accounts, **32M/31M txns**, 35K/16K laundering, 1-in-905 / 1-in-1948. Large: 2,116K/2,064K accounts, **180M/176M txns**, 223K/100K laundering, 1-in-807 / 1-in-1750 | Transaction-level laundering tag; separate list of laundering transactions by 8 AMLSim patterns | 0.10%–0.12% (derived from the table) | Code Apache-2.0; **data CDLA-Sharing-1.0** | Graph structure, layering chains, multi-bank ecosystem, scale testing | Documented: "there are some transactions after the specified date period, and that those transactions are **all laundering**." A naive date split leaks. |
| **Credit Card Fraud** | ULB (Machine Learning Group); Kaggle `mlg-ulb/creditcardfraud` <https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud> | 2013 data; Kaggle listing | 284,807 transactions, **492 frauds (0.172%)**, two days, Sept 2013 | Transaction-level binary | 0.172% | "Database: Open Database, Contents: Database Contents" (ODbL / DbCL) | Imbalanced-classification baselines, calibration | PCA-anonymised features (V1–V28); no account IDs, no graph, no chronology beyond `Time`. Useless for account-level mule work. |
| **Elliptic2** | arXiv:2404.19109 <https://arxiv.org/abs/2404.19109> | 29 Apr 2024 | **122K labelled subgraphs** of Bitcoin clusters; background graph of **49M node clusters and 196M edge transactions** | Subgraph-level illicit/legitimate | Not stated in abstract | **Unknown** (`NOT FOUND` in the abstract; check the dataset page before use) | Subgraph "shape" learning for laundering | Cryptocurrency, not bank accounts. Different entity model, different prevalence, different typologies. |
| **BAF (Bank Account Fraud)** | arXiv:2211.13358 <https://arxiv.org/abs/2211.13358> | 24 Nov 2022 (NeurIPS 2022 Datasets & Benchmarks) | "large-scale" tabular suite, multiple variants with injected bias | Account-opening fraud | Not stated in abstract | **Unknown** | Temporal dynamics, class imbalance, fairness stress tests | **Account-opening** fraud, not mule activity after onboarding. Synthetic-from-real generator; distribution shift is deliberate, not natural. |
| **FiFAR** | arXiv:2312.13218 <https://arxiv.org/abs/2312.13218> | 20 Dec 2023 | Synthetic bank-account fraud dataset + predictions of **50 synthetic analysts**; 300 test scenarios | Account-level fraud + human decisions | Not stated in abstract | **Unknown** (repo: <https://github.com/feedzai/fifar-dataset>) | Learning-to-defer, analyst capacity, alert triage | Synthetic analysts, not real ones. Designed for human-AI teaming, not detector accuracy. |
| **RBIH NFPC** | arXiv:2610.21314 <https://arxiv.org/abs/2610.21314> | 15 Oct 2026 | 5 years, **400M transactions, 94,063 labelled accounts, 2.6% mules** | Account-level confirmed mule | 2.6% | **Not public** (no download link in the abstract) | The closest thing to a real Indian mule benchmark | Not obtainable. Can only be used as a reference point for expected effect sizes. |

### 2.1 What this table means for AEGIS

**Fact.** The only public dataset with account-level mule labels at realistic prevalence is not
available (RBIH).

**Fact.** The public datasets with usable graph structure (IBM AML, Elliptic2) are synthetic or
crypto, and the one with real transactions (creditcardfraud) has no account IDs.

**Inference.** AEGIS cannot acquire a credible *external* mule benchmark today. Therefore:

1. The synthetic cohort must be made **adversarial and detector-independent** (Section 5).
2. Any public-dataset run should be framed as a **method sanity check** (does the pipeline run, does
   graph help on a graph-native dataset), never as mule performance.
3. The only path to a real claim is a bank pilot with a per-account cutoff (Section 4).

---

## 3. Documented leakage traps

These are traps the dataset owners themselves warn about, plus one that follows from AEGIS's code.

### 3.1 IBM AML: post-range transactions are all laundering

**Fact.** The Kaggle description states that a user observed transactions after the specified date
period and that "those transactions are all laundering", with a linked discussion.

**Inference.** If AEGIS splits IBM AML by the documented date range and does not drop the tail, the
test set contains a block of 100%-positive rows. Any model that learns "date > X ⇒ laundering" scores
near-perfectly. This is exactly the class of leak that produced B7's PR-AUC 1.0, in a different form.

**Mitigation.** Drop all rows after the documented range, or treat the tail as a separate
"known-illicit" set and never mix it into evaluation.

### 3.2 PaySim: fraud transactions are cancelled

**Fact.** Kaggle note: detected fraud transactions are cancelled, so the four balance columns must
not be used for fraud detection.

**Inference.** A model trained on PaySim balances learns the cancellation artefact, not fraud. If
AEGIS ever imports PaySim, the preprocessing layer must drop those columns explicitly rather than
rely on the feature extractor to ignore them.

### 3.3 Creditcardfraud: two days, PCA features

**Fact.** The dataset is two days of September 2013 transactions, with V1–V28 as PCA components and
only `Time` and `Amount` untransformed; the owner recommends AUPRC because accuracy is meaningless
at 0.172% prevalence.

**Inference.** It is a good test of *class-imbalance handling and calibration*, and a bad test of
anything temporal or relational. AEGIS's account-level engines cannot consume it without inventing
account IDs, which would be fabrication.

### 3.4 B7: generator–detector coupling

**Fact.** See Section 1.

**Inference.** This is the most severe leak in the project, because it is invisible in the metrics:
the numbers look excellent. It is a *design* leak, not a data leak, and no amount of statistical
correction fixes it.

### 3.5 B7: no per-account cutoff

**Fact.** The RBIH study restricts each account's neighbourhood to rows predating that account's own
pre-flag cutoff "so that no model sees evidence recorded only after the account was flagged"
(arXiv:2610.21314).

**Fact.** AEGIS's B7 split is by namespace and by a 7-day window; it does not compute a per-account
flag date.

**Inference.** On a real bank feed, a single global split is not enough: an account flagged on day 20
must not be scored using day 21–30 rows. This is a required protocol change before any pilot.

### 3.6 Threshold chosen on the evaluation set

**Fact.** B7 uses a fixed composite threshold of 40 everywhere, including in the ablation.

**Inference.** Because the threshold was never selected on a held-out validation window, every
precision/recall number is conditional on an arbitrary constant. The grid-tuned fusion in
`00_B7_ANALYSIS.md` shows the operating point matters more than the model.

---

## 4. Recommended evaluation protocol

This is a proposal, not a standard. It is assembled from the practices the cited datasets and papers
use.

### 4.1 Splitting

| Rule | Rationale | Source |
|---|---|---|
| **Chronological split**, never random | Fraud is non-stationary; random splits leak future behaviour | IBM AML recommends a 60/20/20 chronological division (Kaggle description) |
| **Per-account cutoff** — score account `a` at time `t_a` using only rows with `timestamp < t_a` | Prevents post-flag leakage | arXiv:2610.21314 |
| **Embargo** between train and test (e.g. 7–30 days) | Mule rings persist across adjacent days; a hard boundary with no embargo still shares counterparties | Inference from the same paper's neighbourhood restriction |
| **Disjoint account namespaces** for synthetic cohorts | Prevents the same synthetic account appearing on both sides | B7 already does this |
| **Hold out entire typologies**, not just accounts | Tests generalisation to unseen mule behaviour | Inference; see Section 5.3 |

### 4.2 Threshold selection

1. Select the operating threshold on the **validation** window only.
2. Prefer an **alert-budget** rule: "top k accounts per day" rather than a fixed score. This matches
   bank ops capacity and removes the arbitrary-40 problem.
3. Report the threshold and the budget in every table.

### 4.3 Metrics (minimum set)

| Metric | Why | Current B7 status |
|---|---|---|
| Precision, recall, FPR at the operating point | Basic | Done |
| PR-AUC | Correct for rare positives; the creditcardfraud owner recommends AUPRC | Done |
| **Precision@k** for k ∈ {25, 100, 500} | Separates top-of-queue from deep-queue performance; the RBIH paper's key finding | Only k=25 |
| **Recall at fixed alert budget** | What the bank actually experiences | Missing |
| **Per-segment metrics** (account age, product, region) | Aggregate numbers hide segment failures | Missing |
| **Bootstrap or Wilson CIs** | n=25 cannot support point estimates | Missing in report; computed in `00_B7_ANALYSIS.md` |
| **Paired McNemar counts** | The correct test for two detectors on the same accounts | Missing |
| **Calibration curve / Brier score** | Required before any probability is shown to an analyst | Missing |

**Fact.** At n=25 mules, the 95% Wilson interval for 64% recall is 44.5%–79.8% and for 76% is
56.6%–88.5%; the intervals overlap (`00_B7_ANALYSIS.md` §3.1).

**Fact.** Distinguishing 64% from 76% at 80% power needs ~228 mules per arm, ~455 total, or ~911
accounts at 25% prevalence (`00_B7_ANALYSIS.md` §3.2).

**Inference.** Any new benchmark with fewer than ~200 mules should report "not distinguishable" and
nothing stronger.

### 4.4 Baselines that must be present

1. **Rules only** (temporal engine alone) — the honest floor.
2. **Plain Isolation Forest** on the same features, fit on train only.
3. **Gradient boosting** on the same features, fit on train labels — labelled explicitly as a
   *supervised upper bound*, not a deployable comparator.
4. **AEGIS fusion**.
5. **AEGIS fusion with graph weight forced to 0** — the ablation that isolates the graph layer.

**Fact.** B7 has all five in some form, but XGBoost is described as "reference upper bound, not
deployable on unlabelled bank data" — that framing must survive into every downstream document.

---

## 5. Designing a non-circular synthetic generator

The goal is a generator that is **harder than the detector**, not aligned with it.

### 5.1 Principles

1. **Separate specification.** The generator must be written from domain descriptions (RBI/FIU
   typologies, published case patterns), not from the detector's rule list. Ideally a different
   author writes it.
2. **Label by construction, not by rule.** A mule account is mule because of the *role* it plays in a
   simulated criminal flow, not because it trips a threshold.
3. **Parameterise the typology space** and sample from it, so no single rule covers all mules.
4. **Include adversarial decoys**: legitimate accounts that look mule-like (freelancers receiving many
   small payments, shopkeepers with high fan-in, families pooling funds).
5. **Include evasive mules**: accounts that deliberately stay under thresholds (structuring below
   ₹10 lakh / ₹50,000), keep balances, mix with genuine spending, and use aged accounts.

### 5.2 Typology catalogue to implement

| Typology | Behaviour | Which AEGIS engine should catch it | Why it is hard |
|---|---|---|---|
| Classic pass-through | Receive → drain within minutes | Temporal velocity | Easy; already covered |
| Structuring | Many transfers just under reporting thresholds | Temporal amount bands | Needs threshold awareness |
| Dormant-then-burst | Account idle 6+ months, then high activity | Behavioural + temporal | IF may score the burst but not the dormancy |
| Fan-in / fan-out network | 20 senders → 1 account → 5 receivers | Graph | Current graph rules, but relative degree needed |
| Layered chain | A→B→C→D with decreasing amounts | Graph (paths) | Current cycle/fan rules may miss chains |
| Smurfing with decoys | Mule also pays bills, buys groceries | All | Defeats pure velocity rules |
| Aged mule | Account active legitimately for a year, then sold | Behavioural | History looks normal; only the change point matters |
| Merchant/aggregator abuse | Business account mixes illicit and legitimate volume | Graph + behavioural | High legitimate volume masks the mule flow |

**Inference.** A generator that samples uniformly from this catalogue will drop temporal-rule recall
well below 76%, which is the point: it gives the other engines something to contribute.

### 5.3 Unseen-typology holdout

Reserve 2–3 typologies exclusively for the test window. Report two numbers:

- **Seen-typology recall** — mules from typologies present in training.
- **Unseen-typology recall** — mules from held-out typologies.

**Inference.** AEGIS's rules will generalise poorly to unseen typologies; a learned model should do
better. This is the experiment that would actually test the multi-layer hypothesis, which B7 cannot.

### 5.4 Generator acceptance tests

Before using a new generator, verify:

1. **No single feature separates the classes.** For every feature, report AUC; reject any feature with
   AUC > 0.95.
2. **Temporal rules do not exceed ~85% recall** on the full cohort; if they do, the generator is still
   aligned.
3. **Graph degree is not label-correlated** in the same direction for all typologies.
4. **Legitimate decoys are present** at ≥ 10% of legitimate accounts.
5. **Prevalence is configurable** (1%, 2.6%, 10%) so sample-size and threshold sensitivity can be
   tested.

**Unknown.** Whether these thresholds (0.95 AUC, 85% recall) are the right acceptance bars. They are
engineering heuristics, not published standards.

---

## 6. If a bank pilot happens

### 6.1 Data requirements

| Requirement | Why | Fallback |
|---|---|---|
| Account IDs and counterparty IDs | Account-level scoring, graph | None — without IDs there is no mule detection |
| Transaction timestamps with timezone | Per-account cutoff, velocity | None |
| Confirmed mule labels with **flag date** | Per-account cutoff, supervised evaluation | Weak labels from STR filings, with bias caveat |
| Account opening date, product type, segment | Peer-relative features | Approximate from first-seen transaction |
| Device / IP / beneficiary data | Strongest industry signals | **Unknown** whether available |
| Alert disposition outcomes | Precision measurement in production | Analyst sample audit |

### 6.2 Pilot design

1. **Shadow mode** for 4–8 weeks: score, do not act.
2. Compare against the incumbent (possibly MuleHunter.AI or an internal rules engine).
3. Measure precision at the bank's actual review capacity, not at an arbitrary threshold.
4. Sample-audit a random draw of non-alerted accounts to estimate false negatives.
5. Pre-register the primary metric before scoring starts.

**Fact.** RBI's Fraud Risk Management Directions require banks to maintain an EWS and a Data
Analytics & MI Unit, and to monitor non-credit transactions for mule activity (see Topic 3).

**Inference.** A shadow-mode pilot fits the regulatory expectation of an EWS without requiring the
bank to change customer-facing decisions.

---

## 7. Open questions (Topic 2)

1. Can the RBIH NFPC dataset be accessed through a research collaboration? If yes, it changes
   everything.
2. What is the bank's confirmed-mule label quality, and how many labels exist with a reliable flag date?
3. Is the bank willing to run a shadow-mode pilot with a pre-registered metric?
4. Will the bank provide device/IP data, or only transaction rows?
5. What alert volume can the bank's analyst team actually review per day? This sets `k`.
6. Does the bank already have a holdout of confirmed mules that AEGIS has never seen?

---

## 8. Sources

All accessed 2026-11-05.

1. PaySim — Kaggle dataset listing and description (license, size, cancellation note):
   <https://www.kaggle.com/datasets/ealaxi/paysim1>
2. IBM AML — Kaggle dataset listing (six-dataset table, 60/20/20 recommendation, post-range
   all-laundering note): <https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml>
3. IBM AML-Data repository and license split:
   <https://github.com/IBM/AML-Data>
4. Credit Card Fraud — Kaggle listing (492/284,807, 0.172%, PCA, AUPRC recommendation):
   <https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud>
5. *The Shape of Money Laundering… Elliptic2.* arXiv:2404.19109, 29 Apr 2024.
   <https://arxiv.org/abs/2404.19109>
6. *Turning the Tables: Biased, Imbalanced, Dynamic Tabular Datasets for ML Evaluation* (BAF).
   arXiv:2211.13358, 24 Nov 2022. <https://arxiv.org/abs/2211.13358>
7. *FiFAR: A Fraud Detection Dataset for Learning to Defer* (the paper expands FiFAR as Financial Fraud Alert Review Dataset). arXiv:2312.13218, 20 Dec 2023.
   <https://arxiv.org/abs/2312.13218>
8. *Money-Mule Detection as a Relational Learning Problem…* arXiv:2610.21314, 15 Oct 2026
   (per-account pre-flag cutoff; precision@k finding). <https://arxiv.org/abs/2610.21314>
