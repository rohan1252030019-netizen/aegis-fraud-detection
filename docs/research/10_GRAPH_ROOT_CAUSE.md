# Graph Engine Root-Cause Note (Phase 2.1 → Phase 2.1d/e)

**Status:** diagnostic only. No graph rule, threshold or fusion weight was changed in
Phase 2.1 or Phase 2.1d/e. This note explains why the graph engine scores legitimate accounts as
highly as mule accounts on the synthetic cohorts, what V3 changed, and what remains.
**Evidence:** `docs/evaluation/graph_diagnostics.json` (regenerated from the final
V3 artifact `d872ab7d…9946e`), `docs/evaluation/phase2_1_artifact.json`, `scripts/graph_diagnostics.py`.

> **Phase 2.1d/e decision (wording only).** The Graph engine is now marked
> **"experimental / unproven for performance claims"** in `docs/CLAIMS_REGISTER.md`,
> `config/pipeline_stages.json`, the web UI and docs. No graph rule, threshold,
> weight or score changed. V3 (Section 9) is the evidence base; public datasets
> are **not run** (files absent from `data/`). Any change to graph rules needs
> patent attorney review and user approval.

> Scope: synthetic, detector-aligned data only. Nothing here is evidence about a
> real bank's transaction graph, and nothing here changes the patent claim map.
> Any change to graph rules or fusion weights needs patent attorney review and a
> new benchmark; see `docs/CLAIMS_REGISTER.md`.

## 1. What was measured

`scripts/graph_diagnostics.py` rebuilds the exact test window from the artifact's
`seed` and `end_time` (data SHA-256
`77c74f6e96b07fcf1372f85e7e1f1f46985c7de4905beceb7258fd1812c7add3`), then reports
topology features and rule triggers separately for legitimate and mule accounts.
It never fits, tunes or edits the engine.

| Test-window measure | Legitimate (n = 672) | Mule (n = 228) |
| :--- | ---: | ---: |
| Graph score, mean / median | 61.41 / 65.0 | 48.75 / 47.5 |
| Graph score >= 55 | 89.73% | 50.00% |
| Out-degree, mean / median / max | 5.31 / 5 / 9 | 1.50 / 1 / 3 |
| In-degree, mean / median / max | 1.00 / 1 / 1 | 1.75 / 1 / 5 |
| `out_degree >= 4` | 89.73% | 0.00% |
| `in_degree >= 4` | 0.00% | 25.00% |
| Shared-device accounts, mean / max | 1.0 / 1 | 170.0 / 341 |
| Any shared device | 100% | 100% |
| Rules fired | `FAN_OUT` 603, `SHARED_DEVICE` 672 | `FAN_IN` 57, `CYCLE` 57, `SHARED_DEVICE` 228 |

Graph alone on the final artifact: AP **0.4164** (95% CI [0.3669, 0.4672]),
precision 100%, recall 3.95% at the validation-selected queue, FPR 0%. The deployed
fusion reaches AP 0.9647; removing graph from the diagnostic ablation raises AP to
1.0000. The paired fusion-vs-graph AP difference is +0.5483 ([0.5003, 0.5947],
p < 0.001). The graph engine is therefore not contributing to the fused ranking on
this cohort; it is being carried by the other engines.

## 2. Root cause 1 — device attribution in the generator

**Observed:** all 672 employer-sent salary rows carry the *employee's* device id
(`DEV_..._LEGIT_...`), not the employer's. `672 / 672` rows are affected.

The graph device index is built from `(sender_account_id, device_id)` pairs. A salary
row therefore registers the employee's device as belonging to the employer. Every
employee then shares a device with the employer, and the shared-device rule fires for
**672 / 672** legitimate accounts. The employer becomes a large device hub (a single
device can be attached to hundreds of employees), even though the employer is not a
scored account.

This is a generator semantics bug, not a detector bug: a salary credit's device is
not evidence that the employee and employer used the same device. It also means the
shared-device feature cannot be interpreted as collusion on this cohort.

Separately, the generator stamps one of four `DEV_..._SYNDICATE_*` devices on all
rows of a mule archetype, including rows sent by synthetic counterparties. Each mule
therefore shares a device with 56-341 accounts (mean 170) purely because the
generator reuses four device ids. High shared-device degree is a generation artifact,
not a behavioural finding.

