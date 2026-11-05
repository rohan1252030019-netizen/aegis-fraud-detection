"""Account-level metrics for imbalanced AML evaluation.

Design rules:

* Higher score always means "more risky".
* Every bootstrap resamples **accounts**, never individual transactions, so
  repeated activity from one account cannot pretend to be extra evidence.
* Prevalence-adjusted precision is computed analytically from the measured
  TPR/FPR. It is an extrapolation, not a re-labelled dataset, and the report
  says so.
* Test labels are never passed to any threshold-selection helper in this
  module. ``select_threshold_for_fpr`` is explicitly documented as a
  validation-window function.
"""
from __future__ import annotations

import math
from typing import Callable, Mapping, Sequence

import numpy as np
from sklearn.metrics import average_precision_score as _sklearn_average_precision
from sklearn.metrics import roc_curve


Number = int | float


def _ordered(y_true: Mapping[str, bool], scores: Mapping[str, Number]):
    """Return deterministic account order, labels and scores."""
    accounts = sorted(y_true)
    labels = np.asarray([1 if y_true[a] else 0 for a in accounts], dtype=int)
    values = np.asarray([float(scores[a]) for a in accounts], dtype=float)
    if not np.all(np.isfinite(values)):
        raise ValueError("scores contain NaN or infinite values")
    return accounts, labels, values


def confusion_counts(y_true: Mapping[str, bool], y_pred: Mapping[str, bool]) -> dict[str, int]:
    """TP/FP/TN/FN for two account-indexed boolean maps."""
    tp = fp = tn = fn = 0
    for account, truth in y_true.items():
        flagged = bool(y_pred.get(account, False))
        if truth and flagged:
            tp += 1
        elif truth and not flagged:
            fn += 1
        elif not truth and flagged:
            fp += 1
        else:
            tn += 1
    return {"TP": tp, "FP": fp, "TN": tn, "FN": fn}


def binary_metrics(y_true: Mapping[str, bool], y_pred: Mapping[str, bool]) -> dict:
    """Thresholded metrics. Missing predictions count as 'not flagged'."""
    counts = confusion_counts(y_true, y_pred)
    tp, fp, tn, fn = counts["TP"], counts["FP"], counts["TN"], counts["FN"]
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    fnr = fn / (tp + fn) if (tp + fn) else 0.0
    accuracy = (tp + tn) / len(y_true) if y_true else 0.0
    return {
        **counts,
        "Precision": round(precision, 6),
        "Recall": round(recall, 6),
        "F1": round(f1, 6),
        "FPR": round(fpr, 6),
        "FNR": round(fnr, 6),
        "Accuracy": round(accuracy, 6),
        "Alerts": tp + fp,
    }


def compute_metrics(
    y_true: Mapping[str, bool],
    y_pred: Mapping[str, bool],
    scores: Mapping[str, Number] | None = None,
) -> dict:
    """Backward-compatible headline metrics used by the B7 report."""
    metrics = binary_metrics(y_true, y_pred)
    pr_auc = None
    if scores is not None and y_true:
        labels = np.asarray([1 if y_true[a] else 0 for a in y_true])
        if 0 < labels.sum() < len(labels):
            ranking = np.asarray([scores[a] for a in y_true], dtype=float)
            pr_auc = float(_sklearn_average_precision(labels, ranking))
    metrics["Precision"] = round(metrics["Precision"], 4)
    metrics["Recall"] = round(metrics["Recall"], 4)
    metrics["F1"] = round(metrics["F1"], 4)
    metrics["PR_AUC"] = None if pr_auc is None else round(pr_auc, 4)
    metrics["FPR"] = round(metrics["FPR"], 4)
    metrics["FNR"] = round(metrics["FNR"], 4)
    metrics["Accuracy"] = round(metrics["Accuracy"], 4)
    return metrics


def average_precision(y_true: Mapping[str, bool], scores: Mapping[str, Number]) -> float | None:
    """Area under the precision-recall curve at the cohort's own prevalence."""
    _, labels, values = _ordered(y_true, scores)
    if labels.sum() == 0 or labels.sum() == len(labels):
        return None
    return float(_sklearn_average_precision(labels, values))


