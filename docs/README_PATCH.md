# README Patch (Phase 2.2)

`README.md` is a user-owned file and is **not modified** by this phase. Apply the
blocks below manually, or use this document as the source of truth for a later
README rewrite. Every number here comes from
`docs/evaluation/phase2_2_artifact.json` (V3.1, seed `20260201`, data SHA-256
`60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454`) or from the
committed Phase 2.1 V3 artifact. Nothing is inferred.

Legal/regulatory wording in this patch **needs compliance/legal review**.

---

## Patch 1: status block (currently line 13)

**Find**

> **Status:** research and evaluation platform. It is not certified for production banking use. Detection models are trained and evaluated on synthetic, detector-aligned data; independent validation has not been performed.

**Replace with**

> **Status:** research and evaluation platform. It is not certified for production banking use. The current generator (V3.1) removes the identifier and timing tells found in V3, but the cohort is still synthetic. Independent validation on real or licensed bank data has not been performed. Every legal, regulatory or bank-facing use **needs compliance/legal review**.

---

## Patch 2: stage count (currently line 19)

The README says “AEGIS runs twelve pipeline stages.” The canonical configuration
has twelve entries, but the orchestrator executes ten computational stages by
design; ingestion and final dossier packaging sit outside it. The old sentence
therefore implies more executed stages than the code runs.

**Find**

> AEGIS runs twelve pipeline stages. The canonical list lives in [`config/pipeline_stages.json`](config/pipeline_stages.json) and is the single source of truth for the README, the API orchestrator trace, the investigation job definitions and the web UI.

**Replace with**

> The canonical stage model has twelve entries in [`config/pipeline_stages.json`](config/pipeline_stages.json), which is the single source of truth for the README, the API trace, the investigation job definitions and the web UI. The orchestrator executes ten computational stages by design: data ingestion and final dossier packaging are performed outside the orchestrator, so “twelve stages” describes the end-to-end workflow, not twelve in-process steps. Durations are reported per executed stage in [`docs/EVALUATION.md`](docs/EVALUATION.md).

---

## Patch 3: Formal Verification naming (currently lines 30 and 58)

Keep the stage identifier `FORMAL_VERIFICATION` for configuration compatibility,
but make the display wording unambiguous. The stage is an assertion checker and
not a theorem prover, and no anti-hallucination percentage is claimed.

**Find**

> | 8 | `FORMAL_VERIFICATION` | Rule-Based Evidence Verification |

**Replace with**

> | 8 | `FORMAL_VERIFICATION` | Rule-Based Evidence Verification (not a theorem prover) |

**Find**

> [8] FORMAL_VERIFICATION ─────────► rule-based ledger checks on evidence and claims

**Replace with**

> [8] FORMAL_VERIFICATION ─────────► rule-based ledger checks on evidence and claims (assertion checker; the identifier is retained for config compatibility)

---

## Patch 4: evidence-verification text (currently lines 109-111)

The README still says narrative claim verification “is not yet wired into the
pipeline.” It is wired through the dossier gate. Replace the stale sentence.

**Find**

> ### 7. Rule-Based Evidence Verification ([`ml/verification/engine.py`](ml/verification/engine.py))
> - Checks evidence items and cited identifiers against the ledger: account existence, transaction existence, participant match and non-null observed values.
> - This is an assertion checker, not a theorem prover. LLM narrative claim verification exists in the module but is not yet wired into the pipeline.

**Replace with**

> ### 7. Rule-Based Evidence Verification ([`ml/verification/engine.py`](ml/verification/engine.py))
> - Checks evidence items and cited identifiers against the ledger: account existence, transaction existence, participant match and non-null observed values.
> - LLM narrative claims are verified before dossier release by
>   `ml/verification/gate.py`; ungrounded narratives are withheld, confidence is
>   capped and the risk label is capped.
> - This is an assertion checker, not a theorem prover. No anti-hallucination
>   rate has been measured, so **no percentage is claimed**.

---

## Patch 5: locally hosted intelligence (currently lines 117-119)

**Find**

> ### 9. Locally Hosted Intelligence ([`ml/llm/client.py`](ml/llm/client.py))
> - Optional local Ollama (`llama3`) narrative generation, on-premise.
> - Advisory only. If Ollama is unavailable, a deterministic template is returned. Narrative claims are not yet independently verified before display (tracked as B1 in the correctness sprint).

