# 04 — Explainability and Model Risk

**Status:** Phase 1 research note. No product code changed.
**Date:** 2026-11-05
**Question:** what should "explainable" mean for AEGIS, what does the current SHAP layer actually explain, and what model-risk artefacts would a bank's validation team demand?

**Reading convention:** **Fact** = stated in a linked source; **Inference** = my reasoning; **Unknown** = `NOT FOUND`.

> **Bottom line.** AEGIS has an explainability *component*, not an explainability *system*. The
> current TreeSHAP layer explains the behavioural Isolation Forest's anomaly score — a 25%-weight
> input — not the mule decision. The composite score is a linear weighted sum, so its "explanation"
> is arithmetic, and the two highest-recall detectors (temporal rules, threat memory) are explained
> by rule citations rather than by attribution. That is defensible, but it must be described
> accurately. For model risk, the missing artefacts are: model inventory, validation report,
> performance-by-segment, threshold rationale, change log, and monitoring plan.

---

## 1. Why explainability is a hard requirement here, not a nice-to-have

**Fact.** RBI's KYC Directions require banks to identify accounts operated as money mules and to file
STRs; failure to file when a mule account is established is deemed non-compliance (Topic 3 §3.1).
`needs compliance/legal review`

**Fact.** RBI's Fraud Risk Management Directions require EWS alerts to "necessitate examination" and
investigation (para 21), and require a Data Analytics and MI Unit (para 20). `needs compliance/legal review`

**Inference.** An alert that an analyst cannot examine is not an EWS alert in the regulatory sense.
"Examination" implies a human can see *why* the system raised the alert and *what evidence* supports
it. Explainability is therefore a compliance feature, not a UX feature.

**Fact.** RBI's December 2024 press release names "algorithmic bias, explainability of decisions,
data privacy" as the risks motivating the FREE-AI committee.

**Unknown.** The final FREE-AI framework, if published, may impose specific explanation requirements.
Not verified as of 2026-11-05.

---

## 2. What AEGIS currently produces

| Artefact | Module | What it explains | Limit |
|---|---|---|---|
| SHAP feature contributions | `ml/explainability/engine.py` (`SHAPExplainabilityEngine`, `shap.TreeExplainer`) | The **behavioural Isolation Forest** anomaly score, per feature | Explains 25% of the composite; the IF score is not a probability |
| Rule evidence items | `ml/temporal/engine.py`, `ml/graph/engine.py`, `ml/threat_memory/store.py` | Which rule fired, observed vs expected value, severity, score contribution | Rules are human-readable by construction; no attribution needed |
| Verification checks | `ml/verification/engine.py` | Whether cited transactions exist and match | Checks grounding, not correctness of the inference |
| Narrative | `ml/llm/client.py` + dossier | Natural-language summary | LLM text; must be verified (Topic 5) |
| Composite score | `ml/fusion/engine.py` | Weighted sum of five components | Trivially additive; no interaction terms |

**Fact.** `SHAPExplainabilityEngine.explain_account()` extracts behavioural features, builds a single
row vector, and calls `TreeExplainer.shap_values()`. If no verified model is loaded, it falls back to
heuristic attributions.

**Fact.** `ml/fusion/engine.py::fuse()` computes
`composite = 0.25·T + 0.25·A + 0.30·G + 0.10·H + 0.10·C` (with `C` never passed).

**Inference (high confidence).** Because the fusion is a fixed linear sum, the exact contribution of
each engine to the final score is already known without SHAP: it is `weight × score`. Running SHAP
on the fusion would be redundant. Running SHAP on the IF explains *the IF's internal view*, which is
useful for debugging the IF but is not the same as explaining the alert.

**Inference.** The honest description is: "AEGIS explains each engine's contribution additively, and
explains the behavioural model's internal feature attributions with TreeSHAP." Any claim stronger
than that — "SHAP explains the mule decision" — is inaccurate.

---

## 3. What the explainability literature actually says

### 3.1 SHAP

**Fact.** SHAP unifies several attribution methods as Shapley values from cooperative game theory
(Lundberg & Lee, *A Unified Approach to Interpreting Model Predictions*, arXiv:1705.07874, 2017).

**Fact.** TreeSHAP gives consistent, individualized feature attributions for tree ensembles, and the
authors show popular heuristic attributions can be inconsistent — lowering a feature's importance
when its true impact increases (Lundberg et al., *Consistent Individualized Feature Attribution for
Tree Ensembles*, arXiv:1802.03888, 2018).

**Fact.** Kumar et al. argue that Shapley-value-based explanations have problems when treated as
*feature importance measures*: the method's axiomatic justification does not guarantee that the
resulting ranking is meaningful under correlated features or model uncertainty
(*Problems with Shapley-value-based explanations as feature importance measures*, arXiv:2002.11097,
2020).