def precision_at_k(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    k: int,
) -> float:
    """Fraction of the top-k ranked accounts that are truly mules."""
    if k <= 0:
        return 0.0
    ranked = sorted(
        y_true, key=lambda account: (-float(scores[account]), str(account))
    )[:k]
    if not ranked:
        return 0.0
    return sum(1 for account in ranked if y_true[account]) / len(ranked)


def recall_at_k(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    k: int,
) -> float:
    """Fraction of all mules captured by the top-k ranked accounts."""
    positives = sum(1 for value in y_true.values() if value)
    if positives == 0 or k <= 0:
        return 0.0
    ranked = sorted(
        y_true, key=lambda account: (-float(scores[account]), str(account))
    )[:k]
    return sum(1 for account in ranked if y_true[account]) / positives


def _ranked_curve(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
) -> tuple[list[str], np.ndarray, np.ndarray, np.ndarray]:
    """Accounts ranked by score, with cumulative TP and precision/recall."""
    accounts = sorted(y_true, key=lambda account: (-float(scores[account]), str(account)))
    labels = np.asarray([1 if y_true[a] else 0 for a in accounts], dtype=int)
    cumulative_tp = np.cumsum(labels)
    positions = np.arange(1, len(accounts) + 1)
    precision = cumulative_tp / positions
    positives = int(labels.sum())
    recall = cumulative_tp / positives if positives else np.zeros_like(positions, dtype=float)
    return accounts, labels, precision, recall


def precision_at_recall(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    target_recall: float,
) -> dict:
    """Precision and alert count when the ranking first reaches ``target_recall``.

    This is a descriptive point on the test PR curve. It is not an operating
    point selected on validation, and the threshold is not applied to serving.
    """
    if not 0.0 < target_recall <= 1.0:
        raise ValueError("target_recall must be in (0, 1]")
    accounts, labels, precision, recall = _ranked_curve(y_true, scores)
    positives = int(labels.sum())
    if positives == 0:
        return {
            "target_recall": target_recall,
            "achieved_recall": None,
            "precision": None,
            "alerts": 0,
            "tp": 0,
            "fp": 0,
            "precision_wilson_95": (None, None),
        }
    hit = np.flatnonzero(recall >= target_recall - 1e-12)
    if hit.size == 0:
        return {
            "target_recall": target_recall,
            "achieved_recall": None,
            "precision": None,
            "alerts": 0,
            "tp": 0,
            "fp": 0,
            "precision_wilson_95": (None, None),
        }
    k = int(hit[0]) + 1
    tp = int(labels[:k].sum())
    fp = k - tp
    low, high = wilson_interval(tp, k)
    return {
        "target_recall": target_recall,
        "achieved_recall": round(float(recall[k - 1]), 6),
        "precision": round(float(precision[k - 1]), 6),
        "alerts": k,
        "tp": tp,
        "fp": fp,
        "precision_wilson_95": (round(low, 6), round(high, 6)),
    }


def recall_at_precision(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    target_precision: float,
) -> dict:
    """Maximum recall among prefixes whose precision is at least the target.

    Descriptive test-set summary; the prefix is chosen on the test ranking and
    is not a validation-selected operating point.
    """
    if not 0.0 < target_precision <= 1.0:
        raise ValueError("target_precision must be in (0, 1]")
    accounts, labels, precision, recall = _ranked_curve(y_true, scores)
    positives = int(labels.sum())
    feasible = np.flatnonzero(precision >= target_precision - 1e-12)
    if positives == 0 or feasible.size == 0:
        return {
            "target_precision": target_precision,
            "achieved_precision": None,
            "recall": None,
            "alerts": 0,
            "tp": 0,
            "fp": 0,
            "recall_wilson_95": (None, None),
        }
    # Highest recall among feasible prefixes; ties resolved by the smaller queue.
    best_recall = float(np.max(recall[feasible]))
    candidates = feasible[np.isclose(recall[feasible], best_recall, atol=1e-12)]
    k = int(candidates[0]) + 1
    tp = int(labels[:k].sum())
    fp = k - tp
    low, high = wilson_interval(tp, positives)
    return {
        "target_precision": target_precision,
        "achieved_precision": round(float(precision[k - 1]), 6),
        "recall": round(best_recall, 6),
        "alerts": k,
        "tp": tp,
        "fp": fp,
        "recall_wilson_95": (round(low, 6), round(high, 6)),
    }