**Replace with**

> ### 9. Locally Hosted Intelligence ([`ml/llm/client.py`](ml/llm/client.py))
> - Optional local Ollama (`llama3`) narrative generation, on-premise.
> - Advisory only. If Ollama is unavailable, a deterministic template is returned.
> - Every generated narrative passes through the rule-based verification gate
>   before a dossier is released. Verification is fail-closed, but it is not a
>   formal proof and no anti-hallucination percentage is claimed.

---

## Patch 6: benchmark section (currently lines 124-138)

The old table reports a single run with precision 100.00%, recall 52.00%,
F1 0.6842 and FPR 0.00%, and a stale sentence about a broken latency report.
Those numbers mixed a raw threshold with a calibrated operating point and are
withdrawn. Replace the whole section with the block below.

**Find** (the whole block from `## 📊 Empirical Evaluation & Benchmarks` through the
sentence ending “Both are scheduled for the validation sprint (B1/B7).”)

**Replace with**

> ## 📊 Empirical Evaluation & Benchmarks
>
> The full protocol, every interval and the threshold-sensitivity table live in
> [`docs/EVALUATION.md`](docs/EVALUATION.md). The current run is V3.1, a synthetic
> cohort whose generator tells were reduced in Phase 2.2. It is **not**
> independent validation.
>
> **Dataset:** `SYNTHETIC_BEHAVIOUR_DEFINED_V3_1`; 900 accounts / 228 mules per
> window; three chronological windows with disjoint account namespaces; seed
> `20260201`; data SHA-256
> `60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454`.
>
> PR-AUC is the headline. `P@R50` is precision when the ranking first reaches 50%
> recall; `R@P95` is recall among prefixes whose precision is at least 95%. Every
> precision value carries its alert count and Wilson 95% interval.
>
> | Method | PR-AUC (95% CI) | P@R50 (alerts; Wilson 95%) | R@P95 (alerts; Wilson 95%) |
> | :--- | ---: | ---: | ---: |
> | Siloed Threshold | 0.3599 [0.3075, 0.4175] | 32.85% (n=347; [28.1%, 38.0%]) | 2.63% (n=6; [1.2%, 5.6%]) |
> | Plain Isolation Forest (train-only) | 0.3625 [0.3047, 0.4272] | 28.64% (n=398; [24.4%, 33.3%]) | 1.75% (n=4; [0.7%, 4.4%]) |
> | XGBoost (supervised upper bound) | 0.7935 [0.7437, 0.8381] | 85.07% (n=134; [78.1%, 90.1%]) | 35.96% (n=86; [30.0%, 42.4%]) |
> | AEGIS Temporal | 0.2775 [0.2425, 0.3207] | 31.58% (n=361; [27.0%, 36.5%]) | n/a (0 alerts) |
> | AEGIS Behavioral (deployed) | 0.2698 [0.2338, 0.3191] | 27.80% (n=410; [23.7%, 32.3%]) | n/a (0 alerts) |
> | AEGIS Behavioral (train-window refit) | 0.2765 [0.2351, 0.3302] | 26.89% (n=424; [22.9%, 31.3%]) | 1.32% (n=3; [0.4%, 3.8%]) |
> | AEGIS Graph (experimental / unproven for performance claims) | 0.2215 [0.1956, 0.2512] | 21.97% (n=519; [18.6%, 25.7%]) | n/a (0 alerts) |
> | AEGIS Threat Memory | 0.3833 [0.3293, 0.4555] | 33.53% (n=340; [28.7%, 38.7%]) | n/a (0 alerts) |
> | AEGIS Fusion (deployed, raw threshold 40) | 0.2399 [0.2105, 0.2741] | 26.03% (n=438; [22.1%, 30.3%]) | n/a (0 alerts) |
> | AEGIS Fusion (deployed, calibrated) | 0.2399 [0.2105, 0.2741] | 26.03% (n=438; [22.1%, 30.3%]) | n/a (0 alerts) |
>
> On V3.1 the deployed fusion does **not** beat the siloed rule, the plain
> Isolation Forest, threat memory or XGBoost. That is the honest result after
> removing the V3 generator tells; V3's higher fusion number was partly circular.
> The validation-only cost model selected a threshold that produced **0 test
> alerts**, and the threshold was **not** lowered on test; the raw threshold 40
> queue is shown for reference (613 alerts, precision 26.75% [23.40%, 30.39%],
> recall 71.93%). `XGBoost` is a supervised upper bound fitted on generated
> labels; it is not deployable on unlabelled bank data.
>
> ### Prevalence-adjusted PPV (extrapolation, not a re-labelled dataset)
>
> For the deployed fusion at its raw threshold 40 operating point:
>
> | Deployment prevalence | PPV | Alerts per 1,000 accounts | Recall | FPR |
> | ---: | ---: | ---: | ---: | ---: |
> | 25% | 26.41% | 680.98 | 71.93% | 66.82% |
> | 5% | 5.36% | 670.76 | 71.93% | 66.82% |
> | 1% | 1.08% | 668.71 | 71.93% | 66.82% |
>
> These PPVs are computed analytically from the measured TPR/FPR. They are an
> extrapolation to a deployment prevalence, not a measurement on a
> prevalence-matched dataset.
>
> ### Prevalence-matched alert budgets (deployed fusion, raw threshold 40)
>
> | Budget | Alerts | Precision (Wilson 95%) | Recall |
> | ---: | ---: | ---: | ---: |
> | 25% | 225 | 19.56% [14.9%, 25.2%] | 19.30% |
> | 5% | 45 | 0.00% [0.0%, 7.9%] | 0.00% |
> | 1% | 9 | 0.00% [0.0%, 29.9%] | 0.00% |
>
> Latency is reported as mean/p50/p95/p99 from a reproducible synthetic run in
> [`docs/evaluation/LATENCY_5RUN.md`](docs/evaluation/LATENCY_5RUN.md). No
> sub-100 ms or real-time claim is made. No anti-hallucination rate is claimed.

