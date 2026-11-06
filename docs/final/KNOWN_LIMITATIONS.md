# AEGIS Known Limitations (Phase 2.2)

**Last updated:** 2026-11-06  
**Scope:** the Phase 2.2 gate (V3.1 generator, leak audit, leave-one-archetype-out,
graph v2 variants, signature-free signals, public-dataset status).  
**Rule:** these limitations must travel with any result quoted from this phase.
Legal/regulatory interpretation **needs compliance/legal review**.

---

## 1. The evaluation data is synthetic

Every number in this phase comes from a generator, not from a bank, a
regulator, a licensed public dataset or a customer sample.

- Standard run: V3.1, 900 accounts / 228 mules per window, three chronological
  windows with disjoint account namespaces, seed `20260201`, data SHA-256
  `60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454`.
- V3 comparison run: data SHA-256
  `d872ab7d908576a1a5afeb52a7f20d88275b765c6917ed170e240b871fe9946e`.
- V3.1 removes the identifier tokens, fixed timing and compressed activity
  spans that made V3 easy. It is still a hand-written behavioural taxonomy.
  Removing a tell does not prove realism; it only removes one shortcut.

**Consequence:** AP, precision, recall and PPV from this phase describe pipeline
behaviour on generated data. They are not fraud-detection performance estimates
for a real institution.

## 2. Signature-based detectors miss unseen typologies

The standard V3.1 run holds `structuring_no_topology` out of training and
validation and injects it only into test. On the frozen queue:

- Calibrated AEGIS fusion: **0 of 38** held-out test mules recalled (the
  validation-only cost model selected zero alerts).
- AEGIS graph: **0 of 38**. AEGIS behavioural (deployed and refit): 0 of 38.
  AEGIS temporal: 0 of 38. XGBoost: 0 of 38. Plain Isolation Forest: 2 of 38
  (5.3%).
- The siloed threshold catches 38 of 38 **by construction**: the held-out
  archetype is a structuring pattern and the siloed engine is a structuring
  rule, so this is a known-signature match, not generalisation.
- The deployed fusion at its **raw** threshold 40 recalls 28 of 38, but its
  ranking AP is 0.2399 and its calibrated queue selects no alerts. The raw-queue
  recall is a threshold effect inherited from the siloed term, not evidence that
  the learned layers recognise the unseen typology.

The leave-one-archetype-out probe repeats this for every mule archetype and
reports each result in `docs/evaluation/LOAO.md`. Across the six folds the mean
held-out AP is **0.060** for the deployed fusion and **0.062** for graph v1,
both below the 0.2533 base rate; XGBoost reaches 0.320 mean held-out AP but
still recalls 0 of 38 at its frozen queue. A low held-out AP is the expected
failure mode of a detector built from known signatures. It is a limitation to
disclose, not a bug to tune away on test.

## 3. V3.1 changes the headline result, and that is the point

Removing the generator tells lowered the deployed fusion result substantially:

| Run | Deployed fusion AP (95% CI) | Graph AP (95% CI) | XGBoost AP |
| :--- | ---: | ---: | ---: |
| V3 (Phase 2.1) | 0.8285 [0.7885, 0.8646] | 0.4089 [0.3537, 0.4656] | 0.9999 |
| V3.1 (Phase 2.2) | 0.2399 [0.2105, 0.2741] | 0.2215 [0.1956, 0.2512] | 0.7935 [0.7437, 0.8381] |

The V3 number was partly circular: identifier tokens, fixed transaction counts,
compressed timing and near-perfect pass-through let a model read the archetype.
V3.1 is the more honest measurement. It does **not** show that the deployed
fusion is better than a simple rule or a plain Isolation Forest on this cohort;
it shows that the earlier advantage did not survive tell removal.

## 4. The deployed fusion selected zero alerts on V3.1

On V3.1 the validation AP of the deployed fusion is close to chance
(validation AP 0.2503). The validation-only cost model therefore chose a
threshold that produced **0 test alerts**. We did **not** lower the threshold on
test to manufacture an operating point.

- The ranking metrics (PR-AUC, P@R50, R@P95) are still reported and are
  unaffected by the threshold choice.
- The thresholded queue is reported as 0 alerts with a Wilson interval of
  `[0.0%, 1.7%]` for recall.