def alert_budget_metrics(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    budget: float,
) -> dict:
    """Metrics when the queue is the top ``budget`` fraction of accounts.

    This is a prevalence-matched budget: at a 5% budget on a 5%-prevalence
    cohort, a random ranker would fill the queue with roughly one mule per
    twenty alerts. Reporting precision without the queue size hides that.
    """
    if not 0.0 < budget <= 1.0:
        raise ValueError("budget must be in (0, 1]")
    accounts, labels, precision, recall = _ranked_curve(y_true, scores)
    n = len(accounts)
    positives = int(labels.sum())
    k = max(1, int(np.ceil(budget * n)))
    tp = int(labels[:k].sum())
    fp = k - tp
    precision_low, precision_high = wilson_interval(tp, k)
    recall_low, recall_high = wilson_interval(tp, positives) if positives else (0.0, 0.0)
    return {
        "budget": budget,
        "alerts": k,
        "tp": tp,
        "fp": fp,
        "precision": round(float(precision[k - 1]), 6),
        "precision_wilson_95": (round(precision_low, 6), round(precision_high, 6)),
        "recall": round(float(recall[k - 1]), 6) if positives else 0.0,
        "recall_wilson_95": (round(recall_low, 6), round(recall_high, 6)),
        "expected_precision_at_matched_prevalence": budget,
    }



def tpr_fpr_at_threshold(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    threshold: float,
) -> tuple[float, float, int]:
    """TPR, FPR and alert count when ``score >= threshold`` is an alert."""
    _, labels, values = _ordered(y_true, scores)
    alerts = values >= threshold
    positives = int(labels.sum())
    negatives = int(len(labels) - positives)
    tp = int(np.sum(alerts & (labels == 1)))
    fp = int(np.sum(alerts & (labels == 0)))
    tpr = tp / positives if positives else 0.0
    fpr = fp / negatives if negatives else 0.0
    return tpr, fpr, int(alerts.sum())


def select_threshold_for_fpr(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    target_fpr: float,
) -> float:
    """Pick the lowest score threshold whose FPR is at or below ``target_fpr``.

    Call this on the **validation window only**. The returned threshold is then
    frozen and applied to the test window once.
    """
    if not 0.0 <= target_fpr <= 1.0:
        raise ValueError("target_fpr must be in [0, 1]")
    _, labels, values = _ordered(y_true, scores)
    positives = int(labels.sum())
    negatives = int(len(labels) - positives)
    if positives == 0 or negatives == 0:
        return float("inf")

    # np.inf is the "never alert" threshold and is always feasible.
    candidates = np.concatenate(([np.inf], np.unique(values)))
    feasible: list[float] = []
    for threshold in np.sort(candidates):
        alerts = values >= threshold
        fp = int(np.sum(alerts & (labels == 0)))
        if (fp / negatives) <= target_fpr + 1e-12:
            feasible.append(float(threshold))
    if not feasible:
        return float("inf")
    # Lowest threshold = highest recall among feasible operating points.
    return min(feasible)


def recall_at_fpr(
    y_val: Mapping[str, bool],
    s_val: Mapping[str, Number],
    y_test: Mapping[str, bool],
    s_test: Mapping[str, Number],
    target_fpr: float,
) -> dict:
    """Select a threshold on validation, then measure it once on test."""
    threshold = select_threshold_for_fpr(y_val, s_val, target_fpr)
    val_tpr, val_fpr, val_alerts = tpr_fpr_at_threshold(y_val, s_val, threshold)
    test_tpr, test_fpr, test_alerts = tpr_fpr_at_threshold(y_test, s_test, threshold)
    return {
        "target_fpr": target_fpr,
        "threshold": None if math.isinf(threshold) else float(threshold),
        "validation_tpr": round(val_tpr, 6),
        "validation_fpr": round(val_fpr, 6),
        "validation_alerts": val_alerts,
        "test_recall": round(test_tpr, 6),
        "test_fpr": round(test_fpr, 6),
        "test_alerts": test_alerts,
        "selected_on": "validation",
    }