## 3. Root cause 2 — fan-out on ordinary retail activity

Every legitimate account receives one salary (in-degree 1) and pays 4-9 merchants.
That produces out-degree 4-9, so the rule `out_degree >= 4 and in_degree <= 2`
fires for **603 / 672** legitimate accounts (89.73%). The remaining 69 fall below
four unique receivers because of repeated merchants.

The rule was designed for a mule collecting from many counterparties, but on a
7-day retail window a normal salary account has exactly that out-degree shape. The
rule has no amount, velocity, counterparty-type or repeat-ratio condition, so it
cannot distinguish "pays five merchants" from "fans out to five mules". The
`out_repeat_ratio` (mean 0.167 for legitimate) is available but unused.

## 4. Root cause 3 — two of the four mule archetypes are invisible to the graph

The generator cycles four archetypes (`m % 4`):

| Archetype | Shape | Graph outcome |
| :--- | :--- | :--- |
| 0: fan-in | 5 senders -> mule -> 1 cash-out | `FAN_IN` (57 accounts, 25%) |
| 1: pass-through | 1 victim -> mule -> 1 destination | no strong rule; shared device only |
| 2: cycle | 3-account ring | `CIRCULAR_FUND_ROUTING` (57 accounts, 25%) |
| 3: burst | multiple small credits then a drain | no strong rule; shared device only |

`FAN_OUT` and conduit patterns never fire for mules: no mule has out-degree >= 4,
and no mule has both in-degree >= 3 and out-degree >= 3. Half of the mule cohort
(114 / 228) therefore receives only the shared-device contribution, and 25% has no
strong topology rule at all. The observed 50% of mules at score < 55 follows
directly from this coverage gap.

## 5. What this means for the claims

- The graph engine remains a real, tested component (fan-in, fan-out, conduit,
  cycle, shared device), and the patent claim map still points at
  `ml/graph/engine.py`. The architectural claim is unchanged.
- The Phase 2.1 numbers do **not** support a performance claim for the graph engine
  or for graph-weighted fusion. The diagnostic ablation is evidence of harm on this
  cohort, not proof that graph rules are useless in general.
- The generator is detector-aligned. Fixing the generator is a measurement change;
  changing graph rules is a product and patent change. These must not be bundled.
- No rule, threshold or weight has been tuned on the test window. That constraint
  still holds.

## 6. Options

| Option | What changes | Pros | Cons | Recommendation |
| :--- | :--- | :--- | :--- | :--- |
| **A. Keep code and weights, mark graph experimental for performance claims** | Documentation and claims only | Honest; no patent or product change; keeps the engine and its tests; makes the ablation visible | Deployed fusion still carries a graph term that hurts this cohort | **Do now** |
| **B. Fix generator device attribution and cohort realism (V3)** | Benchmark generator only: sender-owned device on salary rows, counterparty accounts that do not recycle four device ids, retail merchant reuse, legitimate decoys, unseen-typology holdout | Removes the artifact without touching the detector; produces a cohort where graph can be judged fairly | New dataset label and full rerun; Phase 2.1 numbers remain as historical evidence | **Do next** |
| **C. Change graph rules** (sender-owned device only, hub exclusion, fan-out with amount/velocity, pass-through and burst rules) | `ml/graph/engine.py` | Could make graph useful | Patent-relevant logic change; risks tuning to the synthetic generator; needs V3 evidence and approval | Only after B |
| **D. Remove the graph engine from the score** | Fusion formula / weights | Removes measured harm immediately | Patent claim 3 and the architecture map are affected; contradicts "investigate before deleting"; user decision only | Not recommended; A covers reporting without deleting |

**Recommendation:** A now, B next, C only after B. Do not delete the engine and do not
change its weights inside Phase 2.1. The deployed fusion formula stays as it is; the
report already labels the graph ablation as diagnostic and does not present the graph
as a validated contributor.

**Phase 2.1d/e outcome (Sections 9-11 supersede the forecast above):** A is applied
(wording only). B is built (V3). C is proposed with evidence (Section 11) and is
**not** implemented. Decisions on graph weight/inclusion may only use
train/validation evidence on V3 and public datasets — never the test-window
"fusion minus graph" diagnostic, which is labelled diagnostic-only in the report.

## 7. Why the batch-context fix is separate