- The deployed fusion at the fixed raw threshold 40 is reported separately
  (613 alerts; precision 26.75% [23.40%, 30.39%]; recall 71.93%). It is a
  reference operating point, not a tuned result.
- Any future operating-point change must be made on validation only and recorded
  in the claims register.

## 5. Precision is never reported alone

A precision figure is only meaningful with its alert count and interval. This
phase follows these rules:

- Headline metric: PR-AUC (average precision) with a bootstrap 95% CI.
- Precision at fixed recall 50% and 80%, with alert count and Wilson 95% CI.
- Recall at fixed precision 90%, 95% and 99%, with alert count and Wilson 95% CI.
- Prevalence-matched alert budgets (25%, 5%, 1%) with alert count and interval.
- Prevalence-adjusted PPV at deployment prevalence 25%, 5% and 1%, labelled as
  an analytic extrapolation from measured TPR/FPR, not a re-labelled dataset.
- Threshold sensitivity is retained; a single threshold is not presented as the
  only operating point.

A bare “precision 100%” on a 1-alert queue is not evidence. The queue size and
the interval are part of the claim.

## 6. The graph is experimental and unproven

- `ml/graph/engine.py` is `graph_rules_v1` and remains the byte-for-byte default.
- `ml/graph/engine_v2.py` adds config-flagged variants C1 (hub/merchant
  discrimination), C2 (time-windowed edges), C3 (transaction-count-aware
  degrees) and C4 (graph fusion weight learned on train only). It is selected
  only when `AEGIS_GRAPH_RULES` is set to a non-v1 value.
- No variant is promoted, no default changed and no claim wording changed in
  this phase.
- On the six LOAO folds the mean held-out AP is 0.062 (v1), 0.063 (c1), 0.063
  (c2), 0.060 (c3) and 0.077 (v2), all below the 0.2533 base rate. The C4
  train-only search selects graph weight `0.00` in every fold for every variant.
- Graph v2 results are diagnostic. They do not justify a performance claim, and
  the test-window “fusion minus graph” difference is not used for any decision.

**Status:** experimental / unproven for performance claims. Any graph
performance statement **needs compliance/legal review** and patent attorney
review.

## 7. The V3.1 leak audit has limits

The audit ranks single features by univariate AUC and separately reports
constant identifier-token columns. It does **not** prove the absence of:

- multivariate tells (a combination of weak features that reconstructs the label);
- sequence or graph-only tells that no single audit column captures;
- generator artefacts that a different model family would exploit.

“0 features above 0.95” in `LEAK_AUDIT_V3_1.md` means no single audited feature
crosses that threshold. It is not a proof of non-circularity.

## 8. Public datasets are NOT RUN

`data/` contains only `data/sample/` and `data/README.md`. No IBM AML, PaySim or
Elliptic file is present.

- All six public-dataset rows report **NOT RUN** with the missing filename.
- No download, substitution, synthetic stand-in or inferred result is used.
- Licence cautions (CDLA-Sharing-1.0, CC BY-SA 4.0, CC BY-NC-ND 4.0) and the
  “needs legal review before any commercial or bank-facing use” flag are in
  `data/README.md`.
- Any public-dataset result added later must include the exact filename, source,
  licence and SHA-256, and must not be mixed with synthetic results.

## 9. No production, regulatory or latency claim

- The platform is a research and evaluation system. It is not certified for
  production banking use.
- No real-time or sub-100 ms claim is made. Latency is reported as
  mean/p50/p95/p99 from a reproducible synthetic run on a shared dev machine.
- The transformer has no verified checkpoint and remains degraded and excluded
  from the fused score.
- The database is mutable SQLite. There is no immutable, append-only or
  cryptographically signed audit ledger.
- Job state is in process memory and is lost on restart.
- The Docker Compose stack has not been built or run end-to-end in this
  environment.

## 10. What would change these limitations

1. A licensed, independently labelled bank or public dataset loaded locally with
   a recorded SHA-256 and licence review.
2. A pre-registered evaluation on data that no one on the team has tuned on.
3. Evidence that a signature-free signal or a graph variant generalises across
   held-out archetypes on validation **and** on an independent dataset.
4. An independent security, model-risk and compliance review.

Until then, every result in this repository is a synthetic engineering
measurement, not a production performance claim.
