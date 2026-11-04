"""
AEGIS - Quantitative Evaluation Suite (SYNTHETIC, DETECTOR-ALIGNED COHORT)

Protocol (B7):
- Time-based split: a train window and a later, disjoint test window with
  non-overlapping accounts.
- The two comparison baselines are fitted on the training window only.
- The deployed AEGIS artifacts are frozen (B4) and are never fitted on the
  evaluation cohort.
- Reports precision, recall, F1, PR-AUC, FPR, FNR, precision@k and bootstrap
  confidence intervals.
- Reports mean, p50, p95 and p99 per-account and per-stage latency, with stage
  keys derived from config/pipeline_stages.json.
- Writes the generated report to docs/EVALUATION.md.

Every number below comes from generated data. This is not independent
validation and must not be presented as production performance.
"""
import os
import sys
import time
from datetime import datetime, timezone, timedelta
import random

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score

# Add paths
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../apps/api")))

from app.services.pipeline_orchestrator import pipeline_orchestrator
from ml.behavioral.detector import BEHAVIORAL_FEATURES
from ml.pipeline_stages import ORCHESTRATOR_STAGES, STAGE_BY_NAME

DATASET_LABEL = "SYNTHETIC_DETECTOR_ALIGNED"
BOOTSTRAP_ITERATIONS = 1000
BOOTSTRAP_SEED = 20260101


# ---------------------------------------------------------------------------
# Data generation
# ---------------------------------------------------------------------------
def generate_benchmark_dataset(
    num_legit=80,
    num_mule=25,
    seed=42,
    end_time=None,
    namespace="BASE",
    lookback_days=7.0,
):
    """Generate one cohort whose transactions all fall before ``end_time``.

    ``namespace`` keeps account and transaction identifiers disjoint across the
    train and test windows so no account can appear on both sides of the split.
    """
    random.seed(seed)
    np.random.seed(seed)
    now = end_time or datetime.now(timezone.utc)

    transactions = []
    ground_truth = {}  # account_id -> is_mule (bool)
    tag = namespace.upper()

    merchants = [f"MERCHANT_{tag}_{m:02d}" for m in range(15)]
    employers = [f"EMPLOYER_{tag}_{e:02d}" for e in range(5)]

    # 1. Legitimate accounts: salary plus routine retail spend, no cycles.
    for i in range(num_legit):
        acc = f"ACC_{tag}_LEGIT_{i:03d}"
        ground_truth[acc] = False
        device = f"DEV_{tag}_LEGIT_{i:03d}"

        salary_ts = now - timedelta(days=random.uniform(1.0, lookback_days * 0.9))
        transactions.append({
            "transaction_id": f"TX_{tag}_SAL_{i}",
            "sender_account_id": random.choice(employers),
            "receiver_account_id": acc,
            "amount": round(float(random.uniform(3200, 5500)), 2),
            "timestamp": salary_ts.isoformat(),
            "device_id": device,
        })

        num_expenses = random.randint(4, 9)
        for t in range(num_expenses):
            ts = now - timedelta(
                days=random.uniform(0.0, lookback_days * 0.8),
                hours=random.randint(0, 12),
            )
            amt = round(float(np.random.exponential(scale=65.0) + 8.0), 2)
            transactions.append({
                "transaction_id": f"TX_{tag}_EXP_{i}_{t}",
                "sender_account_id": acc,
                "receiver_account_id": random.choice(merchants),
                "amount": amt,
                "timestamp": ts.isoformat(),
                "device_id": device,
            })

    # 2. Mule accounts: fan-in, passthrough, cycle and burst patterns.
    for m in range(num_mule):
        acc = f"ACC_{tag}_MULE_{m:03d}"
        ground_truth[acc] = True
        syndicate_device = f"DEV_{tag}_SYNDICATE_{m % 4}"
        pattern_type = m % 4

        if pattern_type == 0:
            in_total = 0.0
            for f in range(5):
                amt = round(float(random.uniform(1800, 2400)), 2)
                in_total += amt
                t_in = now - timedelta(hours=3, minutes=f * 10)
                transactions.append({
                    "transaction_id": f"TX_{tag}_M_FAN_{m}_{f}",
                    "sender_account_id": f"ACC_{tag}_SMURF_{m}_{f}",
                    "receiver_account_id": acc,
                    "amount": amt,
                    "timestamp": t_in.isoformat(),
                    "device_id": syndicate_device,
                })
            transactions.append({
                "transaction_id": f"TX_{tag}_M_EXIT_{m}",
                "sender_account_id": acc,
                "receiver_account_id": f"ACC_{tag}_CASHOUT_{m}",
                "amount": round(in_total * 0.98, 2),
                "timestamp": (now - timedelta(hours=1, minutes=10)).isoformat(),
                "device_id": syndicate_device,
            })

        elif pattern_type == 1:
            in_amt = round(float(random.uniform(8000, 16000)), 2)
            t_in = now - timedelta(hours=4, minutes=20)
            transactions.append({
                "transaction_id": f"TX_{tag}_M_IN_{m}",
                "sender_account_id": f"ACC_{tag}_VICTIM_{m}",
                "receiver_account_id": acc,
                "amount": in_amt,
                "timestamp": t_in.isoformat(),
                "device_id": syndicate_device,
            })
            transactions.append({
                "transaction_id": f"TX_{tag}_M_OUT_{m}",
                "sender_account_id": acc,
                "receiver_account_id": f"ACC_{tag}_DESTINATION_{m}",
                "amount": round(in_amt * 0.975, 2),
                "timestamp": (t_in + timedelta(minutes=4)).isoformat(),
                "device_id": syndicate_device,
            })

        elif pattern_type == 2:
            acc_b = f"ACC_{tag}_MULE_RING_B_{m}"
            acc_c = f"ACC_{tag}_MULE_RING_C_{m}"
            t_base = now - timedelta(hours=5)
            chain = [
                (acc, acc_b, 7500.0, 0),
                (acc_b, acc_c, 7400.0, 15),
                (acc_c, acc, 7300.0, 30),
            ]
            for idx, (src, dst, amt, minutes) in enumerate(chain, start=1):
                transactions.append({
                    "transaction_id": f"TX_{tag}_CYC_{idx}_{m}",
                    "sender_account_id": src,
                    "receiver_account_id": dst,
                    "amount": amt,
                    "timestamp": (t_base + timedelta(minutes=minutes)).isoformat(),
                    "device_id": syndicate_device,
                })

        else:
            t_burst_start = now - timedelta(hours=2)
            for v in range(12):
                transactions.append({
                    "transaction_id": f"TX_{tag}_M_BURST_{m}_{v}",
                    "sender_account_id": acc,
                    "receiver_account_id": f"ACC_{tag}_MULE_PEER_{m}_{v % 3}",
                    "amount": round(float(random.uniform(700, 1500)), 2),
                    "timestamp": (t_burst_start + timedelta(minutes=v * 2)).isoformat(),
                    "device_id": syndicate_device,
                })

    df = pd.DataFrame(transactions)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df, ground_truth


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def stage_latency_buckets():
    """Latency buckets keyed by the canonical orchestrator stages."""
    return {name: [] for name in ORCHESTRATOR_STAGES}