While building this evidence, the validation-window graph scores were all zero. The
cause was an aliasing bug, not a graph rule: `build_context` reused `self.G`, so
building the test context cleared the validation graph that had already been scored.
`build_context` now builds a fresh graph (`_build_graph`), and
`tests/test_graph_batch_context.py` checks that contexts do not alias each other or
the engine graph and that batched per-account results match the legacy path exactly.
This was a measurement defect and is fixed; it does not change any rule or weight.

## 8. Reproduction

```bash
python scripts/evaluate_pipeline.py --accounts 900 --mules 228 --seed 20260201 \
  --end-time 2026-11-05T00:00:00+00:00
python scripts/graph_diagnostics.py --window test \
  --artifact docs/evaluation/phase2_1_artifact.json \
  --output docs/evaluation/graph_diagnostics.json
```

## 9. Open questions for the user

1. Approve option B (generator V3) as the next measurement step, or keep Phase 2.1
   as the only benchmark for now? — **Done in Phase 2.1d** (V3 built; see Section 9).
2. If B is approved, should the V3 cohort keep the same 672/228 prevalence, or add
   the 1% / 2.6% / 10% prevalence variants from
   `docs/research/02_DATASETS_AND_EVALUATION.md`? — **Kept 672/228**; prevalence
   sensitivity is handled by the prevalence-matched budget and PPV tables instead.
   Lower-prevalence cohorts can be added in a later phase.
3. Is a later graph-rule change (option C) acceptable in principle, given that it
   touches Patent Claim 3 and needs attorney review before any filing or investor
   material? — **Still open.** Section 11 proposes concrete C options with V3
   evidence. Any implementation needs user approval and attorney review first.

## 9. Phase 2.1d addendum — generator V3 (what B changed)

Generator: `ml/evaluation/generator_v3.py`. Label: `SYNTHETIC_BEHAVIOUR_DEFINED_V3`.
Data SHA-256: `d872ab7d908576a1a5afeb52a7f20d88275b765c6917ed170e240b871fe9946e`
(900/228, seed `20260201`, end-time `2026-11-05T00:00:00+00:00`).

* **Device attribution fixed at the generator.** Every row's `device_id` belongs to
  the sending account. Employer salary rows carry the employer's device; the
  employee's device never appears on a row the employee did not send. A
  `_validate` guard fails closed if any row breaks this. Guard tests:
  `tests/test_generator_v3.py`.
* **Legitimate structures a naive detector could confuse with mules:** merchant
  hubs (many inbound payers), payroll hubs (many outbound payments), shared
  family/office devices, and ordinary salary fan-out (2-7 distinct merchants).
* **Mule archetypes defined by behaviour**, not by detector thresholds:
  `fanin_sweep`, `rapid_passthrough`, `cycle_ring`, `fanout_dispersal`,
  `velocity_no_topology` (seen), and `structuring_no_topology` (**unseen**).
* **The velocity and structuring archetypes need no topology signal** (out-degree
  <= 2 in tests). One entire archetype (`structuring_no_topology`) is held out
  from train and validation and appears only in test (38 of 228 test mules).

### What V3 diagnostics show (test window, `graph_diagnostics.json`)

| Test-window measure | Legitimate (n = 672) | Mule (n = 228) | V2 comparison |
| :--- | ---: | ---: | :--- |
| Graph score, mean / median | 35.63 / 35.0 | 36.71 / 35.0 | V2: 61.41 / 48.75 |
| Graph score >= 55 | 14.43% | 40.35% | V2: 89.73% / 50.00% |
| Out-degree, mean / median | 5.31 / 5 | 2.67 / 2.5 | V2: 5.31 / 1.50 |
| `out_degree >= 4` | 79.17% (FAN_OUT 532) | 16.67% (FAN_OUT 38) | V2: 89.73% / 0.00% |
| Any shared device | 16.67% | 30.70% | V2: 100% / 100% |
| Shared-device accounts, mean | 0.17 | 0.47 | V2: 1.0 / 170.0 |
| Employer rows carrying receiver device | 0 / 672 | — | V2: 672 / 672 |

Reading, honestly:

* Device-attribution artifact is **gone** (0/672). Shared-device degree on legit
  accounts fell from 100% to 16.67% (the deliberate shared-device legit pairs).
  Root cause 1 is resolved by B.
