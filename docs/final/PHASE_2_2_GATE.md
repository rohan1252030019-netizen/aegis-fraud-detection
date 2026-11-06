# Phase 2.2 Gate Report

**Status:** Phase 2.2 complete. **Phase 2.3 has not started.**
**Date:** 2026-11-06
**Scope:** generator leak audit, V3.1 tell removal, leave-one-archetype-out
(LOAO) generalisation evidence, graph v2 variants C1-C4, signature-free signals,
public-dataset status, README patch and known limitations.
**Rule:** every number below comes from the artifacts named in each section. No
number is estimated, inferred or copied from a previous phase. Legal/regulatory
interpretation **needs compliance/legal review**.

---

## 1. Protocol and provenance

| Property | V3 (Phase 2.1, retained) | V3.1 (Phase 2.2) |
| :--- | :--- | :--- |
| Dataset label | `SYNTHETIC_BEHAVIOUR_DEFINED_V3` | `SYNTHETIC_BEHAVIOUR_DEFINED_V3_1` |
| Generator | `ml/evaluation/generator_v3.py` | `ml/evaluation/generator_v3_1.py` |
| Data SHA-256 | `d872ab7d908576a1a5afeb52a7f20d88275b765c6917ed170e240b871fe9946e` | `60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454` |
| Accounts / mules per window | 900 / 228 | 900 / 228 |
| Test base rate | 0.2533 | 0.2533 |
| Seed / end time | `20260201` / `2026-11-05T00:00:00+00:00` | `20260201` / `2026-11-05T00:00:00+00:00` |
| Artifact | `docs/evaluation/phase2_1_artifact.json` | `docs/evaluation/phase2_2_artifact.json` |
| Rendered report | `docs/evaluation/EVALUATION_V3.md` | `docs/EVALUATION.md` |

* Three chronological windows with disjoint account namespaces: train ->
  validation -> test.
* Models are fitted on train only, calibrated and threshold-selected on
  validation only, and test is scored once. No test-window number is used for
  any selection.
* Standard V3.1 run holds `structuring_no_topology` out of **train and
  validation**; it appears only in test (38 mules).
* LOAO repeats this for each of the six mule archetypes: train **and**
  validation exclude the held-out archetype; only test contains it. One test
  scoring per fold.
* C4 learns the graph fusion weight on **train only**, grid `0.00-0.60` step
  `0.05`.

## 2. Generator leak audit

Artifacts: `docs/evaluation/LEAK_AUDIT_V3.md`,
`docs/evaluation/LEAK_AUDIT_V3_1.md`, `leak_audit_v3.json`,
`leak_audit_v3_1.json`. Audit windows: train + validation only.

### 2.1 Single-feature tells (strength = max(AUC, 1-AUC), threshold 0.95)

| V3 feature | Strength | V3.1 counterpart |
| :--- | ---: | :--- |
| `activity_span_days` | 1.0000 | 0.6010 |
| `amount_p95_over_median` | 1.0000 | 0.6166 |
| `median_gap_minutes` | 1.0000 | 0.5319 |
| `in_out_amount_ratio` | 0.9994 | 0.6544 |
| `net_flow_ratio` | 0.9994 | 0.6544 |
| `send_recv_ratio` | 0.9994 | 0.6557 |
| `burstiness` | 0.9930 | 0.5246 |
| `amount_cv` | 0.9815 | 0.6386 |

V3: **8 features >= 0.95**. V3.1: **0 features >= 0.95**, strongest
`max_amount_ratio` 0.6712.

### 2.2 Identifier-token leaks (constant columns)

| Column | V3 | V3.1 |
| :--- | :--- | :--- |
| `account_id_labelled` | constant `1.0` -> **LEAK** | constant `0.0` |
| `tx_id_labelled_fraction` | constant `1.0` -> **LEAK** | constant `0.0` |
| `device_id_labelled` | varying (tokens by archetype) | constant `0.0` |

V3 was recoverable from the id strings alone. V3.1 uses opaque hashed ids
(`ACC_TE31_...`, `TXN_...`, `DEV_...`) and no label token survives.