def prevalence_adjusted_precision(tpr: float, fpr: float, prevalence: float) -> float | None:
    """PPV implied by a fixed TPR/FPR at a chosen deployment prevalence.

    ``PPV = pi*TPR / (pi*TPR + (1-pi)*FPR)``. Returns ``None`` when the
    operating point produces no alerts at all.
    """
    if not 0.0 <= prevalence <= 1.0:
        raise ValueError("prevalence must be in [0, 1]")
    numerator = prevalence * tpr
    denominator = numerator + (1.0 - prevalence) * fpr
    if denominator <= 0.0:
        return None
    return numerator / denominator


def alert_to_case_ratio(ppv: float | None) -> float | None:
    """Alerts raised per true case (1 / PPV). ``None`` if PPV is zero."""
    if ppv is None or ppv <= 0.0:
        return None
    return 1.0 / ppv


def prevalence_adjusted_average_precision(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    prevalence: float,
) -> float | None:
    """Area under the prevalence-adjusted precision-recall curve.

    The ROC operating points are measured on the supplied accounts. Each
    point's precision is recomputed at ``prevalence``; the area is the
    step-wise average precision over increasing recall. This is an analytic
    re-weighting of the same ranking, not a new sample.
    """
    _, labels, values = _ordered(y_true, scores)
    if labels.sum() == 0 or labels.sum() == len(labels):
        return None
    fpr, tpr, _ = roc_curve(labels, values, drop_intermediate=False)
    with np.errstate(divide="ignore", invalid="ignore"):
        numerator = prevalence * tpr
        denominator = numerator + (1.0 - prevalence) * fpr
        precision = np.where(denominator > 0.0, numerator / denominator, 1.0)
    # roc_curve starts at (0, 0); no recall increment there, so omit index 0.
    return float(np.sum(np.diff(tpr) * precision[1:]))


