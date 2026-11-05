# Graph Engine Root-Cause Note (Phase 2.1)

**Status:** diagnostic only. No graph rule, threshold or fusion weight was changed in
Phase 2.1. This note explains why the graph engine scores legitimate accounts as
highly as mule accounts on the Phase 2.1 synthetic cohort, and lists the options.
**Evidence:** `docs/evaluation/graph_diagnostics.json` (regenerated from the final
artifact), `docs/evaluation/phase2_1_artifact.json`, `scripts/graph_diagnostics.py`.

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
   as the only benchmark for now?
2. If B is approved, should the V3 cohort keep the same 672/228 prevalence, or add
   the 1% / 2.6% / 10% prevalence variants from
   `docs/research/02_DATASETS_AND_EVALUATION.md`?
3. Is a later graph-rule change (option C) acceptable in principle, given that it
   touches Patent Claim 3 and needs attorney review before any filing or investor
   material?
