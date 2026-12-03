# AEGIS Evaluation Report

**Run date:** 2026-11-27  
**Environment:** Windows, Python 3.13, CPU-only  
**Code state:** post-upgrade (203 tests passing)

---

## 1. What Was Actually Measured

### 1.1 Live pipeline — synthetic sample

Command: `pipeline_orchestrator.run_account_investigation("ACC_1024", sample_df)`

Dataset: `data/sample/transactions.csv`, 500 transactions, synthetic.

| Field | Result |
|---|---|
| Account | `ACC_1024` |
| Composite score | **63.8 / 100** |
| Risk level | **HIGH** |
| Classification | **POTENTIAL_MULE** |
| Raw weighted score | 57.4 |
| Layer coverage | 0.90 |
| Missing layers | `["contextual"]` |
| Engine disagreement | 28.31 |
| Confidence | 0.86 |
| SHAP model | `IsolationForest_TreeExplainer` |
| SHAP status | **VERIFIED** |
| SHAP additivity error | 0.0 |
| Transformer | `MISSING_METADATA` (0.0, excluded) |
| Verification | VERIFIED |
| Narrative | PASS (deterministic provider) |

Layer contributions:

| Layer | Contribution |
|---|---:|
| Temporal | 15.28 |
| Behavioral | 16.81 |
| Graph | 31.67 |
| Historical | 0.00 |
| Contextual | 0.00 (missing) |

The contextual layer is reported as **missing**, not zero risk. Its weight is
redistributed, which is why the composite (63.8) is higher than the raw weighted
sum (57.4).

### 1.2 Latency — five runs, same account

| Run | Milliseconds |
|---|---:|
| 1 (warm-up) | 795.0 |
| 2 | 69.7 |
| 3 | 108.2 |
| 4 | 82.2 |
| 5 | 76.4 |
| **Median** | **82.2** |

This is a single-account, 500-row, CPU-only measurement. It is not a
throughput claim and does not cover large datasets.

### 1.3 Test suite

```
python -m pytest -q
193 passed (run time varies with machine load)
```

---

## 2. Synthetic Benchmark (existing, circular)

The historical V3 benchmark in `docs/EVALUATION.md` is **synthetic and
detector-aligned**. It is not independent validation. It is retained for
regression comparison only.

| Metric | Siloed Baseline | AEGIS Multi-Layer |
|---|---:|---:|
| Precision | 100.00% | 24.05% |
| Recall | 52.00% | 76.00% |
| F1 | 0.6842 | 0.3654 |
| FPR | 0.00% | 75.00% |
| Accuracy | 88.57% | 37.14% |

These numbers must not be quoted as real-world performance.

---

## 3. Public Dataset Evaluation

Harness: `scripts/evaluate_public.py`  
Report: `docs/evaluation/PUBLIC_DATASETS.md`

| Dataset | Status |
|---|---|
| IBM AML HI-Small | **not run** — file absent |
| IBM AML HI-Medium | **not run** — file absent |
| IBM AML LI-Small | **not run** — file absent |
| IBM AML LI-Medium | **not run** — file absent |
| PaySim | **not run** — file absent |
| Elliptic | **not run** — files absent |

No download was attempted. No result is claimed.

---

## 4. Ablation Status

| Configuration | Status |
|---|---|
| Temporal rules only | Implemented; synthetic benchmark only |
| Isolation Forest only | Implemented; synthetic benchmark only |
| Transformer only | **Not run** — no promoted checkpoint |
| Graph rules only | Implemented; experimental |
| GNN | **Not implemented** |
| Behavioral + temporal ensemble | Implemented; synthetic only |
| Behavioral + graph ensemble | Implemented; synthetic only |
| Full multi-engine | Implemented; synthetic only |
| Full + verification + memory | Implemented; synthetic only |

No ablation result on independent data exists.

---

## 5. Honest Conclusions

1. The pipeline executes end to end and produces traceable evidence.
2. SHAP is genuine and additive on the verified Isolation Forest.
3. The transformer is correctly refused and excluded.
4. Missing layers are reported and redistributed, not counted as zero.
5. The score is a risk index, not a calibrated probability.
6. No independent performance claim is possible without the public datasets.
7. The synthetic benchmark remains circular and is labelled as such.