---

## Patch 7: database and ledger wording

The README uses the word “ledger” correctly (a mutable SQLite store), but any
future text must not call it immutable. If an “immutable database” or
“cryptographic audit chain” phrase appears in a draft, replace it with:

> The database is a mutable SQLite store. Verification is ledger-grounded: every
> evidence item and narrative claim is checked against stored transactions.
> There is no append-only, hash-chained or cryptographically signed audit ledger.

---

## Patch 8: Docker Compose / deployment wording (currently lines 204-210)

**Find**

> ### Option 2: Docker Compose
>
> ```bash
> docker compose up --build
> ```

**Replace with**

> ### Option 2: Docker Compose (development only; not verified end-to-end)
>
> ```bash
> docker compose up --build
> ```
>
> The Compose stack has not been built or run in this environment and is not a
> production deployment. It defaults to `ENVIRONMENT=production` and requires
> `SECRET_KEY` and `DB_PASSWORD`; the database wiring still uses SQLite. Treat it
> as a research shell. Any bank-facing deployment **needs compliance/legal review**
> plus an independent security review.

---

## Patch 9: test and benchmark commands (currently lines 220-224)

**Find**

> Run the benchmark evaluation harness (currently generated synthetic data; the latency report is known to be broken):
>
> ```bash
> python scripts/evaluate_pipeline.py
> ```

**Replace with**

> Run the current synthetic benchmark (V3.1 generator; test scored once after a
> validation-only freeze):
>
> ```bash
> python scripts/evaluate_pipeline.py --generator v3_1
> ```
>
> Reproduce the V3 comparison and the leak audit:
>
> ```bash
> python scripts/evaluate_pipeline.py --generator v3
> python scripts/audit_leaks.py --generator v3 --output docs/evaluation/leak_audit_v3.json --markdown docs/evaluation/LEAK_AUDIT_V3.md
> python scripts/audit_leaks.py --generator v3_1 --output docs/evaluation/leak_audit_v3_1.json --markdown docs/evaluation/LEAK_AUDIT_V3_1.md
> ```
>
> Run the leave-one-archetype-out probe:
>
> ```bash
> python scripts/leave_one_archetype_out.py
> ```

---

## What this patch does not do

- It does not add a production, regulatory or real-time claim.
- It does not change the graph engine, its rules or its default. Graph remains
  **experimental / unproven for performance claims**.
- It does not publish, push or deploy anything.
- It does not replace the withdrawn-claims table in
  [`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md); apply both together.