### 2.3 Engine validation AUC (audit windows)

| Engine | V3 | V3.1 |
| :--- | ---: | ---: |
| XGBoost | 1.0000 | 0.9383 |
| AEGIS Temporal | 0.9785 | 0.5976 |
| AEGIS Fusion | 0.9237 | 0.5458 |
| Plain Isolation Forest | 0.8874 | 0.5367 |
| AEGIS Threat Memory | 0.8608 | 0.6094 |
| AEGIS Behavioral | 0.7398 | 0.5292 |
| AEGIS Graph | 0.6511 | 0.4442 (strength 0.5558) |

**Limits:** the audit is univariate. It does not exclude multivariate,
sequence-level or graph-only tells. "0 features above 0.95" is not a proof of
non-circularity; it means the largest single-column shortcut V3 had is gone.

## 3. V3 vs V3.1 — test scored once

| Method | V3 PR-AUC (95% CI) | V3.1 PR-AUC (95% CI) | V3.1 P@R50 (alerts; Wilson 95%) | V3.1 R@P95 (alerts; Wilson 95%) |
| :--- | ---: | ---: | ---: | ---: |
| Siloed Threshold | 0.7312 [0.6747, 0.7884] | 0.3599 [0.3075, 0.4175] | 32.85% (347; [28.1%, 38.0%]) | 2.63% (6; [1.2%, 5.6%]) |
| Plain Isolation Forest (train-only) | 0.7671 [0.7194, 0.8125] | 0.3625 [0.3047, 0.4272] | 28.64% (398; [24.4%, 33.3%]) | 1.75% (4; [0.7%, 4.4%]) |
| XGBoost (supervised upper bound) | 0.9999 [0.9996, 1.0000] | 0.7935 [0.7437, 0.8381] | 85.07% (134; [78.1%, 90.1%]) | 35.96% (86; [30.0%, 42.4%]) |
| AEGIS Temporal | 0.8092 [0.7615, 0.8547] | 0.2775 [0.2425, 0.3207] | 31.58% (361; [27.0%, 36.5%]) | n/a (0 alerts) |
| AEGIS Behavioral (deployed B4) | 0.6585 [0.5986, 0.7163] | 0.2698 [0.2338, 0.3191] | 27.80% (410; [23.7%, 32.3%]) | n/a (0 alerts) |
| AEGIS Behavioral (train-window refit) | 0.5972 [0.5363, 0.6555] | 0.2765 [0.2351, 0.3302] | 26.89% (424; [22.9%, 31.3%]) | 1.32% (3; [0.4%, 3.8%]) |
| AEGIS Graph | 0.4089 [0.3537, 0.4656] | 0.2215 [0.1956, 0.2512] | 21.97% (519; [18.6%, 25.7%]) | n/a (0 alerts) |
| AEGIS Threat Memory | 0.8463 [0.8055, 0.8821] | 0.3833 [0.3293, 0.4555] | 33.53% (340; [28.7%, 38.7%]) | n/a (0 alerts) |
| AEGIS Fusion (deployed, raw threshold 40) | 0.8285 [0.7885, 0.8646] | 0.2399 [0.2105, 0.2741] | 26.03% (438; [22.1%, 30.3%]) | n/a (0 alerts) |
| AEGIS Fusion (deployed, calibrated) | 0.8285 [0.7885, 0.8646] | 0.2399 [0.2105, 0.2741] | 26.03% (438; [22.1%, 30.3%]) | n/a (0 alerts) |
| AEGIS Fusion (train-window refit, calibrated) | 0.8397 [0.8031, 0.8746] | 0.2314 [0.2023, 0.2646] | 25.73% (443; [21.9%, 30.0%]) | n/a (0 alerts) |

All values are read from the two artifacts; nothing is recomputed by hand.

**Reading, honestly:**

* Removing the V3 tells cut the deployed fusion from AP 0.8285 to **0.2399**,
  which is **below the 0.2533 test base rate**. The ranking is marginally
  anti-correlated on this cohort.
* XGBoost falls from 0.9999 to 0.7935. It remains the strongest ranking, but it
  is supervised on generated labels and is not deployable on unlabelled bank
  data.