**Inference for AEGIS.** The behavioural features are correlated (transaction count, total volume,
average amount, distinct counterparties all move together). Under correlation, SHAP can split credit
arbitrarily between them. An analyst reading "top driver: distinct_counterparties" may be seeing an
artefact of which correlated feature happened to be sampled first.

**Inference.** SHAP values are also **not causal**. "Increasing amount by ₹X would raise the score"
is not licensed by a SHAP value. Analysts must not be told otherwise.

### 3.2 Counterfactuals

**Fact.** Wachter, Mittelstadt & Russell propose counterfactual explanations that do not require
opening the black box: "the decision would have been different if input X had been Y"
(arXiv:1711.00399, 2017).

**Fact.** DiCE generates *diverse* counterfactuals and argues they should be feasible given user
context and constrained to actionable features (Mothilal, Sharma & Tan, arXiv:1905.07697, 2019).

**Inference.** For mule alerts, counterfactuals are more useful to an analyst than SHAP: "this account
would fall below threshold if it had fewer than 6 distinct senders in 24 hours" is actionable for
writing a case note. But for mule detection, most features are **not actionable by the customer**
(you cannot ask a mule to reduce fan-in), so counterfactuals are diagnostic, not remedial. They
explain the model, not the customer's options.

### 3.3 Documentation

**Fact.** Model Cards propose structured reporting of intended use, performance characteristics,
and limitations (Mitchell et al., arXiv:1810.03993, 2018).

**Inference.** A Model Card is the minimum viable artefact for a bank's model-validation team, and
AEGIS does not appear to have one.

---

## 4. Model risk: what a bank will ask for

