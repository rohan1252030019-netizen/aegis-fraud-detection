# AEGIS Phase 1 — Research Summary, Ranked Roadmap and Open Questions

**Date:** 2026-11-05
**Status:** Phase 1 deliverable. Research and documentation only. No product code changed, nothing
pushed, nothing deployed.
**Companion documents:** `00_B7_ANALYSIS.md` … `07_PRIOR_ART.md` in this directory.

---

## 0. One-page executive summary

**What we learned.**

1. The B7 precision jump from 24% to 100% was caused by removing a **degenerate transformer** that
   added a near-constant +2.5 points to every account, not by a better detector. The transformer
   emitted ≈50.1 for every account and had no provenance metadata. (`00_B7_ANALYSIS.md` §1)
2. The 64% recall is a real ranking weakness **on that cohort**: the graph layer is inverted
   (legitimate mean 60.62 > mule mean 49.40) and its 30% weight costs three true positives. Setting
   graph weight to zero, or using equal weights, restores 76% recall at 100% precision. (§2)
3. The cohort itself is **circular**: mules are generated to match the temporal rules, so temporal
   PR-AUC is 1.0 and every fusion result inherits that artefact. XGBoost's 100% is supervised on
   generated labels and is an upper bound, not a comparator. (§2.4)
4. At 25 mules, **64% vs 76% is not statistically distinguishable**. Distinguishing them needs
   ~228 mules per arm, ~455 total, ~911 accounts at 25% prevalence. (§3)
5. Graph (98.98 ms) and verification (65.15 ms) dominate latency because both rebuild an `O(T)`
   structure **per account** — 105 full graph rebuilds and up to 210 transaction-map rebuilds for a
   762-row dataset. The total 370.21 ms is per account, not per cohort. (§4)

**What to do first.** Zero the graph weight (or retune on train only), batch the graph and
transaction map, and replace the evaluation report with one that reports confidence intervals,
precision@k and paired tests. These are days of work and do not require bank data.

**What not to do.** Do not tune weights on the B7 cohort, do not add a graph database to fix a
recomputation bug, do not claim 100% precision, and do not retrain the transformer on the same
generator.

---

## 1. What the evidence base supports

| Claim | Status | Basis |
|---|---|---|
| Mule detection is an account-level relational problem | **Supported** | arXiv:2610.21314 (15 Oct 2026) |
| Graph models hold precision deeper in the queue than tree ensembles | **Supported, one large study** | Same paper: 9/10 mules at 83% precision, 0.5% false-alarm |
| LLM narration improves analyst yield | **Supported, one production report** | arXiv:2607.17586 (20 Jul 2026): 89% vs 61% yield |
| AEGIS's multi-layer fusion beats a single model | **Not supported** | B7: fusion 64% vs temporal 76% |
| AEGIS generalises to real bank data | **Unknown** | No real-data run exists |
| AEGIS is production-ready | **Not supported** | No lockfiles, no SBOM, no model provenance, no retention design |