* The graph falls from 0.4089 to **0.2215**, also below base rate.
* The validation-only cost model selected **0 test alerts** for the calibrated
  fusion (validation AP 0.2503). The threshold was **not** lowered on test. The
  fixed raw threshold 40 queue is reported for reference: 613 alerts, precision
  26.75% [23.40%, 30.39%], recall 71.93% [65.77%, 77.36%].
* Prevalence-adjusted PPV (raw threshold 40, analytic extrapolation from measured
  TPR/FPR): 26.41% at 25% prevalence, 5.36% at 5%, 1.08% at 1%; 680.98 / 670.76
  / 668.71 alerts per 1,000 accounts; recall 71.93%, FPR 66.82%.
* Prevalence-matched budgets (raw threshold 40): 25% -> 225 alerts, precision
  19.56% [14.9%, 25.2%], recall 19.30%; 5% -> 45 alerts, precision 0.00%
  [0.0%, 7.9%]; 1% -> 9 alerts, precision 0.00% [0.0%, 29.9%].

## 4. Held-out typology (`structuring_no_topology`, 38 test mules)

Frozen queue per method. Recalls are descriptive test-set measurements, not a
selection signal.

| Method | Seen recall | Unseen recall | Unseen mean score | Seen mean score |
| :--- | ---: | ---: | ---: | ---: |
| Siloed Threshold | 138/190 (72.63%) | **38/38 (100%)** | 55.58 | 4.05 |
| Plain Isolation Forest | 0/190 | 2/38 (5.26%) | 0.047 | -0.058 |
| XGBoost | 9/190 (4.74%) | 0/38 | 0.292 | 0.737 |
| AEGIS Temporal | 0/190 | 0/38 | 32.89 | 36.76 |
| AEGIS Behavioral (deployed B4) | 0/190 | 0/38 | 71.56 | 59.52 |
| AEGIS Behavioral (train-window refit) | 0/190 | 0/38 | 84.79 | 61.23 |
| AEGIS Graph | 0/190 | 0/38 | 46.05 | 51.03 |
| AEGIS Threat Memory | 0/190 | 0/38 | 47.96 | 62.60 |
| AEGIS Fusion (deployed, raw threshold 40) | 136/190 (71.58%) | 28/38 (73.68%) | 44.72 | 45.64 |
| AEGIS Fusion (deployed, calibrated) | 0/190 | 0/38 | 44.72 | 45.64 |
| AEGIS Fusion (train-window refit, calibrated) | 0/190 | 0/38 | 48.03 | 46.07 |

**Reading:** the siloed rule catches the held-out archetype **by construction**
— it is a structuring rule and the archetype is a structuring pattern. That is
a known-signature match, not generalisation. Every learned engine recalls **0 of
38** at its frozen queue. The raw-threshold fusion inherits the siloed term, so
its 28/38 is a threshold effect, not unseen-typology recognition. The honest
statement is: **the learned layers do not generalise to an unseen typology.**

## 5. Signature-free candidate signals (validation-only decision)

`ml/evaluation/signature_free.py`: `peer_deviation`,
`self_history_deviation`, `counterparty_novelty`, `balance_flow_shape`. Each is
computed without any archetype label or detector threshold.

Per LOAO fold, validation excludes the held-out archetype. AP is measured on
validation only; the test column is descriptive and is **not** used to decide.

| Signal | Validation AP range | Mean held-out test AP | Decision |
| :--- | ---: | ---: | :--- |
| `peer_deviation` | 0.218-0.331 | 0.145 | research candidate; not integrated |
| `self_history_deviation` | 0.207-0.241 | 0.046 | **drop** |
| `counterparty_novelty` | 0.302-0.424 | 0.082 | research candidate; not integrated |
| `balance_flow_shape` | 0.313-0.439 | 0.107 | research candidate; not integrated |

The random-ranking AP on these folds is the base rate, 0.2533.
`self_history_deviation` is at or below base rate on validation in every fold, so
it is dropped. The other three are 0.03-0.10 AP above base rate on validation —
too small to justify a fusion change, and their held-out test AP collapses. They
stay offline research code, are **not** added to the fusion, and carry no claim.