**Fact.** The US Federal Reserve's SR 11-7 guidance defines model risk management around model
development, implementation, validation, and governance, including ongoing monitoring and change
control (<https://www.federalreserve.gov/boarddocs/srletters/2011/sr1107.htm>). It is US guidance, not
Indian law, but it is the de facto vocabulary of bank model-risk teams worldwide.

**Fact.** NIST AI RMF 1.0 (26 January 2023) organises AI risk work into Govern, Map, Measure, Manage
(<https://www.nist.gov/itl/ai-risk-management-framework>).

**Inference.** An Indian bank's validation team will ask questions in roughly this order:

1. **What is the model's intended use, and what is it explicitly not for?**
2. **What data was it trained on, over what period, with what label definition?**
3. **How was it validated, on what holdout, and what are the performance confidence intervals?**
4. **How is the threshold justified, and how does it map to our alert capacity?**
5. **How do you monitor drift, and what triggers retraining?**
6. **How do you reproduce a six-month-old alert?**
7. **Who approved this version, and what changed since the last one?**
8. **What happens when the model is wrong — false positive and false negative?**

AEGIS can answer (2) only partially today: the old Isolation Forest artifact had no provenance
metadata, and the transformer had none at all (`00_B7_ANALYSIS.md` §1.7). That is a validation
blocker, not a documentation nicety.

---

## 5. A model-risk package for AEGIS

### 5.1 Model inventory entry (one per model artefact)

| Field | Example | Current status |
|---|---|---|
| Model ID / version | `behavioural-if-2026-10-01` | Partially: `ml/model_store.py`, `ml/registry.py` exist |
| Type | Isolation Forest, 8 features, contamination 0.15 | Known |
| Intended use | Account-level mule risk triage, human review required | Needs writing |
| Out-of-scope use | Auto-freeze, customer scoring, credit decisions | Needs writing |
| Training data | Window, source, row count, label rule | **Missing for old artifacts** |
| Validation data | Disjoint window, per-account cutoff | B7 uses a global split |
| Performance | P/R/FPR, PR-AUC, P@k, CIs, by segment | Partial (B7) |
| Known limitations | Synthetic cohort; graph inverted; no real data | Known, not documented |
| Owner / approver | Name, role, date | Missing |
| Change log | What changed, why, evidence | Missing |

### 5.2 Validation report (per release)

Minimum contents:

1. **Purpose and scope.**
2. **Data provenance** — source, period, exclusions, label definition, prevalence.
3. **Method** — features, model, hyperparameters, training procedure, random seeds.
4. **Discrimination** — PR-AUC, ROC-AUC (secondary), precision/recall at the operating point.
5. **Calibration** — reliability curve, Brier score. *Not currently produced.*
6. **Stability** — performance across time windows and segments.
7. **Sensitivity** — threshold sweep, weight sweep, feature ablation.
8. **Fairness / bias** — performance by segment where data allows. *Not currently produced.*
9. **Limitations and failure modes** — including the B7 graph inversion.
10. **Recommendation** — approve / approve with conditions / reject.

### 5.3 Monitoring plan

| Signal | Frequency | Action |
|---|---|---|
| Alert volume vs capacity | Daily | Adjust threshold or escalate |
| Precision from analyst dispositions | Weekly | Recalibrate |
| Score distribution drift (PSI / KS) | Weekly | Investigate |
| Feature drift | Weekly | Investigate |
| Missed mules found by other channels | Monthly | Root-cause; possible retrain |
| False-positive themes | Monthly | Rule review |
| Model/code version mismatch | Every deploy | Block release |

**Inference.** AEGIS has no production monitoring today because it has no production deployment.
That is fine — but the monitoring plan must exist before a pilot, not after.

---

## 6. Concrete improvements, ranked

| # | Improvement | Why | Effort | Module |
|---|---|---|---|---|
| 1 | **State plainly what SHAP explains** — behavioural IF score only, not the composite | Prevents a false claim in a bank meeting | Low | docs + UI copy |
| 2 | **Add exact additive contribution table** for the composite (weight × score per engine) | The true explanation of the decision is arithmetic | Low | `ml/fusion/engine.py` output |
| 3 | **Add a Model Card** for each artifact | Minimum validation artefact | Low | `docs/` |
| 4 | **Add calibration** (isotonic/Platt) for the behavioural score | SHAP on an uncalibrated score explains an arbitrary scale | Medium | `ml/behavioral/detector.py` |
| 5 | **Add counterfactual "what would change the alert"** for the top 3 rule triggers | Analyst case notes | Medium | `ml/explainability/engine.py` |
| 6 | **Store model version + threshold + code commit in every alert** | Reproducibility for audit | Medium | `ml/verification/engine.py`, dossier |
| 7 | **Segment-level performance reporting** | Detect hidden failures | Medium | `scripts/evaluate_pipeline.py` |
| 8 | **Feature-correlation-aware attribution** (group correlated features before SHAP) | Avoids arbitrary credit splitting | High | `ml/explainability/engine.py` |

**Inference.** Items 1–3 are documentation and plumbing; they can be done without touching the model.
Items 4–5 change behaviour and need evaluation. Items 6–8 are Phase 2 work.

---

## 7. What not to claim

- Do **not** say "SHAP explains why the account is a mule". Say "SHAP shows which behavioural
  features raised the anomaly score".
- Do **not** say "the model is explainable" without naming which model and which decision.
- Do **not** present SHAP values as causal.
- Do **not** present a Model Card as a compliance certificate.
- Do **not** claim "no bias" from the absence of protected attributes; proxy variables exist.

---

## 8. Open questions (Topic 4)

1. Does the bank's validation team accept post-hoc SHAP, or does it require an intrinsically
   interpretable model (scorecard / shallow tree)?
2. Does the bank require reason codes in a specific format (e.g. adverse-action style)?
3. Who signs off on model changes — the bank, AEGIS, or both?
4. Does the bank want per-segment performance reported to its board?
5. Is there an internal fairness policy that constrains which features may be used?
6. Does the bank's audit function require the ability to re-run an old alert with the old code?
   (This determines whether AEGIS must ship versioned containers.)

---

## 9. Sources

All accessed 2026-11-05.

1. Lundberg, S. M.; Lee, S.-I. *A Unified Approach to Interpreting Model Predictions.*
   arXiv:1705.07874, 2017. <https://arxiv.org/abs/1705.07874>
2. Lundberg, S. M.; Erion, G. G.; Lee, S.-I. *Consistent Individualized Feature Attribution for Tree
   Ensembles.* arXiv:1802.03888, 2018. <https://arxiv.org/abs/1802.03888>
3. Kumar, I. E.; Venkatasubramanian, S.; Scheidegger, C.; Friedler, S. *Problems with
   Shapley-value-based explanations as feature importance measures.* arXiv:2002.11097, 2020.
   <https://arxiv.org/abs/2002.11097>
4. Wachter, S.; Mittelstadt, B.; Russell, C. *Counterfactual Explanations without Opening the Black
   Box: Automated Decisions and the GDPR.* arXiv:1711.00399, 2017. <https://arxiv.org/abs/1711.00399>
5. Mothilal, R. K.; Sharma, A.; Tan, C. *Explaining Machine Learning Classifiers through Diverse
   Counterfactual Explanations.* arXiv:1905.07697, 2019. <https://arxiv.org/abs/1905.07697>
6. Mitchell, M. et al. *Model Cards for Model Reporting.* arXiv:1810.03993, Oct 2018.
   <https://arxiv.org/abs/1810.03993>
7. NIST, *AI Risk Management Framework 1.0*, 26 January 2023.
   <https://www.nist.gov/itl/ai-risk-management-framework>
8. Board of Governors of the Federal Reserve System, *SR 11-7: Guidance on Model Risk Management*.
   <https://www.federalreserve.gov/boarddocs/srletters/2011/sr1107.htm>