* Fan-out still fires on **79.17% of legitimate accounts**. Legitimate merchant
  and payroll hubs now *deliberately* produce high out/in-degree, so the rule
  cannot separate them from dispersal mules. Root cause 2 is **arguably worse by
  design**: V3 shows the rule has no hub discrimination.
* The unseen `structuring_no_topology` archetype is **invisible to the graph
  rules**: unseen mean graph score 6.32 vs seen 42.79 (test, frozen queue
  recall 0/38 for graph). Velocity behaved the same way.

### V3 test results at the frozen queue (scored once)

* Fusion (deployed, calibrated): PR-AUC 0.8285 [0.7885, 0.8646]; P 100%
  (9 alerts, Wilson [70.1%, 100%]); R 3.95% (Wilson [2.09%, 7.33%]).
* Graph alone: PR-AUC 0.4089 [0.3537, 0.4656] — near the prevalence baseline.
* Headline PR points for fusion: P@R50 100% (n=114, Wilson [96.7%, 100%]);
  P@R80 41.4% (n=442, Wilson [36.9%, 46.0%]); R@P90 62.7% (n=153, Wilson
  [56.3%, 68.7%]); R@P99 56.6% (n=130, Wilson [50.1%, 62.9%]).
* Prevalence-matched budgets (fusion): 25% budget P 74.7% (n=225) R 73.7%;
  5% budget P 100% (n=45) R 19.7%; 1% budget P 100% (n=9) R 3.9%.
* Held-out typology (fusion, frozen queue): seen 9/190 (4.7%), unseen 0/38
  (0%). The structuring archetype is a generalisation failure for the deployed
  queue — exactly the probe V3 was built to be.
* The diagnostic ablation (fusion minus graph AP 0.9905) is **not** a decision
  basis. It is test-window arithmetic on a synthetic cohort.

## 10. Still circular or unresolved after V3

1. V3 is still synthetic. Behaviour-defined archetypes reduce circularity (they do
   not copy detector thresholds), but generator conventions are shared across
   windows; only one archetype is fully unseen.
2. The legitimate hubs are deliberately adversarial. That tests the rules, but a
   real bank's merchant/payroll distribution differs; no real-world rate is claimed.
3. Graph is still evaluated at the deployed fixed weight (0.30). V3 does not by
   itself justify changing it; weight decisions need train/validation evidence,
   plus public-dataset runs that have not happened (all datasets: not run).
4. Retrain comparison (validation only): deployed behavioural AP 0.5517 vs refit
   0.4901; deployed fusion AP 0.8852 vs refit 0.8816. The candidate was not
   promoted. See `docs/evaluation/RETRAIN_COMPARISON.md`.
5. Latency (5 runs, median): mean 34.09 ms, p50 33.96 ms, p95 48.33 ms, p99
   56.31 ms on this shared 12-CPU dev machine (other processes running: yes).
   See `docs/evaluation/LATENCY_5RUN.md`. No real-time claim.

## 11. Option C proposals (not implemented)

For each option: evidence, mechanism, risk. **Any implementation needs patent
attorney review and user approval before it starts** (Patent Claim 3); this
section is a proposal, not a change.

**C1. Hub/merchant discrimination.** Evidence: 79.17% of legit accounts trigger
`FAN_OUT`; legit out_repeat_ratio is 0.042 (216/672) while mule velocity/fan-out
is high-repeat by design. Mechanism: weight degree by transaction-count and
counterparty-type hints (merchant/beneficiary vs peer), or require higher out-degree
when in-degree and repeat ratio are high. Risk: counterparty-type labels are not
in real bank data; tuning to V3 merchant counts would be circular.

**C2. Time windows.** Evidence: legit hub activity is spread over the 7-day
window while pass-through/fan-in mules act within minutes; the unseen structuring
archetype acts over hours. Mechanism: compute fan-in/fan-out on sub-windows
(e.g. 1h/24h) and on velocity-over-window features. Risk: window choice becomes a
new threshold that must be selected on validation only; adds leakage surface if
the window spans train/test boundaries.

**C3. Transaction-count-aware degrees.** Evidence: legit mean out-degree 5.31 with
out_transactions == out_degree (single low-value payments) vs mule bursts with
20 transactions to 2 beneficiaries (high count, low degree). Mechanism: use
(tx_count, degree) pairs and repeat ratios rather than degree alone. Risk: V3
velocity archetype is built to fit this; gains may not transfer.