## 6. Graph v1 vs v2 (LOAO, mean held-out AP over six folds)

| Variant | Mean held-out AP | Mean held-out recall |
| :--- | ---: | ---: |
| `v1` (default, unchanged) | 0.062 | 0.000 |
| `c1` hub/merchant discrimination | 0.063 | 0.000 |
| `c2` time-windowed edges | 0.063 | 0.000 |
| `c3` transaction-count-aware degrees | 0.060 | 0.000 |
| `v2` (c1+c2+c3) | 0.077 | 0.009 |
| C4 fusion weight learned on train | `0.00` for every variant in every fold | — |

**Conclusion:** no variant improves generalisation over v1 on held-out
archetypes, and the train-only weight search chooses **zero** graph weight in all
six folds. Graph v1 remains byte-for-byte the default; v2 stays
config-flagged and experimental. No rule, weight or claim wording changed.

## 7. LOAO per-archetype held-out results

Mean AP on the held-out archetype; second value is recall at each method's frozen
queue. All six folds: train and validation exclude the archetype.

| Method | fanin_sweep | rapid_passthrough | cycle_ring | fanout_dispersal | velocity_no_topology | structuring_no_topology | Mean AP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| AEGIS Fusion (deployed, calibrated) | 0.072 / 0.000 | 0.058 / 0.000 | 0.064 / 0.000 | 0.055 / 0.000 | 0.041 / 0.000 | 0.069 / 0.000 | 0.060 |
| Graph v1 alone | 0.058 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.051 / 0.000 | 0.049 / 0.000 | 0.049 / 0.000 | 0.062 |
| Graph v2 alone | 0.045 / 0.000 | 0.049 / 0.000 | 0.156 / 0.026 | 0.045 / 0.000 | 0.099 / 0.000 | 0.069 / 0.026 | 0.077 |
| Plain Isolation Forest | 0.040 / 0.000 | 0.039 / 0.000 | 0.103 / 0.000 | 0.060 / 0.000 | 0.205 / 0.000 | 0.263 / 0.026 | 0.118 |
| XGBoost | 0.516 / 0.000 | 0.662 / 0.000 | 0.262 / 0.000 | 0.210 / 0.000 | 0.031 / 0.000 | 0.239 / 0.000 | 0.320 |

Full per-method tables, Wilson intervals and validation columns:
`docs/evaluation/LOAO.md`, `docs/evaluation/loao_results.json`.

**Reading:** every unsupervised AEGIS component ranks the held-out archetype
**worse than random** (AP below the 0.2533 base rate). XGBoost partially
transfers on some folds because it is supervised on the binary mule/legit label
across the other five archetypes, but it still misses every held-out account at
its frozen queue. This is the expected failure mode of a signature-based
detector, and it is the most important result in this phase.

## 8. Public datasets

`data/` contains only `data/sample/` and `data/README.md`. Every loader reports
`not run`; nothing is downloaded, substituted or inferred.

| Dataset | Missing file(s) | Licence | Caution |
| :--- | :--- | :--- | :--- |
| `ibm_aml_hi_small` | `HI-Small_Trans.csv` | CDLA-Sharing-1.0 | SA; needs legal review |
| `ibm_aml_hi_medium` | `HI-Medium_Trans.csv` | CDLA-Sharing-1.0 | SA; needs legal review |
| `ibm_aml_li_small` | `LI-Small_Trans.csv` | CDLA-Sharing-1.0 | SA; needs legal review |
| `ibm_aml_li_medium` | `LI-Medium_Trans.csv` | CDLA-Sharing-1.0 | SA; needs legal review |
| `paysim` | `PS_20174392719_1491204439457_log.csv` | CC BY-SA 4.0 | SA; needs legal review |
| `elliptic` | `elliptic_txs_features.csv`, `elliptic_txs_classes.csv`, `elliptic_txs_edgelist.csv` | CC BY-NC-ND 4.0 | NC + ND; needs legal review |