def wilson_interval(successes: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """95% Wilson score interval for a proportion."""
    if n <= 0:
        return (0.0, 0.0)
    p = successes / n
    denominator = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denominator
    margin = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def _percentile_interval(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return (None, None)
    return (
        round(float(np.percentile(values, 2.5)), 6),
        round(float(np.percentile(values, 97.5)), 6),
    )


def bootstrap_intervals(
    y_true: Mapping[str, bool],
    scores: Mapping[str, Number],
    *,
    preds: Mapping[str, bool] | None = None,
    threshold: float | None = None,
    prevalence: float | None = None,
    prevalences: Sequence[float] | None = None,
    iterations: int = 1000,
    seed: int = 20260101,
) -> dict:
    """Percentile bootstrap CIs over accounts.

    Returns intervals for the metrics that can be computed from the supplied
    inputs. When a threshold and one or more prevalences are given it also
    returns the analytic PPV and alerts-per-case at each prevalence.
    """
    accounts, labels, values = _ordered(y_true, scores)
    n = len(accounts)
    pred_values = (
        np.asarray([1 if preds.get(a, False) else 0 for a in accounts], dtype=int)
        if preds is not None
        else None
    )
    prevalence_list: list[float] = []
    if prevalences is not None:
        prevalence_list.extend(float(p) for p in prevalences)
    elif prevalence is not None:
        prevalence_list.append(float(prevalence))
    rng = np.random.default_rng(seed)
    samples: dict[str, list[float]] = {
        "AP": [],
        "Precision": [],
        "Recall": [],
        "F1": [],
        "FPR": [],
    }
    for pi in prevalence_list:
        samples[f"PPV@{pi}"] = []
        samples[f"AlertsPerCase@{pi}"] = []

    for _ in range(iterations):
        idx = rng.integers(0, n, n)
        yb = labels[idx]
        if yb.sum() == 0 or yb.sum() == len(yb):
            continue
        sb = values[idx]
        samples["AP"].append(float(_sklearn_average_precision(yb, sb)))

        if pred_values is not None:
            pb = pred_values[idx]
            tp = int(np.sum((yb == 1) & (pb == 1)))
            fp = int(np.sum((yb == 0) & (pb == 1)))
            fn = int(np.sum((yb == 1) & (pb == 0)))
            tn = int(np.sum((yb == 0) & (pb == 0)))
            samples["Precision"].append(tp / (tp + fp) if (tp + fp) else 0.0)
            samples["Recall"].append(tp / (tp + fn) if (tp + fn) else 0.0)
            precision = tp / (tp + fp) if (tp + fp) else 0.0
            recall = tp / (tp + fn) if (tp + fn) else 0.0
            samples["F1"].append(
                2 * precision * recall / (precision + recall)
                if (precision + recall)
                else 0.0
            )
            samples["FPR"].append(fp / (fp + tn) if (fp + tn) else 0.0)

        if prevalence_list:
            if pred_values is not None:
                pb = pred_values[idx]
                positives = int(yb.sum())
                negatives = int(len(yb) - positives)
                tp = int(np.sum((yb == 1) & (pb == 1)))
                fp = int(np.sum((yb == 0) & (pb == 1)))
            elif threshold is not None:
                alerts = sb >= threshold
                positives = int(yb.sum())
                negatives = int(len(yb) - positives)
                tp = int(np.sum(alerts & (yb == 1)))
                fp = int(np.sum(alerts & (yb == 0)))
            else:
                tp = fp = positives = negatives = 0
            if positives and negatives:
                tpr = tp / positives
                fpr = fp / negatives
                for pi in prevalence_list:
                    ppv = prevalence_adjusted_precision(tpr, fpr, pi)
                    if ppv is not None:
                        samples[f"PPV@{pi}"].append(ppv)
                        samples[f"AlertsPerCase@{pi}"].append(1.0 / ppv if ppv > 0 else 0.0)

    out: dict[str, tuple[float | None, float | None]] = {}
    for metric, values_list in samples.items():
        if values_list:
            out[metric] = _percentile_interval(values_list)
    return out


def paired_bootstrap_difference(
    y_true: Mapping[str, bool],
    scores_a: Mapping[str, Number],
    scores_b: Mapping[str, Number],
    *,
    metric: str = "AP",
    threshold: float | None = None,
    threshold_a: float | None = None,
    threshold_b: float | None = None,
    iterations: int = 2000,
    seed: int = 20260101,
) -> dict:
    """Paired bootstrap for ``A - B`` on the same resampled accounts.

    ``metric`` is ``"AP"`` or ``"recall"``. For ``"recall"`` either a common
    ``threshold`` or method-specific ``threshold_a``/``threshold_b`` must be
    supplied. Method-specific thresholds are the normal case when each method's
    operating point was selected separately on validation.
    """
    accounts, labels, values_a = _ordered(y_true, scores_a)
    _, _, values_b = _ordered(y_true, scores_b)
    n = len(accounts)

    def _metric(yb: np.ndarray, sa: np.ndarray, sb: np.ndarray, which: str) -> float | None:
        if yb.sum() == 0 or yb.sum() == len(yb):
            return None
        if which == "AP":
            return float(_sklearn_average_precision(yb, sa) - _sklearn_average_precision(yb, sb))
        if which == "recall":
            ta_threshold = threshold if threshold_a is None else threshold_a
            tb_threshold = threshold if threshold_b is None else threshold_b
            if ta_threshold is None or tb_threshold is None:
                raise ValueError("threshold or threshold_a/threshold_b is required for recall")
            ta = int(np.sum((sa >= ta_threshold) & (yb == 1)))
            tb = int(np.sum((sb >= tb_threshold) & (yb == 1)))
            positives = int(yb.sum())
            return (ta - tb) / positives if positives else None
        raise ValueError(f"unknown metric: {which}")

    observed = _metric(labels, values_a, values_b, metric)
    rng = np.random.default_rng(seed)
    differences: list[float] = []
    for _ in range(iterations):
        idx = rng.integers(0, n, n)
        value = _metric(labels[idx], values_a[idx], values_b[idx], metric)
        if value is not None:
            differences.append(value)

    if not differences or observed is None:
        return {
            "metric": metric,
            "observed_difference": None,
            "ci": (None, None),
            "p_value": None,
            "iterations": iterations,
            "seed": seed,
        }

    diffs = np.asarray(differences)
    p_value = 2.0 * min(float(np.mean(diffs <= 0.0)), float(np.mean(diffs >= 0.0)))
    p_value = min(1.0, p_value)
    return {
        "metric": metric,
        "observed_difference": round(float(observed), 6),
        "ci": _percentile_interval(differences),
        "p_value": round(p_value, 6),
        "iterations": iterations,
        "seed": seed,
        "a_better_fraction": round(float(np.mean(diffs > 0.0)), 6),
    }


def paired_recall_difference(
    y_true: Mapping[str, bool],
    pred_a: Mapping[str, bool],
    pred_b: Mapping[str, bool],
    *,
    iterations: int = 2000,
    seed: int = 20260101,
) -> dict:
    """Paired bootstrap for the recall difference between two frozen decisions.

    This resamples the decisions that were actually reported, so it answers
    "given these two alert queues, is A's coverage different from B's?" without
    re-applying a threshold that may not match the queue after ties.
    """
    accounts = sorted(y_true)
    labels = np.asarray([1 if y_true[a] else 0 for a in accounts], dtype=int)
    pa = np.asarray([1 if pred_a.get(a, False) else 0 for a in accounts], dtype=int)
    pb = np.asarray([1 if pred_b.get(a, False) else 0 for a in accounts], dtype=int)

    def _diff(idx: np.ndarray) -> float | None:
        yb = labels[idx]
        positives = int(yb.sum())
        if positives == 0:
            return None
        ta = int(np.sum((pa[idx] == 1) & (yb == 1)))
        tb = int(np.sum((pb[idx] == 1) & (yb == 1)))
        return (ta - tb) / positives

    observed = _diff(np.arange(len(accounts)))
    rng = np.random.default_rng(seed)
    differences: list[float] = []
    for _ in range(iterations):
        value = _diff(rng.integers(0, len(accounts), len(accounts)))
        if value is not None:
            differences.append(value)
    if observed is None or not differences:
        return {
            "metric": "recall",
            "observed_difference": None,
            "ci": (None, None),
            "p_value": None,
            "iterations": iterations,
            "seed": seed,
        }
    diffs = np.asarray(differences)
    p_value = 2.0 * min(float(np.mean(diffs <= 0.0)), float(np.mean(diffs >= 0.0)))
    return {
        "metric": "recall",
        "observed_difference": round(float(observed), 6),
        "ci": _percentile_interval(differences),
        "p_value": round(min(1.0, p_value), 6),
        "iterations": iterations,
        "seed": seed,
        "a_better_fraction": round(float(np.mean(diffs > 0.0)), 6),
    }


def mcnemar_test(
    y_true: Mapping[str, bool],
    pred_a: Mapping[str, bool],
    pred_b: Mapping[str, bool],
) -> dict:
    """Exact two-sided McNemar test on paired account-level decisions."""
    b = c = 0  # b: A correct/B wrong; c: A wrong/B correct
    for account, truth in y_true.items():
        a = bool(pred_a.get(account, False))
        bb = bool(pred_b.get(account, False))
        if a == truth and bb != truth:
            b += 1
        elif a != truth and bb == truth:
            c += 1
    n = b + c
    if n == 0:
        return {
            "b": b,
            "c": c,
            "statistic": 0.0,
            "p_value": 1.0,
            "method": "exact_binomial",
        }
    # Exact two-sided binomial test against p=0.5.
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / (2.0**n)
    p_value = min(1.0, 2.0 * tail)
    return {
        "b": b,
        "c": c,
        "statistic": float(abs(b - c)),
        "p_value": round(p_value, 6),
        "method": "exact_binomial",
    }