**C4. Downgrade graph weight / gate graph on amount concentration.**
Evidence: graph AP 0.4089 (near chance) on V3 and 0/38 unseen recall. Mechanism:
reduce graph fusion weight or require behavioural corroboration before graph can
push an account over the queue threshold. Risk: does not make graph useful; it
limits its harm. Weight change is a product decision, not yet justified without
train/validation and public-dataset evidence.

**C5. Remove graph from the score (Option D).** Not allowed. This proposals list
keeps the engine. Deleting the engine remains out of scope.

## 12. Phase 2.2 addendum — V3.1 tell removal and graph variants

**Status:** diagnostic only. `ml/graph/engine.py` (`graph_rules_v1`) is unchanged
and remains the byte-for-byte default. The variants below live in
`ml/graph/engine_v2.py`, are selected only when `AEGIS_GRAPH_RULES` is set, and
were not promoted.

### 12.1 V3.1 generator and leak audit

V3.1 (`ml/evaluation/generator_v3_1.py`, label
`SYNTHETIC_BEHAVIOUR_DEFINED_V3_1`, data SHA-256
`60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454`) removes the
V3 tells: opaque account/transaction/device identifiers, widened mule counts and
amounts, mule cover income/spending, and legitimate decoys
(`legit_bill_splitter`, `legit_refund_loop`, `legit_dormant_burst`, plus the
existing merchant/payroll/shared-device hubs).

The generator leak audit (`docs/evaluation/LEAK_AUDIT_V3_1.md`) scores train and
validation only:

| Audit | V3 | V3.1 |
| :--- | ---: | ---: |
| Features with univariate strength >= 0.95 | 8 | **0** |
| Strongest feature | `activity_span_days` 1.0000 | `max_amount_ratio` 0.6712 |
| Identifier-token leaks (constant `1.0`) | account/transaction/device ids carried label tokens | none |

What the audit does **not** prove: it is single-feature only. A multivariate,
sequence or graph-only tell is not excluded. V3.1 is a less-circular synthetic
cohort, not a realistic one.

### 12.2 V3.1 headline results (test scored once)

| Method | PR-AUC (95% CI) | P@R50 (alerts; Wilson 95%) |
| :--- | ---: | ---: |
| AEGIS Fusion (deployed, calibrated) | 0.2399 [0.2105, 0.2741] | 26.03% (438; [22.1%, 30.3%]) |
| AEGIS Graph (v1) | 0.2215 [0.1956, 0.2512] | 21.97% (519; [18.6%, 25.7%]) |
| Plain Isolation Forest | 0.3625 [0.3047, 0.4272] | 28.64% (398; [24.4%, 33.3%]) |
| Siloed Threshold | 0.3599 [0.3075, 0.4175] | 32.85% (347; [28.1%, 38.0%]) |
| AEGIS Threat Memory | 0.3833 [0.3293, 0.4555] | 33.53% (340; [28.7%, 38.7%]) |
| XGBoost (supervised upper bound) | 0.7935 [0.7437, 0.8381] | 85.07% (134; [78.1%, 90.1%]) |

The graph is not useful on this cohort, and the deployed fusion does not beat the
siloed rule or a plain Isolation Forest once the V3 tells are removed. The
calibrated fusion selected 0 test alerts on validation-only evidence.

### 12.3 Implemented variants (all config-flagged)

| Variant | Mechanism | Default? |
| :--- | :--- | :--- |
| `v1` | `graph_rules_v1` from `ml/graph/engine.py`, unchanged | **yes** |
| `c1` | Hub/merchant discrimination: require higher degree when counterparties repeat or amounts are hub-like | no |
| `c2` | Fan-in/fan-out/conduit on unique counterparties inside rolling 24h/1h windows | no |
| `c3` | Transaction-count-aware degrees: many transactions to few counterparties is its own pattern | no |
| `v2` | c1 + c2 + c3 combined | no |
| `c4` | Fusion graph weight learned on the **train** window only, grid 0.00-0.60 step 0.05 | no (evaluation only) |

Scoring reconstructs v1's **uncapped** risk total from the published rule
weights, then replaces only the degree-based components, so a saturated v1 score
does not silently suppress the cycle/shared-device components. Any real change to
graph rules needs patent attorney review and user approval.