**Fact.** The strongest public mule result uses a **learned** graph model (HeteroGraphSAGE over the
bank's relational schema), not hand-written topology rules. AEGIS uses hand-written rules.

**Inference.** AEGIS's differentiator is not detection accuracy — it is evidence, verification,
auditability and offline deployment. The roadmap should protect that differentiator while fixing the
detection gap, not pretend the gap does not exist.

---

## 2. Ranked improvements

**Ranking rule.** Priority = (impact on precision/recall or on the validity of the claim) ×
(offline feasibility) ÷ (effort). "Impact" is judged against the B7 evidence and the regulatory
requirements in Topic 3.

Legend — Impact: **H**igh / **M**edium / **L**ow. Effort: **S** ≤ 1 day, **M** 2–5 days, **L** > 5 days.
Feasibility: whether it can be done offline with current data.

| # | Improvement | Impact | Feas. | Effort | Priority | Expected benefit | Main risk | Dependency | Module |
|---|---|---|---|---|---|---|---|---|---|
| 1 | **Set graph weight to 0, or retune fusion on train only** | H | H | S | **P0** | B7: recall 64% → **76%**, precision stays 100%, PR-AUC 0.9804 → ≥0.9898; +3 TP, 0 new FP | Loses the "four-layer" story; graph team pushback | None | `ml/fusion/engine.py` |
| 2 | **Build graph and transaction map once per batch** | M* | H | S | **P0** | Graph 98.98 ms → ~1 ms + query; verification 65.15 ms → ~1 ms; per-account mean ~370 → ~207 ms (upper-bound estimate) | Shared mutable state; concurrency bugs | None | `ml/graph/engine.py`, `ml/verification/engine.py`, `apps/api/app/services/pipeline_orchestrator.py` |
| 3 | **Evaluation report v2: CIs, P@k, McNemar, validation-set threshold** | H* | H | S | **P0** | Turns unsupportable point estimates into defensible ones; exposes that 64 vs 76 is not significant | Slower reports; reveals weaker numbers | #1 | `scripts/evaluate_pipeline.py`, `docs/EVALUATION.md` |
| 4 | **Non-circular generator with typology catalogue, decoys and unseen-typology holdout** | H | H | L | **P0** | Produces the first benchmark that can actually test the multi-layer hypothesis; expected to drop temporal recall from 76% | Metrics get worse before they get better; rewrite risk | None | `scripts/evaluate_pipeline.py` |
| 5 | **Peer-relative graph features** (degree z-score vs peer cohort) | H | H | M | **P1** | Removes the B7 inversion at its cause; makes graph weight defensible instead of zero | Bad peer definition can invert again | #4 | `ml/graph/engine.py` |
| 6 | **Per-account temporal cutoff** | H | H | M | **P1** | Prevents post-flag leakage on real data; required for a credible pilot | Requires a flag date the bank may not have | Bank data | `pipeline_orchestrator.py`, `scripts/evaluate_pipeline.py` |
| 7 | **Detector calibration + learned stacking on out-of-time data** | H | H | M–L | **P1** | Fixes scale dominance (graph 49–70, temporal 0–65, threat 0–92) and lets weights be fitted, not guessed | Overfits at n=105; needs #4 first | #4, #6 | `ml/fusion/engine.py`, `ml/behavioral/detector.py` |
| 8 | **Remove or properly retrain the temporal transformer** | M | H | S–L | **P1** | Removes a dead/unsafe path; retraining could add signal | Retraining on the same generator repeats the B7 failure | Real labels for retrain | `ml/temporal/transformer.py`, `ml/temporal/engine.py` |
| 9 | **Mandatory model metadata sidecar, hash-checked at load** | H* | H | S | **P1** | Would have blocked the B7 transformer; required for model risk | Small migration of existing artefacts | None | `ml/model_store.py`, `ml/registry.py` |
| 10 | **Lockfiles, hashed installs, `npm ci`, digest-pinned base images** | H* | H | S–M | **P1** | Reproducible builds; prerequisite for any air-gapped deployment | Build time increases slightly | None | `apps/api/pyproject.toml` + `poetry.lock`, `docker/api/Dockerfile`, `docker/web/Dockerfile`, `docker-compose.yml` |
| 11 | **Switch LLM to Apache-2.0 model + template-constrained narrative** | M | H | S–M | **P1** | Removes Llama/Gemma licence review; reduces hallucination surface | Chinese-origin model may be disallowed by procurement | Bank policy | `ml/llm/client.py`, `apps/api/app/core/config.py` |
| 12 | **Decide the contextual weight: implement or remove** | M | H | S | **P2** | Removes dead 0.10 weight mass; makes max composite 100 and threshold 40 mean 40% | If implemented, needs a real contextual signal | None | `ml/fusion/engine.py`, `pipeline_orchestrator.py` |
| 13 | **Model Card + validation report per artifact** | M* | H | M | **P2** | Minimum artefact for bank model-risk review | Ongoing maintenance | #9 | `docs/`, `ml/registry.py` |
| 14 | **Air-gap bundle: manifest, SBOM, cosign signature, install runbook** | H* | H | M–L | **P2** | Makes deployment possible; ~10–14 engineer-days total | Key management; bank approval process | #10 | `docker/`, new `release/` |
| 15 | **Retention and audit design** (180-day hot logs, 5-year case archive) | H* | H | M | **P2** | Meets CERT-In + PMLA/KYC expectations; makes alerts reconstructable | Storage cost | #9 | `ml/verification/engine.py`, dossier, DB schema |
| 16 | **Learned graph model (HeteroGraphSAGE / TGN)** | H | M | L | **P3** | The only path to published SOTA-level deep-queue precision | Needs labels, graph store, and a non-circular cohort; high chance of learning generator topology | #4, #6, bank data | new `ml/graph/` model, `ml/registry.py` |
| 17 | **Graph database (Neo4j / Memgraph)** | L | M | L | **P3** | Only justified when the graph exceeds memory or needs concurrent multi-process access | Adds a stateful service to an air-gapped deployment | #16 | infrastructure |

\* Impact/benefit here is on **claim validity or deployability**, not directly on precision/recall.

### 2.1 Why #1 is first

**Fact.** On the B7 test window, `temporal` alone and `all_four_equal` both give 100% precision /
76% recall / 0% FPR (19 TP, 6 FN). The production weights give 64% recall (16 TP, 9 FN).

**Fact.** The train-fitted grid search independently selects `graph weight = 0.0`.

**Inference.** This is a one-line change with a measured +12 percentage-point recall gain and no
precision cost on the only cohort we have. It should ship behind a config flag immediately, with the
caveat that the cohort is circular.

### 2.2 Why #4 must come before any weight tuning

**Fact.** Temporal rules separate the classes perfectly (PR-AUC 1.0000) because the generator builds
mules with the patterns the rules test for.

**Inference.** Any weight vector fitted on this cohort is fitting the generator. A learned fusion that
reaches 100% recall here is a demonstration of separability, not of skill. Tuning before replacing
the cohort would lock in the artefact.

---

## 3. Detailed cards for the top six

### 3.1 Graph weight zero / retune — `ml/fusion/engine.py`

- **Change:** add a configuration flag for per-engine weights; default graph to 0.0 pending validation;
  fit weights on the training window only.
- **Evidence:** B7 ablation table (`00_B7_ANALYSIS.md` §2.2).
- **Acceptance:** on B7, recall ≥ 76%, precision = 100%, FPR = 0%.
- **Rollback:** revert the config to 0.25/0.25/0.30/0.10.
- **Risk:** the "multi-layer" narrative weakens; mitigate by explaining that a layer with a negative
  measured contribution is disabled until it is fixed.

### 3.2 Batch graph and transaction map — `ml/graph/engine.py`, `ml/verification/engine.py`

- **Change:** build the graph once per batch, pass it to `analyze_account()`; build the transaction
  map once per batch (or at ingestion), pass it to `verify_evidence()` and `verify_llm_claims()`.
- **Evidence:** `build_graph(df)` inside `analyze_account()`; `_build_tx_map(df)` inside both verify
  methods; `df.iterrows()` in both.
- **Expected:** remove ~164 ms of the 370 ms per-account mean; cohort wall clock ~38.9 s → ~21.7 s.
  These are arithmetic upper bounds, not measurements.
- **Acceptance:** identical scores on the same cohort; measured p50/p95 improvement; no shared-state
  race in concurrent runs.
- **Risk:** caching bugs if the dataframe changes between accounts. Key the cache on a dataframe hash.

### 3.3 Evaluation report v2 — `scripts/evaluate_pipeline.py`

- **Change:** select the threshold on validation only; report Wilson/bootstrap CIs, precision@k for
  k ∈ {25, 100, 500}, recall at alert budget, per-segment metrics, and a McNemar discordant table
  against each baseline.
- **Evidence:** `00_B7_ANALYSIS.md` §3; arXiv:2610.21314's precision@k framing.
- **Acceptance:** no point estimate appears without an interval; the report explicitly says
  "not distinguishable" when intervals overlap.
- **Risk:** reports get longer and less quotable. That is the point.

### 3.4 Non-circular generator — `scripts/evaluate_pipeline.py`

- **Change:** rewrite the generator from a typology catalogue (Topic 2 §5.2) with legitimate decoys,
  evasive mules, configurable prevalence, and 2–3 typologies held out from "training".
- **Acceptance tests:** no single feature AUC > 0.95; temporal recall ≤ 85%; graph degree not
  label-correlated in a consistent direction; ≥10% decoys.
- **Expected:** temporal recall drops; graph and behavioural layers get a chance to contribute. This
  is the experiment that either vindicates or refutes the multi-layer thesis.
- **Risk:** the new cohort may show AEGIS is worse than plain IF. That is a finding, not a failure.

### 3.5 Peer-relative graph features — `ml/graph/engine.py`

- **Change:** replace absolute thresholds (`in_deg >= 4`, etc.) with z-scores against a peer cohort
  matched on account age and product type.
- **Evidence:** B7 graph inversion (legit 60.62 > mule 49.40); legitimate accounts in the generator
  have star topology.
- **Acceptance:** graph score for legitimate accounts is not systematically higher than for mules;
  graph alone FPR < 20% on the new cohort.
- **Risk:** peer definition requires segment data the bank may not provide.

### 3.6 Per-account cutoff — `pipeline_orchestrator.py`

- **Change:** for each account, compute `t_a` (flag date or scoring date), filter the frame to
  `timestamp < t_a`, and record `t_a` in the alert.
- **Evidence:** arXiv:2610.21314 restricts the neighbourhood to rows predating the pre-flag cutoff.
- **Acceptance:** no account's score changes when future rows are appended; the cutoff is stored and
  reproducible.
- **Risk:** needs a flag date; without it, use the scoring timestamp and document the limitation.

---

## 4. Roadmap

### 4.1 Next 2 weeks (engineering only, no bank dependency)

| Day | Task | Owner | Done when |
|---|---|---|---|
| 1 | Graph weight flag + default 0; retune on train | ML | B7 report shows 76% recall at 100% precision |
| 1–2 | Batch graph build; pass shared graph | ML/backend | Scores identical; latency measured |
| 2–3 | Batch transaction map; pass to both verify methods | Backend | Verification latency measured; no duplicate `iterrows()` |
| 3–4 | Evaluation report v2 (CIs, P@k, McNemar, validation threshold) | ML | Report renders all sections |
| 4–5 | Model metadata sidecar mandatory; hash check on load | ML | Loading an artefact without metadata fails loudly |
| 5–6 | Lockfiles: `poetry.lock`, hashed requirements, `npm ci`, digest pins | Platform | Clean build from lockfile only |
| 6–7 | Remove transformer from the scoring path (keep code, mark experimental) | ML | No transformer contribution to composite |
| 7–8 | Contextual weight: remove or implement | ML | Weights sum to 1.0 and all terms are live |
| 8–9 | Model Card v1 + validation report v1 | ML/docs | Documents exist for every artifact |
| 9–10 | Re-run full test suite; commit docs only | All | `103+ passed`; research docs committed |

**Definition of done for the sprint:** the pipeline is faster, the graph cannot silently hurt, every
artifact is traceable, and the evaluation report cannot make an unsupported claim.

### 4.2 Next 2 months

| Week | Workstream | Deliverable |
|---|---|---|
| 1–2 | **Cohort rewrite** | Typology catalogue, decoys, evasive mules, unseen-typology holdout, acceptance tests |
| 2–3 | **Peer-relative graph** | Degree z-scores; graph FPR measured on the new cohort |
| 3–4 | **Per-account cutoff** | Enforced in orchestrator and evaluator; stored in alert |
| 4–5 | **Calibration + stacking** | Isotonic calibration per detector; logistic/GBM stack trained out-of-time |
| 5–6 | **Sample-size run** | ≥200 mules per arm on the new cohort; CIs and McNemar reported |
| 6–7 | **Air-gap bundle** | Manifest, wheelhouse, image tars, SBOM, cosign signature, install/rollback runbook |
| 7–8 | **LLM hardening** | Apache-2.0 model, template-constrained output, claim-extraction tests, licence file |
| 8 | **Model risk package** | Inventory, validation report, monitoring plan, change log |

**Exit criteria for Phase 2:**
- A non-circular benchmark with ≥200 mules and reported confidence intervals.
- A measured latency profile with the two `O(N×T)` loops removed.
- A signed, reproducible bundle that installs on a clean offline VM.
- A model-risk package a bank validation team can read.

### 4.3 Needs bank / attorney input (cannot be done by engineering alone)

| # | Item | Who | Why it blocks |
|---|---|---|---|
| 1 | Confirmed-mule labels with flag dates | **Bank** | Per-account cutoff, supervised evaluation, calibration |
| 2 | Mule prevalence and alert capacity | **Bank** | Threshold, precision@k target, sample size |
| 3 | Device / IP / beneficiary data availability | **Bank** | Strongest industry signals; graph quality |
| 4 | Whether the bank runs MuleHunter.AI | **Bank** | AEGIS positioning (challenger vs complement) |
| 5 | Streaming vs intraday batch expectation | **Bank + compliance** | Para 24 "real-time or minimum time lag" interpretation |
| 6 | Shadow-mode pilot with pre-registered metric | **Bank** | The only path to a real performance claim |
| 7 | DPDP role (fiduciary/processor) and notice coverage | **Attorney** | Lawful processing, breach obligations |
| 8 | Retention schedule for model outputs | **Attorney / compliance** | 180-day logs vs 5-year records |
| 9 | Patent FTO and claim drafting | **Attorney** | Prior art crowded; public-disclosure timing |
| 10 | Public-disclosure status of the repo | **User + attorney** | May prejudice AEGIS's own filing |
| 11 | Model-validation expectations and FREE-AI status | **Bank compliance** | Documentation scope |
| 12 | STR export format / FINnet mapping | **Bank compliance** | Operational usability |

---

## 5. Open questions

Only questions that **cannot** be answered by more research or more code.

### 5.1 Only the user can answer

1. What was `temporal_transformer.pt` trained on, and when? No metadata exists.
2. Was the pre-B4 Isolation Forest's `self.train(df)` on the scoring batch intentional, or a
   cold-start accident?
3. Was the legitimate-account star topology in the generator meant to represent real retail
   behaviour, or chosen for convenience? It is the direct cause of the graph inversion.
4. Is the repository public? When was it first pushed? This determines the prior-art position.
5. What is the filing date and jurisdiction of "VIT FF No. 180"?
6. What is the goal for the next 6 months — bank pilot, patent, research paper, or product demo?
   The roadmap ordering changes for each.
7. Is the 40 threshold a business alert-budget decision or an arbitrary constant?

### 5.2 Only an attorney can answer

1. Under the DPDP Act 2023, is AEGIS a Data Fiduciary or a Data Processor in the bank's deployment?
2. Are the DPDP Rules in force, and do they change breach-reporting, consent, or SDF obligations?
3. Is the verification-gate mechanism patentable subject matter in India, and can it be framed as a
   technical effect?
4. Does US20250315835A1 (Actimize) or US20250390768A1 (Standard Chartered) read on AEGIS's narrative
   pipeline?
5. Does the public repository constitute prior art against AEGIS's own filing?
6. What liability cap and audit-rights clauses are appropriate for a detection product that can
   contribute to an STR?
7. Does the Llama 3 Community Licence create any distribution obligation that conflicts with a bank's
   procurement terms?

### 5.3 Only a target bank can answer

1. How many confirmed mule accounts exist, with what label quality and flag dates?
2. What is the actual mule prevalence in the portfolio?
3. How many alerts can the analyst team review per day?
4. Does the bank already use MuleHunter.AI or an internal mule model?
5. Will the bank provide device, IP and beneficiary data?
6. Does "minimum time lag" mean intraday batch or true streaming?
7. What is the retention schedule for alerts and model outputs?
8. Is there an approved-model list that excludes Chinese-origin LLMs?
9. What air-gap mode applies (physically isolated, controlled egress, isolated runtime)?
10. What is the emergency-patch SLA for a critical CVE?
11. Who signs off on model changes — the bank, AEGIS, or both?
12. Is the bank willing to run a shadow-mode pilot with a pre-registered primary metric?

---

## 6. What we can and cannot say (claim hygiene)

### 6.1 Safe to say

- "AEGIS produces account-level risk assessments with cited, machine-verified evidence."
- "On a synthetic cohort generated from a documented specification, AEGIS achieves 100% precision
  and 76% recall when the graph layer's weight is set to zero."
- "The graph layer's contribution was negative on that cohort and is disabled pending validation."
- "The pipeline runs fully offline with a local LLM and a deterministic fallback."
- "AEGIS is designed to support, not replace, analyst judgement and bank STR obligations."

### 6.2 Not safe to say

- "100% precision" without "on a synthetic cohort".
- "AEGIS outperforms Isolation Forest" — at n=25 the difference is not significant.
- "Multi-layer fusion beats single-model detection" — B7 shows the opposite.
- "Real-time" — the current pipeline is per-account batch with a 370 ms mean.
- "Production-ready" — no lockfiles, SBOM, provenance, retention design, or pilot.
- "Patent pending" claims about specific novelty until counsel confirms.
- Any regulatory claim without `needs compliance/legal review`.

### 6.3 Numbers to quote with their caveat

| Number | Caveat |
|---|---|
| Precision 100%, recall 64% | Synthetic, circular cohort, n=25 mules, threshold 40 |
| Recall 76% with graph weight 0 | Same cohort; not an out-of-sample result |
| PR-AUC 1.0 for temporal | Generator is aligned with the rules; circular |
| XGBoost 100% | Supervised on generated labels; upper bound, not deployable |
| 370.21 ms mean | Per account, not per cohort; includes redundant rebuilds |
| 89% yield (arXiv:2607.17586) | Different bank, different data, yield ≠ recall |

---

## 7. Document index

| File | Covers |
|---|---|
| `00_B7_ANALYSIS.md` | Step 0: why precision jumped, why recall trails, sample size, latency, 12-item leak table |
| `01_MULE_DETECTION_SOTA.md` | Published mule/fraud detection results, graph methods, fusion designs |
| `02_DATASETS_AND_EVALUATION.md` | Public datasets, licences, documented leakage traps, evaluation protocol, generator design |
| `03_INDIA_REGULATORY.md` | RBI 2026 Directions, KYC 2025, PMLA/PML Rules, FIU-IND, CERT-In, DPDP, MuleHunter.AI |
| `04_EXPLAINABILITY_MODEL_RISK.md` | What SHAP actually explains, counterfactuals, model cards, validation package |
| `05_OFFLINE_LLM_VERIFICATION.md` | Model licences, quantization, grounding, prompt injection, narrative evaluation |
| `06_AIRGAPPED_ENGINEERING.md` | Reproducible builds, bundle design, SBOM/signing, data layer, security baseline |
| `07_PRIOR_ART.md` | Patent landscape, claim-element mapping, white space, disclosure risk |
| `SUMMARY.md` | This document |

---

## 8. Source and method note

- All factual claims in the topic documents carry a link and an access date (2026-11-05).
- Legal and regulatory statements are marked `needs compliance/legal review`.
- Where a source could not be found, the documents say `NOT FOUND` or `Unknown` rather than guessing.
- The `websearch` tool was unavailable (HTTP 402) throughout this research; sources were retrieved
  directly from arXiv, RBI, FIU-IND, CERT-In, Kaggle, Hugging Face, GitHub, PostgreSQL, pip, npm,
  Docker, CycloneDX, Sigstore, NIST and Google Patents.
- Historical B7 numbers were reproduced in temporary worktrees; analysis scripts live only in
  `%TEMP%\opencode\` and are not committed.
- The only files this phase proposes to commit are `docs/research/*`.

---

## 9. Immediate next action

Wait for the user's "go" for Phase 2. On "go", start with items **#1, #2, #3** from §2 — one day
each, no bank dependency, measurable improvement — then begin the cohort rewrite (#4).
