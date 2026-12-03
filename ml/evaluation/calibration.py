"""Validation-window calibration and operating-point selection.

The test window is never an input to any function in this module. A calibrator
is fitted on validation scores, a threshold is selected on validation scores,
and only then is the frozen operating point applied to test.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import KFold

from ml.evaluation.metrics import prevalence_adjusted_precision, wilson_interval


def _as_arrays(
    scores: Sequence[float] | Mapping[str, float] | np.ndarray,
    labels: Sequence[int] | Mapping[str, bool] | np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    if isinstance(scores, Mapping):
        keys = sorted(scores)
        s = np.asarray([float(scores[k]) for k in keys], dtype=float)
        if isinstance(labels, Mapping):
            y = np.asarray([1 if labels[k] else 0 for k in keys], dtype=int)
        else:
            y = np.asarray(labels, dtype=int)
    else:
        s = np.asarray(scores, dtype=float).reshape(-1)
        y = np.asarray(labels, dtype=int).reshape(-1)
    if s.shape != y.shape:
        raise ValueError("scores and labels must have the same length")
    if s.size == 0:
        raise ValueError("cannot calibrate on an empty sample")
    if not np.all(np.isfinite(s)):
        raise ValueError("scores contain NaN or infinite values")
    return s, y


def _brier(y: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean((p - y) ** 2))


@dataclass
class ScoreCalibrator:
    """A fitted, serialisable score-to-probability map."""

    method: str
    model: Any = None
    constant: float | None = None
    mean: float = 0.0
    scale: float = 1.0
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def predict(self, scores: Sequence[float] | Mapping[str, float] | np.ndarray) -> np.ndarray:
        if isinstance(scores, Mapping):
            s = np.asarray([float(scores[k]) for k in sorted(scores)], dtype=float)
        else:
            s = np.asarray(scores, dtype=float).reshape(-1)
        if self.method == "constant":
            return np.full(s.shape, float(self.constant or 0.0), dtype=float)
        if self.method == "identity":
            return np.clip(s, 0.0, 1.0)
        if self.method == "platt":
            z = (s - self.mean) / self.scale
            return self.model.predict_proba(z.reshape(-1, 1))[:, 1]
        if self.method == "isotonic":
            return np.clip(self.model.predict(s), 0.0, 1.0)
        raise ValueError(f"unknown calibration method: {self.method}")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "method": self.method,
            "mean": float(self.mean),
            "scale": float(self.scale),
            "constant": None if self.constant is None else float(self.constant),
            "diagnostics": self.diagnostics,
        }
        if self.method == "platt":
            payload["coefficient"] = float(self.model.coef_[0][0])
            payload["intercept"] = float(self.model.intercept_[0])
        elif self.method == "isotonic":
            payload["x_thresholds"] = [float(v) for v in self.model.X_thresholds_]
            payload["y_thresholds"] = [float(v) for v in self.model.y_thresholds_]
        return payload


def _fit_platt(s: np.ndarray, y: np.ndarray, seed: int) -> ScoreCalibrator:
    mean = float(np.mean(s))
    scale = float(np.std(s))
    if scale <= 0.0:
        return ScoreCalibrator("constant", constant=float(np.mean(y)))
    model = LogisticRegression(solver="lbfgs", max_iter=2000, random_state=seed)
    model.fit(((s - mean) / scale).reshape(-1, 1), y)
    return ScoreCalibrator("platt", model=model, mean=mean, scale=scale)


def _fit_isotonic(s: np.ndarray, y: np.ndarray) -> ScoreCalibrator:
    if len(np.unique(s)) < 2:
        return ScoreCalibrator("constant", constant=float(np.mean(y)))
    model = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    model.fit(s, y)
    return ScoreCalibrator("isotonic", model=model, mean=float(np.mean(s)), scale=float(np.std(s) or 1.0))


def _cross_validated_brier(
    s: np.ndarray,
    y: np.ndarray,
    method: str,
    seed: int,
    folds: int = 5,
) -> float | None:
    if len(np.unique(y)) < 2 or len(np.unique(s)) < 2:
        return None
    n_splits = min(folds, int(min(np.bincount(y))))
    if n_splits < 2:
        return None
    splitter = KFold(n_splits=n_splits, shuffle=True, random_state=seed)
    scores: list[float] = []
    for train_idx, valid_idx in splitter.split(s):
        s_train, y_train = s[train_idx], y[train_idx]
        s_valid, y_valid = s[valid_idx], y[valid_idx]
        if len(np.unique(y_train)) < 2:
            continue
        if method == "platt":
            calibrator = _fit_platt(s_train, y_train, seed)
        elif method == "isotonic":
            calibrator = _fit_isotonic(s_train, y_train)
        else:
            raise ValueError(method)
        scores.append(_brier(y_valid, calibrator.predict(s_valid)))
    return float(np.mean(scores)) if scores else None


def fit_calibrator(
    scores: Sequence[float] | Mapping[str, float] | np.ndarray,
    labels: Sequence[int] | Mapping[str, bool] | np.ndarray,
    *,
    method: str = "auto",
    seed: int = 20260101,
) -> ScoreCalibrator:
    """Fit Platt or isotonic calibration on the validation window.

    ``auto`` compares 5-fold cross-validated Brier scores on the validation
    window and picks the better method. Platt wins ties because it is smoother
    and less likely to overfit a small validation cohort.
    """
    s, y = _as_arrays(scores, labels)
    if len(np.unique(y)) < 2:
        calibrator = ScoreCalibrator("constant", constant=float(np.mean(y)))
        calibrator.diagnostics = {
            "reason": "validation sample contains a single class",
            "n": int(len(y)),
            "positive_rate": float(np.mean(y)),
        }
        return calibrator
    if len(np.unique(s)) < 2:
        calibrator = ScoreCalibrator("constant", constant=float(np.mean(y)))
        calibrator.diagnostics = {
            "reason": "validation scores are constant",
            "n": int(len(y)),
            "positive_rate": float(np.mean(y)),
        }
        return calibrator

    if method == "platt":
        chosen = _fit_platt(s, y, seed)
        chosen.diagnostics = {"selection": "forced_platt", "n": int(len(y))}
        return chosen
    if method == "isotonic":
        chosen = _fit_isotonic(s, y)
        chosen.diagnostics = {"selection": "forced_isotonic", "n": int(len(y))}
        return chosen
    if method != "auto":
        raise ValueError(f"unknown calibration method: {method}")

    brier_platt = _cross_validated_brier(s, y, "platt", seed)
    brier_isotonic = _cross_validated_brier(s, y, "isotonic", seed)
    if brier_platt is None and brier_isotonic is None:
        chosen = _fit_platt(s, y, seed)
        chosen.diagnostics = {"selection": "fallback_platt", "n": int(len(y))}
        return chosen
    if brier_isotonic is None:
        chosen = _fit_platt(s, y, seed)
        chosen.diagnostics = {
            "selection": "platt",
            "n": int(len(y)),
            "cv_brier_platt": brier_platt,
            "cv_brier_isotonic": None,
        }
        return chosen
    if brier_platt is None:
        chosen = _fit_isotonic(s, y)
        chosen.diagnostics = {
            "selection": "isotonic",
            "n": int(len(y)),
            "cv_brier_platt": None,
            "cv_brier_isotonic": brier_isotonic,
        }
        return chosen

    if brier_isotonic + 1e-4 < brier_platt:
        chosen = _fit_isotonic(s, y)
        selection = "isotonic"
    else:
        chosen = _fit_platt(s, y, seed)
        selection = "platt"
    chosen.diagnostics = {
        "selection": selection,
        "n": int(len(y)),
        "positive_rate": float(np.mean(y)),
        "cv_brier_platt": round(float(brier_platt), 8),
        "cv_brier_isotonic": round(float(brier_isotonic), 8),
    }
    return chosen


def select_operating_threshold(
    probabilities: Sequence[float] | np.ndarray,
    labels: Sequence[int] | np.ndarray,
    *,
    prevalence: float,
    alert_budget: float,
    cost_fp: float = 1.0,
    cost_fn: float = 25.0,
) -> dict:
    """Choose the validation threshold that minimises expected cost.

    The alert budget is a hard operational constraint expressed as a fraction
    of accounts (for example ``0.01`` = at most 10 alerts per 1,000 accounts).
    Expected cost is evaluated at the deployment prevalence, not the cohort
    prevalence, so a 25%-mule validation set does not silently assume that the
    bank sees 25% mules.

    This function is kept for threshold-sensitivity work. The primary operating
    point uses :func:`select_operating_point_by_budget`, because a probability
    threshold can collapse to "alert everyone" when a calibrated score has many
    ties at 1.0.
    """
    p = np.asarray(probabilities, dtype=float).reshape(-1)
    y = np.asarray(labels, dtype=int).reshape(-1)
    if p.shape != y.shape:
        raise ValueError("probabilities and labels must have the same length")
    if not 0.0 <= alert_budget <= 1.0:
        raise ValueError("alert_budget must be in [0, 1]")
    if not 0.0 <= prevalence <= 1.0:
        raise ValueError("prevalence must be in [0, 1]")

    positives = int(y.sum())
    negatives = int(len(y) - positives)
    candidates = np.unique(np.concatenate((p, [1.000001])))
    rows: list[dict[str, Any]] = []
    for threshold in candidates:
        alerts = p >= threshold
        alert_rate = float(np.mean(alerts))
        tp = int(np.sum(alerts & (y == 1)))
        fp = int(np.sum(alerts & (y == 0)))
        tpr = tp / positives if positives else 0.0
        fpr = fp / negatives if negatives else 0.0
        expected_cost = 1000.0 * (
            prevalence * (1.0 - tpr) * cost_fn + (1.0 - prevalence) * fpr * cost_fp
        )
        rows.append(
            {
                "threshold": float(threshold),
                "alert_rate": alert_rate,
                "tpr": tpr,
                "fpr": fpr,
                "expected_cost_per_1000": expected_cost,
                "feasible": alert_rate <= alert_budget + 1e-12,
            }
        )

    feasible = [row for row in rows if row["feasible"]]
    pool = feasible or rows
    best = min(
        pool,
        key=lambda row: (
            row["expected_cost_per_1000"],
            -row["tpr"],
            row["alert_rate"],
            -row["threshold"],
        ),
    )
    ppv = prevalence_adjusted_precision(best["tpr"], best["fpr"], prevalence)
    return {
        **best,
        "prevalence": prevalence,
        "alert_budget": alert_budget,
        "cost_fp": cost_fp,
        "cost_fn": cost_fn,
        "expected_alerts_per_1000": round(best["alert_rate"] * 1000.0, 3),
        "ppv_at_prevalence": None if ppv is None else round(ppv, 6),
        "selected_on": "validation",
        "feasible": bool(feasible),
    }


def top_k_predictions(
    scores: Mapping[str, float] | Sequence[float],
    k: int,
    accounts: Sequence[str] | None = None,
) -> dict[str, bool]:
    """Select exactly ``k`` accounts, breaking ties by account id.

    A bank alert queue has a fixed review capacity. Ranking by raw score and
    cutting the queue is more honest than a probability threshold that may
    select 25% of accounts because the calibrated score saturates.
    """
    if isinstance(scores, Mapping):
        if accounts is None:
            accounts = sorted(scores)
        ranked = sorted(accounts, key=lambda account: (-float(scores[account]), str(account)))
        selected = set(ranked[: max(0, int(k))])
        return {account: account in selected for account in accounts}
    values = np.asarray(scores, dtype=float).reshape(-1)
    if accounts is None:
        accounts = [str(i) for i in range(len(values))]
    mapping = {account: float(values[i]) for i, account in enumerate(accounts)}
    return top_k_predictions(mapping, k)


def select_operating_point_by_budget(
    scores: Mapping[str, float] | Sequence[float],
    labels: Sequence[int] | np.ndarray,
    *,
    prevalence: float,
    alert_budget: float,
    cost_fp: float = 1.0,
    cost_fn: float = 25.0,
    rate_grid: Sequence[float] | None = None,
) -> dict:
    """Choose a validation alert-queue size under the budget and cost matrix.

    The queue is ranked by the supplied score. The function evaluates candidate
    queue fractions, computes TPR/FPR at each, and picks the feasible fraction
    with the lowest expected cost at the deployment prevalence. The returned
    ``threshold`` is the score of the last selected validation account and is
    informational; test predictions use the same queue fraction so a tied score
    cannot silently expand the queue.
    """
    if isinstance(scores, Mapping):
        accounts = sorted(scores)
        s = np.asarray([float(scores[a]) for a in accounts], dtype=float)
        account_order = accounts
    else:
        s = np.asarray(scores, dtype=float).reshape(-1)
        account_order = [str(i) for i in range(len(s))]
    y = np.asarray(labels, dtype=int).reshape(-1)
    if s.shape != y.shape:
        raise ValueError("scores and labels must have the same length")
    if not 0.0 <= alert_budget <= 1.0:
        raise ValueError("alert_budget must be in [0, 1]")
    if not 0.0 <= prevalence <= 1.0:
        raise ValueError("prevalence must be in [0, 1]")
    if rate_grid is None:
        rate_grid = (0.0, 0.001, 0.0025, 0.005, 0.0075, 0.01, 0.02, 0.03, 0.05, 0.075, 0.10, 0.15, 0.20, 0.25)

    n = len(s)
    positives = int(y.sum())
    negatives = int(n - positives)
    score_by_account = {account: float(s[i]) for i, account in enumerate(account_order)}
    ranked_pairs = sorted(
        zip(account_order, s), key=lambda pair: (-float(pair[1]), pair[0])
    )
    ranked_accounts = [account for account, _ in ranked_pairs]
    rows: list[dict[str, Any]] = []
    for rate in rate_grid:
        k = 0 if rate <= 0.0 else max(1, int(round(rate * n)))
        k = min(k, n)
        selected = set(ranked_accounts[:k])
        predicted = np.asarray([1 if account in selected else 0 for account in account_order], dtype=int)
        tp = int(np.sum((predicted == 1) & (y == 1)))
        fp = int(np.sum((predicted == 1) & (y == 0)))
        tpr = tp / positives if positives else 0.0
        fpr = fp / negatives if negatives else 0.0
        alert_rate = k / n if n else 0.0
        expected_cost = 1000.0 * (
            prevalence * (1.0 - tpr) * cost_fn + (1.0 - prevalence) * fpr * cost_fp
        )
        cutoff = score_by_account[ranked_accounts[k - 1]] if k > 0 else float("inf")
        rows.append(
            {
                "threshold": cutoff,
                "k": k,
                "alert_rate": alert_rate,
                "tpr": tpr,
                "fpr": fpr,
                "expected_cost_per_1000": expected_cost,
                "feasible": alert_rate <= alert_budget + 1e-12,
            }
        )

    feasible = [row for row in rows if row["feasible"]]
    pool = feasible or rows
    best = min(
        pool,
        key=lambda row: (
            row["expected_cost_per_1000"],
            -row["tpr"],
            row["alert_rate"],
            -row["k"],
        ),
    )
    ppv = prevalence_adjusted_precision(best["tpr"], best["fpr"], prevalence)
    return {
        **best,
        "prevalence": prevalence,
        "alert_budget": alert_budget,
        "cost_fp": cost_fp,
        "cost_fn": cost_fn,
        "expected_alerts_per_1000": round(best["alert_rate"] * 1000.0, 3),
        "ppv_at_prevalence": None if ppv is None else round(ppv, 6),
        "selected_on": "validation",
        "feasible": bool(feasible),
        "ranking": "raw_score",
    }


def thresholds_for_alert_rates(
    probabilities: Sequence[float] | np.ndarray,
    alert_rates: Sequence[float],
) -> list[dict]:
    """Validation quantile thresholds for a sensitivity table."""
    p = np.asarray(probabilities, dtype=float).reshape(-1)
    rows: list[dict] = []
    for rate in alert_rates:
        if not 0.0 < rate <= 1.0:
            raise ValueError("alert rates must be in (0, 1]")
        threshold = float(np.quantile(p, 1.0 - rate, method="higher"))
        rows.append(
            {
                "target_alert_rate": rate,
                "threshold": threshold,
                "validation_alert_rate": float(np.mean(p >= threshold)),
                "selected_on": "validation",
            }
        )
    return rows


def threshold_sensitivity(
    probabilities: Sequence[float] | np.ndarray,
    labels: Sequence[int] | np.ndarray,
    thresholds: Sequence[float],
    *,
    prevalence: float,
) -> list[dict]:
    """Metrics at fixed thresholds. Thresholds must come from validation or a
    pre-declared grid, never from the test labels."""
    p = np.asarray(probabilities, dtype=float).reshape(-1)
    y = np.asarray(labels, dtype=int).reshape(-1)
    positives = int(y.sum())
    negatives = int(len(y) - positives)
    rows: list[dict] = []
    for threshold in thresholds:
        alerts = p >= threshold
        tp = int(np.sum(alerts & (y == 1)))
        fp = int(np.sum(alerts & (y == 0)))
        tpr = tp / positives if positives else 0.0
        fpr = fp / negatives if negatives else 0.0
        ppv = prevalence_adjusted_precision(tpr, fpr, prevalence)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        low, high = wilson_interval(tp, int(alerts.sum()))
        rows.append(
            {
                "threshold": float(threshold),
                "alerts": int(alerts.sum()),
                "tp": tp,
                "fp": fp,
                "alert_rate": round(float(np.mean(alerts)), 6),
                "precision": round(precision, 6),
                "precision_wilson_95": [round(low, 6), round(high, 6)],
                "recall": round(tpr, 6),
                "fpr": round(fpr, 6),
                "ppv_at_prevalence": None if ppv is None else round(ppv, 6),
                "alerts_per_1000": round(float(np.mean(alerts)) * 1000.0, 3),
            }
        )
    return rows


def reliability_diagram_bins(
    labels: Sequence[int] | np.ndarray,
    probabilities: Sequence[float] | np.ndarray,
    *,
    n_bins: int = 10,
) -> list[dict[str, Any]]:
    """Compute equal-width reliability diagram bins over [0, 1]."""
    y = np.asarray(labels, dtype=float).reshape(-1)
    p = np.clip(np.asarray(probabilities, dtype=float).reshape(-1), 0.0, 1.0)
    edges = np.linspace(0.0, 1.0, max(2, int(n_bins)) + 1)
    bins: list[dict[str, Any]] = []
    for i in range(len(edges) - 1):
        lo, hi = float(edges[i]), float(edges[i + 1])
        mask = (p >= lo) & (p <= hi if i == len(edges) - 2 else p < hi)
        cnt = int(mask.sum())
        bins.append(
            {
                "bin_low": round(lo, 4),
                "bin_high": round(hi, 4),
                "count": cnt,
                "mean_confidence": round(float(p[mask].mean()), 6) if cnt else None,
                "empirical_rate": round(float(y[mask].mean()), 6) if cnt else None,
            }
        )
    return bins


def expected_calibration_error(
    labels: Sequence[int] | np.ndarray,
    probabilities: Sequence[float] | np.ndarray,
    *,
    n_bins: int = 10,
) -> float:
    """Compute Expected Calibration Error (ECE) weighted by bin frequency."""
    y = np.asarray(labels, dtype=float).reshape(-1)
    n = len(y)
    if n == 0:
        return 0.0
    ece = 0.0
    for b in reliability_diagram_bins(y, probabilities, n_bins=n_bins):
        if b["count"] > 0:
            ece += (b["count"] / n) * abs(b["empirical_rate"] - b["mean_confidence"])
    return round(float(ece), 6)