def summary_stats(values):
    """Return count, mean and percentiles; None when a stage produced no samples."""
    if not values:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "p99": None}
    arr = np.asarray(values, dtype=float)
    return {
        "n": int(arr.size),
        "mean": float(np.mean(arr)),
        "p50": float(np.percentile(arr, 50)),
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
    }


def fmt_ms(value):
    return "n/a" if value is None else f"{value:.2f}"


def compute_metrics(y_true, y_pred, scores=None):
    tp = sum(1 for acc, true in y_true.items() if true and y_pred[acc])
    fp = sum(1 for acc, true in y_true.items() if not true and y_pred[acc])
    tn = sum(1 for acc, true in y_true.items() if not true and not y_pred[acc])
    fn = sum(1 for acc, true in y_true.items() if true and not y_pred[acc])

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * (precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    fnr = fn / (tp + fn) if (tp + fn) > 0 else 0.0
    accuracy = (tp + tn) / len(y_true) if len(y_true) > 0 else 0.0

    pr_auc = None
    if scores is not None and len(y_true) > 0:
        labels = np.array([1 if y_true[acc] else 0 for acc in y_true])
        if labels.sum() > 0 and labels.sum() < len(labels):
            ranking = np.array([scores[acc] for acc in y_true], dtype=float)
            pr_auc = float(average_precision_score(labels, ranking))

    return {
        "TP": tp,
        "FP": fp,
        "TN": tn,
        "FN": fn,
        "Precision": round(precision, 4),
        "Recall": round(recall, 4),
        "F1": round(f1, 4),
        "PR_AUC": None if pr_auc is None else round(pr_auc, 4),
        "FPR": round(fpr, 4),
        "FNR": round(fnr, 4),
        "Accuracy": round(accuracy, 4),
    }


def precision_at_k(y_true, scores, k):
    """Fraction of the top-k ranked accounts that are truly mules."""
    if k <= 0:
        return 0.0
    ranked = sorted(y_true.keys(), key=lambda acc: scores[acc], reverse=True)[:k]
    if not ranked:
        return 0.0
    return sum(1 for acc in ranked if y_true[acc]) / len(ranked)


def bootstrap_ci(y_true, y_pred, scores, iterations=BOOTSTRAP_ITERATIONS, seed=BOOTSTRAP_SEED):
    """95% percentile bootstrap intervals for the headline metrics."""
    accounts = list(y_true.keys())
    n = len(accounts)
    labels = np.array([1 if y_true[acc] else 0 for acc in accounts])
    preds = np.array([1 if y_pred[acc] else 0 for acc in accounts])
    ranking = np.array([scores[acc] for acc in accounts], dtype=float)
    rng = np.random.default_rng(seed)

    samples = {"Precision": [], "Recall": [], "F1": [], "PR_AUC": []}
    for _ in range(iterations):
        idx = rng.integers(0, n, n)
        yt = labels[idx]
        yp = preds[idx]
        ys = ranking[idx]
        if yt.sum() == 0:
            continue

        tp = int(np.sum((yt == 1) & (yp == 1)))
        fp = int(np.sum((yt == 0) & (yp == 1)))
        fn = int(np.sum((yt == 1) & (yp == 0)))
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        samples["Precision"].append(precision)
        samples["Recall"].append(recall)
        samples["F1"].append(f1)

        if 0 < yt.sum() < len(yt):
            samples["PR_AUC"].append(float(average_precision_score(yt, ys)))

    out = {}
    for metric, values in samples.items():
        if not values:
            out[metric] = (None, None)
        else:
            out[metric] = (
                round(float(np.percentile(values, 2.5)), 4),
                round(float(np.percentile(values, 97.5)), 4),
            )
    return out


# ---------------------------------------------------------------------------
# Evaluators
# ---------------------------------------------------------------------------
def evaluate_silo_baseline(df, ground_truth):
    """Legacy single-dimension AML rule: large ticket OR high daily volume."""
    predictions = {}
    scores = {}
    start_time = time.monotonic()

    for acc in ground_truth:
        acc_txs = df[(df["sender_account_id"] == acc) | (df["receiver_account_id"] == acc)]
        if acc_txs.empty:
            predictions[acc] = False
            scores[acc] = 0.0
            continue

        max_amount = float(acc_txs["amount"].max())
        total_volume = float(acc_txs["amount"].sum())
        has_large_tx = max_amount >= 9500.0
        high_vol = total_volume >= 18000.0
        predictions[acc] = has_large_tx or high_vol
        # Normalised rule strength; 1.0 is exactly the decision boundary.
        scores[acc] = max(max_amount / 9500.0, total_volume / 18000.0)

    duration_ms = (time.monotonic() - start_time) * 1000
    return predictions, scores, duration_ms / max(1, len(ground_truth))


def _feature_matrix(df, accounts):
    matrix = []
    for acc in accounts:
        features = pipeline_orchestrator.behavioral_detector.extract_features(acc, df)
        matrix.append([float(features.get(name, 0.0)) for name in BEHAVIORAL_FEATURES])
    return np.asarray(matrix, dtype=float)


def evaluate_isolation_forest_baseline(train_df, train_truth, test_df, test_truth):
    """Plain unsupervised Isolation Forest fitted only on the training window."""
    train_accounts = list(train_truth.keys())
    test_accounts = list(test_truth.keys())
    x_train = _feature_matrix(train_df, train_accounts)
    x_test = _feature_matrix(test_df, test_accounts)

    model = IsolationForest(
        n_estimators=100,
        contamination=0.15,
        random_state=42,
        n_jobs=-1,
    )
    start = time.monotonic()
    model.fit(x_train)
    fit_ms = (time.monotonic() - start) * 1000

    start = time.monotonic()
    raw = -model.decision_function(x_test)  # higher = more anomalous
    hard = model.predict(x_test) == -1
    score_ms = (time.monotonic() - start) * 1000

    predictions = {acc: bool(hard[i]) for i, acc in enumerate(test_accounts)}
    scores = {acc: float(raw[i]) for i, acc in enumerate(test_accounts)}
    return predictions, scores, fit_ms, score_ms / max(1, len(test_accounts))


def evaluate_xgboost_baseline(train_df, train_truth, test_df, test_truth):
    """Supervised XGBoost baseline trained on the earlier labelled cohort."""
    try:
        from xgboost import XGBClassifier
    except ImportError:
        return None

    train_accounts = list(train_truth.keys())
    test_accounts = list(test_truth.keys())
    x_train = _feature_matrix(train_df, train_accounts)
    y_train = np.array([1 if train_truth[a] else 0 for a in train_accounts])
    x_test = _feature_matrix(test_df, test_accounts)

    positives = int(y_train.sum())
    negatives = int(len(y_train) - positives)
    model = XGBClassifier(
        n_estimators=200,
        max_depth=3,
        learning_rate=0.05,
        subsample=0.9,
        colsample_bytree=0.9,
        scale_pos_weight=(negatives / positives) if positives else 1.0,
        eval_metric="logloss",
        random_state=42,
        n_jobs=2,
    )
    start = time.monotonic()
    model.fit(x_train, y_train)
    fit_ms = (time.monotonic() - start) * 1000

    start = time.monotonic()
    probabilities = model.predict_proba(x_test)[:, 1]
    score_ms = (time.monotonic() - start) * 1000

    predictions = {acc: bool(probabilities[i] >= 0.5) for i, acc in enumerate(test_accounts)}
    scores = {acc: float(probabilities[i]) for i, acc in enumerate(test_accounts)}
    return predictions, scores, fit_ms, score_ms / max(1, len(test_accounts))


def evaluate_aegis_pipeline(df, ground_truth, orchestrator=None):
    orchestrator = orchestrator or pipeline_orchestrator
    predictions = {}
    scores = {}
    latencies = []
    stage_latencies = stage_latency_buckets()
    unknown_stages = set()

    accounts = list(ground_truth.keys())
    for idx, acc in enumerate(accounts):
        res = orchestrator.run_account_investigation(acc, df)
        risk = res["risk_profile"]

        predictions[acc] = (
            risk["composite_score"] >= 40.0
            or risk["risk_level"] in ["CRITICAL", "HIGH"]
        )
        scores[acc] = float(risk["composite_score"])
        latencies.append(res["total_execution_ms"])

        for trace_item in res["pipeline_trace"]:
            stage = trace_item["stage"]
            if stage not in stage_latencies:
                unknown_stages.add(stage)
                continue
            stage_latencies[stage].append(trace_item["duration_ms"])

        if (idx + 1) % 20 == 0 or idx == len(accounts) - 1:
            print(
                f"  Processed {idx + 1}/{len(accounts)} accounts "
                f"({res['total_execution_ms']:.1f} ms per account)",
                flush=True,
            )

    if unknown_stages:
        raise RuntimeError(
            "Pipeline trace contains stages that are not in config/pipeline_stages.json: "
            + ", ".join(sorted(unknown_stages))
        )

    return predictions, scores, latencies, stage_latencies


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def _metric_cell(value, digits=4, percent=False):
    if value is None:
        return "n/a"
    return f"{value:.2%}" if percent else f"{value:.{digits}f}"


def _ci_cell(interval):
    low, high = interval
    if low is None or high is None:
        return "n/a"
    return f"[{low:.4f}, {high:.4f}]"


def render_markdown(results):
    """Render docs/EVALUATION.md from evaluated results. No hand-written numbers."""
    dataset = results["dataset"]
    methods = results["methods"]
    latency = results["latency"]
    stage_stats = results["stage_stats"]
    k_value = results["k_value"]
    generated_at = results["generated_at"]

    header_rows = "\n".join(
        f"| **{name}** | `{_metric_cell(m['Precision'], percent=True)}` | "
        f"`{_metric_cell(m['Recall'], percent=True)}` | `{_metric_cell(m['F1'])}` | "
        f"`{_metric_cell(m['PR_AUC'])}` | `{_metric_cell(m['FPR'], percent=True)}` | "
        f"`{_metric_cell(m['FNR'], percent=True)}` | `{m['precision_at_k']:.4f}` | "
        f"`{m['precision_at_10']:.4f}` |"
        for name, m in methods.items()
    )

    ci_rows = "\n".join(
        f"| **{name}** | {_ci_cell(m['ci']['Precision'])} | {_ci_cell(m['ci']['Recall'])} | "
        f"{_ci_cell(m['ci']['F1'])} | {_ci_cell(m['ci']['PR_AUC'])} |"
        for name, m in methods.items()
    )

    confusion_sections = "\n\n".join(
        f"#### {name}\n"
        f"- **True Positives (TP)**: {m['TP']} / {m['TP'] + m['FN']}\n"
        f"- **False Positives (FP)**: {m['FP']} / {m['FP'] + m['TN']}\n"
        f"- **True Negatives (TN)**: {m['TN']} / {m['FP'] + m['TN']}\n"
        f"- **False Negatives (FN)**: {m['FN']} / {m['TP'] + m['FN']}"
        for name, m in methods.items()
    )

    latency_rows = "\n".join(
        "| **{idx}. {label}** (`{key}`) | `{mean}` | `{p50}` | `{p95}` | `{p99}` | {n} |".format(
            idx=index + 1,
            label=STAGE_BY_NAME[name]["label"],
            key=name,
            mean=fmt_ms(stage_stats[name]["mean"]),
            p50=fmt_ms(stage_stats[name]["p50"]),
            p95=fmt_ms(stage_stats[name]["p95"]),
            p99=fmt_ms(stage_stats[name]["p99"]),
            n=stage_stats[name]["n"],
        )
        for index, name in enumerate(ORCHESTRATOR_STAGES)
    )

    method_list = "\n".join(
        f"{idx}. **{name}** — {description}"
        for idx, (name, description) in enumerate(results["method_descriptions"].items(), start=1)
    )

    return f"""# AEGIS Synthetic Evaluation & Benchmark Report

**Dataset label**: `{DATASET_LABEL}` — generated data only, not customer data  
**Evaluation date**: {generated_at}  
**Generator**: `scripts/evaluate_pipeline.py`  
**Specification reference**: VIT FF No. 180 (Section 3 Performance Metrics) and Patent Claims 1-8

> **Status: synthetic benchmark, not independent validation.** Mule patterns are generated to match detector heuristics, so the comparison is circular. These numbers describe pipeline behaviour on generated data, not real-world fraud-detection performance. No production, regulatory or sub-100 ms claim is made.

---

## 1. Evaluation Protocol

| Property | Value |
| :--- | :--- |
| Dataset label | `{DATASET_LABEL}` |
| Split type | Time-based, disjoint account namespaces |
| Train window | {dataset['train_start']} to {dataset['train_end']} |
| Test window | {dataset['test_start']} to {dataset['test_end']} |
| Train accounts | {dataset['train_accounts']} ({dataset['train_mules']} generated mules) |
| Test accounts | {dataset['test_accounts']} ({dataset['test_mules']} generated mules) |
| Train transactions | {dataset['train_transactions']} |
| Test transactions | {dataset['test_transactions']} |
| Positive-class base rate (test) | {dataset['base_rate']:.2%} |
| Bootstrap iterations | {BOOTSTRAP_ITERATIONS} |
| precision@k | k = {k_value} (number of generated mules in the test window) |

The earlier window is used only to fit the two comparison baselines. The
deployed AEGIS artifacts are frozen from the B4 provenance run and are never
fitted on either window. No account appears in both windows.

## 2. Methods Compared

{method_list}

## 3. Comparative Results

Point estimates on the time-later test window:

| Method | Precision | Recall | F1 | PR-AUC | FPR | FNR | precision@{k_value} | precision@10 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{header_rows}

### 95% Bootstrap Confidence Intervals

Percentile bootstrap over test accounts ({BOOTSTRAP_ITERATIONS} resamples, seed {BOOTSTRAP_SEED}):

| Method | Precision 95% CI | Recall 95% CI | F1 95% CI | PR-AUC 95% CI |
| :--- | ---: | ---: | ---: | ---: |
{ci_rows}

PR-AUC is the area under the precision-recall curve and is the primary ranking
metric for this imbalanced cohort. F1 is computed at each method's stated
operating threshold.

### Confusion Matrices

{confusion_sections}

## 4. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator.
Stage keys come from `config/pipeline_stages.json`; an unknown stage aborts the
run. "Mean per-account latency" is the arithmetic mean, not a median.

| Pipeline Stage | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
{latency_rows}
| **Total full pipeline (mean per account)** | **`{fmt_ms(latency['mean'])}`** | **`{fmt_ms(latency['p50'])}`** | **`{fmt_ms(latency['p95'])}`** | **`{fmt_ms(latency['p99'])}`** | **{latency['n']}** |

`n/a` means the stage produced no samples in this run.

## 5. What This Run Shows

1. **Ranking quality is reported honestly.** PR-AUC and precision@k are shown next to thresholded F1 so a high-recall/low-precision operating point cannot be hidden by a single aggregate.
2. **The supervised baseline is expected to be strong.** XGBoost sees the same generated ground-truth labels used to build the cohort, so it is an upper-bound reference, not a deployable comparison on unlabelled bank data.
3. **The cohort is circular.** Mule patterns are constructed to match the detector's rules. An independent labelled dataset has not been used, so no external validity is claimed.
4. **The transformer is experimental.** Its checkpoint remains unverified and its output is not used in the fused score.
5. **Verification is wired.** Dossier narratives now pass through the rule-based evidence verifier; ungrounded narratives are withheld and confidence is capped (B1).

## 6. Reproduction

```bash
python scripts/evaluate_pipeline.py
```

The command regenerates this file. Every table above is produced from the run;
no metric is handwritten.
"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print("=" * 64)
    print("AEGIS SYNTHETIC EVALUATION (NOT INDEPENDENT VALIDATION)")
    print("=" * 64)

    now = datetime.now(timezone.utc)
    split_at = now - timedelta(days=14)
    train_end = split_at
    test_end = now
    lookback_days = 7.0

    print("Generating time-split synthetic cohorts...")
    train_df, train_truth = generate_benchmark_dataset(
        num_legit=80,
        num_mule=25,
        seed=42,
        end_time=train_end,
        namespace="TR",
        lookback_days=lookback_days,
    )
    test_df, test_truth = generate_benchmark_dataset(
        num_legit=80,
        num_mule=25,
        seed=1042,
        end_time=test_end,
        namespace="TE",
        lookback_days=lookback_days,
    )

    train_start = train_df["timestamp"].min().isoformat()
    test_start = test_df["timestamp"].min().isoformat()
    assert train_df["timestamp"].max() < test_df["timestamp"].min(), "time split overlaps"

    k_value = int(sum(1 for value in test_truth.values() if value))
    dataset = {
        "train_start": train_start,
        "train_end": train_end.isoformat(),
        "test_start": test_start,
        "test_end": test_end.isoformat(),
        "train_accounts": len(train_truth),
        "train_mules": int(sum(train_truth.values())),
        "test_accounts": len(test_truth),
        "test_mules": k_value,
        "train_transactions": len(train_df),
        "test_transactions": len(test_df),
        "base_rate": k_value / max(1, len(test_truth)),
    }

    print(
        f"Train: {len(train_truth)} accounts / {len(train_df)} tx (before {train_end.date()})"
    )
    print(
        f"Test:  {len(test_truth)} accounts / {len(test_df)} tx (before {test_end.date()})"
    )

    scores_by_method = {}
    preds_by_method = {}
    method_latency = {}
    method_descriptions = {}

    # 1. Siloed threshold baseline
    print("\n[1/4] Siloed threshold baseline...")
    preds, scores, per_account_ms = evaluate_silo_baseline(test_df, test_truth)
    preds_by_method["Siloed Threshold"] = preds
    scores_by_method["Siloed Threshold"] = scores
    method_latency["Siloed Threshold"] = per_account_ms
    method_descriptions["Siloed Threshold"] = (
        "Single-dimension AML rule: transaction above 9,500 or total volume above 18,000."
    )

    # 2. Plain Isolation Forest fitted on the earlier window
    print("[2/4] Plain Isolation Forest baseline (trained on train window)...")
    preds, scores, fit_ms, per_account_ms = evaluate_isolation_forest_baseline(
        train_df, train_truth, test_df, test_truth
    )
    preds_by_method["Plain Isolation Forest"] = preds
    scores_by_method["Plain Isolation Forest"] = scores
    method_latency["Plain Isolation Forest"] = per_account_ms
    method_descriptions["Plain Isolation Forest"] = (
        "Unsupervised behavioural Isolation Forest (contamination 0.15), fitted only "
        f"on the training window ({fit_ms:.1f} ms fit)."
    )

    # 3. Supervised XGBoost fitted on the earlier window
    print("[3/4] XGBoost baseline (trained on train window labels)...")
    xgb = evaluate_xgboost_baseline(train_df, train_truth, test_df, test_truth)
    if xgb is None:
        method_descriptions["XGBoost"] = (
            "Not run: the optional `xgboost` package is not installed in this environment."
        )
    else:
        preds, scores, fit_ms, per_account_ms = xgb
        preds_by_method["XGBoost"] = preds
        scores_by_method["XGBoost"] = scores
        method_latency["XGBoost"] = per_account_ms
        method_descriptions["XGBoost"] = (
            "Supervised gradient-boosted trees on behavioural features, fitted only on "
            f"training-window labels ({fit_ms:.1f} ms fit). Reference upper bound, not "
            "deployable on unlabelled bank data."
        )

    # 4. AEGIS multi-layer pipeline (frozen artifacts)
    print("[4/4] AEGIS multi-layer pipeline (frozen artifacts, not fitted on this cohort)...")
    preds, scores, latencies, stage_latencies = evaluate_aegis_pipeline(test_df, test_truth)
    preds_by_method["AEGIS Multi-Layer"] = preds
    scores_by_method["AEGIS Multi-Layer"] = scores
    method_latency["AEGIS Multi-Layer"] = summary_stats(latencies)["mean"]
    method_descriptions["AEGIS Multi-Layer"] = (
        "Temporal rules, verified behavioural Isolation Forest, graph topology, threat "
        "memory, SHAP attribution and weighted evidence fusion, plus the rule-based "
        "evidence verifier."
    )

    methods = {}
    for name, preds in preds_by_method.items():
        metrics = compute_metrics(test_truth, preds, scores_by_method[name])
        metrics["precision_at_k"] = precision_at_k(test_truth, scores_by_method[name], k_value)
        metrics["precision_at_10"] = precision_at_k(test_truth, scores_by_method[name], 10)
        metrics["ci"] = bootstrap_ci(test_truth, preds, scores_by_method[name])
        metrics["mean_latency_ms"] = method_latency[name]
        methods[name] = metrics

    total_latency = summary_stats(latencies)
    stage_stats = {name: summary_stats(stage_latencies[name]) for name in ORCHESTRATOR_STAGES}

    results = {
        "dataset": dataset,
        "methods": methods,
        "latency": total_latency,
        "stage_stats": stage_stats,
        "k_value": k_value,
        "method_descriptions": method_descriptions,
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
    }

    # Console summary
    print("\n" + "=" * 64)
    print("COMPARATIVE RESULTS (time-later test window)")
    print("=" * 64)
    print(f"{'Metric':<14} | " + " | ".join(f"{name:<24}" for name in methods))
    print("-" * 64)
    for metric in ["Precision", "Recall", "F1", "PR_AUC", "FPR", "FNR"]:
        row = " | ".join(
            f"{_metric_cell(methods[name][metric]):<24}" for name in methods
        )
        print(f"{metric:<14} | {row}")
    print(f"{'precision@k':<14} | " + " | ".join(
        f"{methods[name]['precision_at_k']:<24.4f}" for name in methods
    ))
    print("\n95% bootstrap CI (AEGIS):", methods["AEGIS Multi-Layer"]["ci"])

    print("\nPER-STAGE LATENCY (ms)")
    print(f"{'Stage':<34} | {'n':>4} | {'mean':>8} | {'p50':>8} | {'p95':>8} | {'p99':>8}")
    print("-" * 88)
    for name in ORCHESTRATOR_STAGES:
        s = stage_stats[name]
        print(
            f"{name:<34} | {s['n']:>4} | {fmt_ms(s['mean']):>8} | {fmt_ms(s['p50']):>8} | "
            f"{fmt_ms(s['p95']):>8} | {fmt_ms(s['p99']):>8}"
        )
    print("=" * 64)

    markdown_content = render_markdown(results)
    report_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../docs/EVALUATION.md")
    )
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write(markdown_content)
    print(f"\nEvaluation written to: {report_path}")


if __name__ == "__main__":
    main()