Evidence: `docs/evaluation/PUBLIC_DATASETS.md`,
`docs/evaluation/public_datasets.json`. `.gitignore` excludes `data/*` except
`data/README.md` and `data/sample/` (verified with `git check-ignore`). No
public-dataset result is claimed in this phase.

## 9. What is still circular or unresolved

1. **Synthetic only.** V3.1 is a hand-written behavioural taxonomy with the
   worst tells removed. Removing a tell does not make the cohort realistic.
2. **Single-feature audit.** Multivariate, sequence-level and graph-only tells
   are not excluded by the leak audit.
3. **Held-out AP below base rate.** The deployed fusion and graph rank unseen
   archetypes worse than random. The pipeline has no demonstrated generalisation
   mechanism.
4. **Validation AP near chance.** The validation-only cost model chose zero
   alerts; no operating point on V3.1 is supported by the evidence.
5. **Graph.** v1 is untested for performance; v2/C1-C4 do not help on held-out
   folds; C4 selects zero weight on train.
6. **Signals.** Three signals are marginal on validation and collapse on
   held-out test; none is integrated.
7. **XGBoost** is a supervised upper bound on generated labels, not a deployable
   detector.
8. **Public data absent.** All six public datasets are `not run`.
9. **Deployed artifacts retained.** On V3 the refit did not improve validation
   (behavioural AP 0.5517 deployed vs 0.4901 refit; fusion 0.8852 vs 0.8816), so
   the deployed artifacts were not replaced and no candidate was promoted.
10. **Latency and claims.** No new latency work was done in Phase 2.2. No
    production, regulatory, real-time or sub-100 ms claim is made.

## 10. Tests and reproduction

* `python -m pytest tests -q` — result recorded in
  `docs/evaluation/pytest_phase22.log`; Phase 2.2 adds
  `tests/test_phase2_2.py` (14 tests: V3.1 opacity, determinism, decoys,
  sender-owned devices, LOAO split, graph default/flag/variant equivalence,
  signature-free determinism, constant-column audit, C4 weight).
* `python scripts/evaluate_pipeline.py --accounts 900 --mules 228 --seed 20260201 --end-time 2026-11-05T00:00:00+00:00 --generator v3_1`
* `python scripts/audit_leaks.py --generator v3 --output docs/evaluation/leak_audit_v3.json --markdown docs/evaluation/LEAK_AUDIT_V3.md`
* `python scripts/audit_leaks.py --generator v3_1 --output docs/evaluation/leak_audit_v3_1.json --markdown docs/evaluation/LEAK_AUDIT_V3_1.md`
* `python scripts/leave_one_archetype_out.py --accounts 900 --mules 228 --seed 20260201 --end-time 2026-11-05T00:00:00+00:00 --bootstrap 300`
* `python scripts/evaluate_public.py`
* `python scripts/render_evaluation.py --artifact docs/evaluation/phase2_1_artifact.json --output docs/evaluation/EVALUATION_V3.md`

## 11. Recommended next decision

Phase 2.2 closes with a negative but honest result: after removing the generator
tells, no AEGIS engine beats a plain Isolation Forest or the siloed rule, and no
engine generalises to a held-out archetype. The deployed models are unchanged.

| Option | What happens | Consequence | Recommendation |
| :--- | :--- | :--- | :--- |
| **A. Close Phase 2.2; acquire real or licensed data before more modelling** | No model change. Operator places at least one public dataset locally with a recorded SHA-256 and licence review, or a licensed bank sample is obtained | First non-synthetic evidence; unblocks every open question | **Recommended** |
| **B. Start Phase 2.3 with a generalisation-first detector** (learned representation trained across archetypes, evaluated LOAO) | New modelling phase; keeps graph and fusion as-is | Attacks the actual failure, but on synthetic data it may reproduce the same circularity | Allowed only after explicit user go |
| **C. Downgrade or remove graph/fusion from the score** | Product and patent-claim change | Contradicts the instruction not to delete patent-relevant engines; needs attorney review | Not recommended |

**No Phase 2.3 work has started.** Awaiting an explicit decision.
