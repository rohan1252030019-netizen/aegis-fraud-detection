"""
AEGIS - Phase 2.1/2.2 quantitative evaluation (SYNTHETIC).

Protocol:
- Three chronological windows with disjoint account namespaces:
  train -> validation -> test.
- Comparison baselines are fitted on the train window only.
- Calibrators and operating thresholds are fitted on the validation window only.
- The test window is scored exactly once per method, after every operating
  point has been frozen.
- Reports thresholded metrics, PR-AUC, precision@k, precision at an alert
  budget, recall at fixed FPR, bootstrap 95% CIs, paired bootstrap differences,
  McNemar tests, prevalence-adjusted PPV at 25%/5%/1%, and threshold
  sensitivity.
- Writes a JSON artifact with data hash, git commit, seed and machine spec, then
  renders docs/EVALUATION.md from that artifact.

Every number comes from generated data. The cohort is detector-aligned, so it
is circular by construction. This is not independent validation and must not be
presented as production performance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from app.services.pipeline_orchestrator import (  # noqa: E402
    AegisPipelineOrchestrator,
    PipelineContext,
    pipeline_orchestrator,
)
from ml.behavioral.detector import (  # noqa: E402
    BEHAVIORAL_FEATURES,
    BehavioralAnomalyDetector,
)
from ml.evaluation.calibration import (  # noqa: E402
    fit_calibrator,
    select_operating_point_by_budget,
    select_operating_threshold,
    threshold_sensitivity,
    thresholds_for_alert_rates,
    top_k_predictions,
)
from ml.evaluation.metrics import (  # noqa: E402
    alert_budget_metrics,
    alert_to_case_ratio,
    average_precision,
    binary_metrics,
    bootstrap_intervals,
    compute_metrics,
    mcnemar_test,
    paired_bootstrap_difference,
    paired_recall_difference,
    precision_at_k,
    precision_at_recall,
    prevalence_adjusted_average_precision,
    prevalence_adjusted_precision,
    recall_at_fpr,
    recall_at_k,
    recall_at_precision,
    tpr_fpr_at_threshold,
    wilson_interval,
)
from ml.pipeline_stages import ORCHESTRATOR_STAGES, STAGE_BY_NAME  # noqa: E402


DATASET_LABEL = "SYNTHETIC_BEHAVIOUR_DEFINED_V3"
EVALUATION_VERSION = "2.1"
DEFAULT_SEED = 20260201
DEFAULT_ACCOUNTS = 900
DEFAULT_MULES = 228
DEFAULT_BOOTSTRAP = 1000
PREVALENCES = (0.25, 0.05, 0.01)
FIXED_FPR_TARGETS = (0.01, 0.05, 0.10, 0.25)
ALERT_RATES = (0.001, 0.005, 0.01, 0.02, 0.05, 0.10)
OPERATING_PREVALENCE = 0.01
ALERT_BUDGET = 0.01
COST_FP = 1.0
COST_FN = 25.0
LEGACY_FUSION_THRESHOLD = 40.0
RAW_SCORE_GRID = (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0)


# ---------------------------------------------------------------------------
# Data generation (unchanged generator; Phase 2.1d adds the evasive generator)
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
    train, validation and test windows so no account can appear on both sides of
    the split.
    """
    import random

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
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, format="ISO8601")
    return df, ground_truth


def build_time_split(
    *,
    seed: int = DEFAULT_SEED,
    accounts: int = DEFAULT_ACCOUNTS,
    mules: int = DEFAULT_MULES,
    now: datetime | None = None,
    lookback_days: float = 7.0,
    generator: str = "v3",
    holdout_archetype: str | None = None,
) -> dict[str, Any]:
    """Build train/validation/test cohorts with disjoint accounts and time.

    ``generator="v3"`` is the Phase 2.1d default. It holds the unseen-typology
    archetype out of train and validation and injects it into test only.
    ``generator="v2"`` keeps the earlier detector-aligned generator available for
    reproducing historical artifacts and for backward-compatible tests.
    ``generator="v3_1"`` is the Phase 2.2 tell-reduced generator. Passing
    ``holdout_archetype`` additionally excludes that archetype from train and
    validation and forces it into the test window (leave-one-archetype-out).
    """
    if mules >= accounts:
        raise ValueError("mules must be fewer than accounts")
    if generator not in {"v2", "v3", "v3_1"}:
        raise ValueError("generator must be 'v2', 'v3' or 'v3_1'")
    now = now or datetime.now(timezone.utc)
    legit = accounts - mules
    splits = {
        "train": now - timedelta(days=21),
        "validation": now - timedelta(days=14),
        "test": now,
    }
    namespaces = {"train": "TR3", "validation": "VA3", "test": "TE3"}
    if generator == "v2":
        namespaces = {"train": "TR2", "validation": "VA2", "test": "TE2"}
    elif generator == "v3_1":
        namespaces = {"train": "TR31", "validation": "VA31", "test": "TE31"}
    seeds = {"train": seed, "validation": seed + 1, "test": seed + 2}
    frames: dict[str, pd.DataFrame] = {}
    truths: dict[str, dict[str, bool]] = {}
    archetypes: dict[str, dict[str, str]] = {}
    unseen_accounts: dict[str, list[str]] = {}
    unseen_archetype = ""
    for name, end_time in splits.items():
        if generator == "v3":
            from ml.evaluation.generator_v3 import generate_v3_dataset

            df, truth, meta = generate_v3_dataset(
                num_legit=legit,
                num_mule=mules,
                seed=seeds[name],
                end_time=end_time,
                namespace=namespaces[name],
                lookback_days=lookback_days,
                include_unseen=(name == "test"),
            )
            archetypes[name] = meta["archetypes"]
            unseen_accounts[name] = list(meta["unseen_accounts"])
            unseen_archetype = meta["unseen_archetype"]
        elif generator == "v3_1":
            from ml.evaluation.generator_v3_1 import (
                ALL_ARCHETYPES,
                SEEN_ARCHETYPES,
                UNSEEN_ARCHETYPE,
                generate_v31_dataset,
            )

            if name == "test":
                allowed = list(ALL_ARCHETYPES)
                force = holdout_archetype or UNSEEN_ARCHETYPE
                heldout = holdout_archetype or UNSEEN_ARCHETYPE
            else:
                excluded = holdout_archetype or UNSEEN_ARCHETYPE
                allowed = [item for item in SEEN_ARCHETYPES if item != excluded]
                if holdout_archetype and holdout_archetype not in SEEN_ARCHETYPES:
                    allowed = [item for item in ALL_ARCHETYPES if item != excluded and item != UNSEEN_ARCHETYPE]
                force = None
                heldout = None
            df, truth, meta = generate_v31_dataset(
                num_legit=legit,
                num_mule=mules,
                seed=seeds[name],
                end_time=end_time,
                namespace=namespaces[name],
                lookback_days=lookback_days,
                archetypes=allowed,
                force_archetype=force,
                heldout_archetype=heldout,
            )
            archetypes[name] = meta["archetypes"]
            unseen_accounts[name] = list(meta["unseen_accounts"])
            unseen_archetype = meta["unseen_archetype"] or unseen_archetype
        else:
            df, truth = generate_benchmark_dataset(
                num_legit=legit,
                num_mule=mules,
                seed=seeds[name],
                end_time=end_time,
                namespace=namespaces[name],
                lookback_days=lookback_days,
            )
            archetypes[name] = {}
            unseen_accounts[name] = []
        frames[name] = df
        truths[name] = truth

    if not frames["train"]["timestamp"].max() < frames["validation"]["timestamp"].min():
        raise AssertionError("train/validation windows overlap in time")
    if not frames["validation"]["timestamp"].max() < frames["test"]["timestamp"].min():
        raise AssertionError("validation/test windows overlap in time")
    if not set(truths["train"]).isdisjoint(set(truths["validation"])):
        raise AssertionError("train/validation accounts overlap")
    if not set(truths["validation"]).isdisjoint(set(truths["test"])):
        raise AssertionError("validation/test accounts overlap")
    if generator in {"v3", "v3_1"} and unseen_accounts["train"]:
        raise AssertionError("unseen archetype leaked into the training window")
    if generator in {"v3", "v3_1"} and unseen_accounts["validation"]:
        raise AssertionError("unseen archetype leaked into the validation window")

    return {
        "frames": frames,
        "truths": truths,
        "windows": splits,
        "accounts": accounts,
        "mules": mules,
        "legit": legit,
        "seed": seed,
        "lookback_days": lookback_days,
        "generator": generator,
        "archetypes": archetypes,
        "unseen_accounts": unseen_accounts,
        "unseen_archetype": unseen_archetype,
    }


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def stage_latency_buckets():
    return {name: [] for name in ORCHESTRATOR_STAGES}


def summary_stats(values):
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


def _labels(truth: Mapping[str, bool]) -> dict[str, int]:
    return {account: (1 if truth[account] else 0) for account in sorted(truth)}


def _score_map(scores: Mapping[str, float], accounts: Iterable[str]) -> dict[str, float]:
    return {account: float(scores[account]) for account in accounts}


def _predict_map(calibrator, scores: Mapping[str, float]) -> dict[str, float]:
    keys = sorted(scores)
    values = calibrator.predict(np.asarray([scores[k] for k in keys], dtype=float))
    return {key: float(value) for key, value in zip(keys, values)}


def bootstrap_ci(
    y_true: Mapping[str, bool],
    y_pred: Mapping[str, bool],
    scores: Mapping[str, float],
    iterations: int = 1000,
    seed: int = 20260101,
) -> dict[str, tuple[float | None, float | None]]:
    """Backward-compatible B7 API: percentile CIs keyed by the old names.

    ``ml.evaluation.metrics.bootstrap_intervals`` is the single implementation;
    this wrapper only renames ``AP`` to ``PR_AUC`` for older callers.
    """
    intervals = bootstrap_intervals(
        y_true,
        scores,
        preds=y_pred,
        iterations=iterations,
        seed=seed,
    )
    return {
        "Precision": intervals.get("Precision"),
        "Recall": intervals.get("Recall"),
        "F1": intervals.get("F1"),
        "PR_AUC": intervals.get("AP"),
    }


def _dataframe_sha256(df: pd.DataFrame) -> str:
    canonical = df.sort_values("transaction_id").to_csv(index=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _split_hash(frames: Mapping[str, pd.DataFrame]) -> str:
    digest = hashlib.sha256()
    for name in ("train", "validation", "test"):
        digest.update(name.encode("utf-8"))
        digest.update(_dataframe_sha256(frames[name]).encode("ascii"))
    return digest.hexdigest()


def _git_info() -> dict[str, Any]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return {"commit": commit, "dirty_tracked_files": bool(dirty)}
    except Exception as exc:  # pragma: no cover - depends on environment
        return {"commit": None, "error": f"{type(exc).__name__}: {exc}"}


def _memory_gb() -> float | None:
    try:
        import psutil  # type: ignore

        return round(psutil.virtual_memory().total / 1e9, 2)
    except Exception:
        pass
    try:
        import ctypes

        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return round(status.ullTotalPhys / 1e9, 2)
    except Exception:
        return None


def machine_spec() -> dict[str, Any]:
    versions: dict[str, str] = {"python": sys.version.split()[0]}
    # Report label -> importable module name (``scikit-learn`` imports as ``sklearn``).
    modules = {
        "numpy": "numpy",
        "pandas": "pandas",
        "scikit-learn": "sklearn",
        "xgboost": "xgboost",
        "networkx": "networkx",
    }
    for label, module_name in modules.items():
        try:
            module = __import__(module_name)
            versions[label] = getattr(module, "__version__", "unknown")
        except Exception:
            versions[label] = "not installed"
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "memory_gb": _memory_gb(),
        "versions": versions,
    }


def _json_default(value: Any):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


# ---------------------------------------------------------------------------
# Baselines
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
        scores[acc] = max(max_amount / 9500.0, total_volume / 18000.0)

    duration_ms = (time.monotonic() - start_time) * 1000
    return predictions, scores, duration_ms / max(1, len(ground_truth))


def _feature_matrix(df, accounts):
    matrix = []
    for acc in accounts:
        features = pipeline_orchestrator.behavioral_detector.extract_features(acc, df)
        matrix.append([float(features.get(name, 0.0)) for name in BEHAVIORAL_FEATURES])
    return np.asarray(matrix, dtype=float)


def fit_isolation_forest(train_df, train_truth, seed=42):
    from sklearn.ensemble import IsolationForest

    train_accounts = list(train_truth)
    x_train = _feature_matrix(train_df, train_accounts)
    model = IsolationForest(
        n_estimators=100,
        contamination=0.15,
        random_state=seed,
        n_jobs=-1,
    )
    start = time.monotonic()
    model.fit(x_train)
    fit_ms = (time.monotonic() - start) * 1000
    return model, fit_ms


def score_isolation_forest(model, df, truth):
    accounts = list(truth)
    x = _feature_matrix(df, accounts)
    start = time.monotonic()
    raw = -model.decision_function(x)
    score_ms = (time.monotonic() - start) * 1000
    scores = {acc: float(raw[i]) for i, acc in enumerate(accounts)}
    return scores, score_ms / max(1, len(accounts))


def evaluate_isolation_forest_baseline(train_df, train_truth, test_df, test_truth):
    """Plain unsupervised Isolation Forest fitted only on the training window."""
    model, fit_ms = fit_isolation_forest(train_df, train_truth)
    test_accounts = list(test_truth)
    x_test = _feature_matrix(test_df, test_accounts)
    hard = model.predict(x_test) == -1
    scores, per_account_ms = score_isolation_forest(model, test_df, test_truth)
    predictions = {acc: bool(hard[i]) for i, acc in enumerate(test_accounts)}
    return predictions, scores, fit_ms, per_account_ms


def fit_xgboost(train_df, train_truth, seed=42):
    try:
        from xgboost import XGBClassifier
    except ImportError:
        return None, 0.0

    train_accounts = list(train_truth)
    x_train = _feature_matrix(train_df, train_accounts)
    y_train = np.asarray([1 if train_truth[a] else 0 for a in train_accounts])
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
        random_state=seed,
        n_jobs=2,
    )
    start = time.monotonic()
    model.fit(x_train, y_train)
    fit_ms = (time.monotonic() - start) * 1000
    return model, fit_ms


def score_xgboost(model, df, truth):
    accounts = list(truth)
    x = _feature_matrix(df, accounts)
    start = time.monotonic()
    probabilities = model.predict_proba(x)[:, 1]
    score_ms = (time.monotonic() - start) * 1000
    scores = {acc: float(probabilities[i]) for i, acc in enumerate(accounts)}
    return scores, score_ms / max(1, len(accounts))


def evaluate_xgboost_baseline(train_df, train_truth, test_df, test_truth):
    model, fit_ms = fit_xgboost(train_df, train_truth)
    if model is None:
        return None
    scores, per_account_ms = score_xgboost(model, test_df, test_truth)
    predictions = {acc: scores[acc] >= 0.5 for acc in test_truth}
    return predictions, scores, fit_ms, per_account_ms


# ---------------------------------------------------------------------------
# AEGIS pipeline evaluation
# ---------------------------------------------------------------------------
def evaluate_aegis_signals(
    df,
    ground_truth,
    orchestrator=None,
    context: PipelineContext | None = None,
    progress_every: int = 100,
    progress: bool = True,
):
    """Run the pipeline once per account and capture every score component."""
    orchestrator = orchestrator or pipeline_orchestrator
    signals: dict[str, dict[str, Any]] = {}
    latencies: list[float] = []
    stage_latencies = stage_latency_buckets()
    unknown_stages: set[str] = set()
    context_timings: dict[str, Any] = {}

    accounts = list(ground_truth)
    for idx, acc in enumerate(accounts):
        if context is not None:
            res = orchestrator.run_account_investigation(acc, df, context=context)
        else:
            res = orchestrator.run_account_investigation(acc, df)

        risk = res.get("risk_profile") or {}
        layers = risk.get("layer_scores") or {}

        def _layer_score(name: str) -> float:
            layer = layers.get(name) or {}
            return float(layer.get("score", 0.0) or 0.0)

        temporal = float(
            (res.get("temporal_evidence") or {}).get("score", _layer_score("temporal"))
        )
        behavioral = float(
            (res.get("behavioral_evidence") or {}).get("score", _layer_score("behavioral"))
        )
        graph = float(
            (res.get("graph_evidence") or {}).get("score", _layer_score("graph"))
        )
        historical = _layer_score("threat_memory")
        contextual = _layer_score("contextual")
        composite = float(risk.get("composite_score", 0.0) or 0.0)

        signals[acc] = {
            "temporal": temporal,
            "behavioral": behavioral,
            "graph": graph,
            "historical": historical,
            "contextual": contextual,
            "fusion": composite,
            "risk_level": risk.get("risk_level", "UNKNOWN"),
            "confidence": float(risk.get("confidence", 0.0) or 0.0),
            "graph_features": (res.get("graph_evidence") or {}).get("features", {}),
            "behavioral_features": (res.get("behavioral_evidence") or {}).get("features", {}),
        }
        latencies.append(float(res.get("total_execution_ms", 0.0) or 0.0))
        context_timings = res.get("pipeline_context") or context_timings

        for trace_item in res.get("pipeline_trace", []):
            stage = trace_item.get("stage")
            if stage not in stage_latencies:
                unknown_stages.add(str(stage))
                continue
            stage_latencies[stage].append(float(trace_item.get("duration_ms", 0.0) or 0.0))

        if progress and ((idx + 1) % progress_every == 0 or idx == len(accounts) - 1):
            print(
                f"  processed {idx + 1}/{len(accounts)} accounts "
                f"({res.get('total_execution_ms', 0.0):.1f} ms per account)",
                flush=True,
            )

    if unknown_stages:
        raise RuntimeError(
            "Pipeline trace contains stages that are not in config/pipeline_stages.json: "
            + ", ".join(sorted(unknown_stages))
        )

    return {
        "signals": signals,
        "latencies": latencies,
        "stage_latencies": stage_latencies,
        "context_timings": context_timings,
    }


def evaluate_aegis_pipeline(df, ground_truth, orchestrator=None, context=None):
    """Backward-compatible wrapper: predictions, scores, latencies, buckets."""
    result = evaluate_aegis_signals(
        df,
        ground_truth,
        orchestrator=orchestrator,
        context=context,
        progress=False,
    )
    predictions = {
        acc: (
            result["signals"][acc]["fusion"] >= LEGACY_FUSION_THRESHOLD
            or result["signals"][acc]["risk_level"] in {"CRITICAL", "HIGH"}
        )
        for acc in ground_truth
    }
    scores = {acc: result["signals"][acc]["fusion"] for acc in ground_truth}
    return predictions, scores, result["latencies"], result["stage_latencies"]


# ---------------------------------------------------------------------------
# Method evaluation
# ---------------------------------------------------------------------------
def _calibrated_probabilities(
    val_scores: Mapping[str, float],
    val_truth: Mapping[str, bool],
    test_scores: Mapping[str, float],
) -> tuple[Any, dict[str, float], dict[str, float]]:
    calibrator = fit_calibrator(
        val_scores,
        _labels(val_truth),
        method="auto",
        seed=DEFAULT_SEED,
    )
    return calibrator, _predict_map(calibrator, val_scores), _predict_map(calibrator, test_scores)


def evaluate_method(
    name: str,
    *,
    val_scores: Mapping[str, float],
    test_scores: Mapping[str, float],
    val_truth: Mapping[str, bool],
    test_truth: Mapping[str, bool],
    calibrate: bool = True,
    fixed_threshold: float | None = None,
    description: str = "",
    bootstrap_iterations: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Calibrate on validation, select a threshold on validation, score test once."""
    val_accounts = sorted(val_truth)
    test_accounts = sorted(test_truth)
    val_labels = _labels(val_truth)
    test_labels = _labels(test_truth)

    if calibrate:
        calibrator, val_probs, test_probs = _calibrated_probabilities(
            val_scores, val_truth, test_scores
        )
        # The alert queue is ranked by the raw score. Calibration is fitted on
        # validation and reported for probability/PPV interpretation, but it is
        # not allowed to collapse a tied calibrated score into "alert everyone".
        op = select_operating_point_by_budget(
            val_scores,
            [val_labels[a] for a in val_accounts],
            prevalence=OPERATING_PREVALENCE,
            alert_budget=ALERT_BUDGET,
            cost_fp=COST_FP,
            cost_fn=COST_FN,
        )
        threshold = float(op["threshold"])
        k_val = int(op["k"])
        k_test = max(0, int(round(op["alert_rate"] * len(test_accounts))))
        val_pred = top_k_predictions(val_scores, k_val)
        test_pred = top_k_predictions(test_scores, k_test)
        calibrated_at_cutoff = None
        if math.isfinite(threshold) and calibrator is not None:
            calibrated_at_cutoff = float(calibrator.predict(np.asarray([threshold]))[0])
        calibration = {
            "method": calibrator.method,
            "diagnostics": calibrator.diagnostics,
            "to_dict": calibrator.to_dict(),
            "threshold": threshold,
            "threshold_units": "raw_score",
            "calibrated_probability_at_threshold": calibrated_at_cutoff,
            "selected_k_validation": k_val,
            "selected_k_test": k_test,
            "validation_operating_point": op,
            "brier_validation": round(
                float(np.mean((np.asarray([val_probs[a] for a in val_accounts]) - np.asarray([val_labels[a] for a in val_accounts])) ** 2)),
                6,
            ),
            "brier_test": round(
                float(np.mean((np.asarray([test_probs[a] for a in test_accounts]) - np.asarray([test_labels[a] for a in test_accounts])) ** 2)),
                6,
            ),
        }
    else:
        calibrator = None
        if fixed_threshold is None:
            raise ValueError("fixed_threshold is required when calibrate=False")
        val_probs = {a: float(val_scores[a]) for a in val_accounts}
        test_probs = {a: float(test_scores[a]) for a in test_accounts}
        threshold = float(fixed_threshold)
        val_pred = {a: val_probs[a] >= threshold for a in val_accounts}
        test_pred = {a: test_probs[a] >= threshold for a in test_accounts}
        k_val = int(sum(val_pred.values()))
        k_test = int(sum(test_pred.values()))
        tpr, fpr, alerts = tpr_fpr_at_threshold(val_truth, val_probs, threshold)
        op = {
            "threshold": threshold,
            "k": k_val,
            "alert_rate": alerts / max(1, len(val_accounts)),
            "tpr": tpr,
            "fpr": fpr,
            "prevalence": OPERATING_PREVALENCE,
            "alert_budget": ALERT_BUDGET,
            "cost_fp": COST_FP,
            "cost_fn": COST_FN,
            "expected_alerts_per_1000": round(alerts / max(1, len(val_accounts)) * 1000.0, 3),
            "ppv_at_prevalence": prevalence_adjusted_precision(
                tpr, fpr, OPERATING_PREVALENCE
            ),
            "selected_on": "pre_registered_rule",
            "feasible": (alerts / max(1, len(val_accounts))) <= ALERT_BUDGET,
        }
        calibration = {
            "method": "none",
            "diagnostics": {"reason": "pre-registered fixed rule threshold"},
            "threshold": threshold,
            "threshold_units": "raw_score",
            "selected_k_validation": k_val,
            "selected_k_test": k_test,
            "validation_operating_point": op,
        }

    metrics = compute_metrics(test_truth, test_pred, test_probs)
    # Ranking metrics use the raw score. Calibration is for the operating point;
    # isotonic calibration can create ties, so it must not silently redefine AP.
    metrics["AP"] = average_precision(test_truth, test_scores)
    metrics["AP_calibrated"] = average_precision(test_truth, test_probs)
    # Ties at the alert-queue cutoff mean the selected accounts are arbitrary.
    # Report the size of the tied block instead of pretending the cut is sharp.
    ranked_test = sorted(test_accounts, key=lambda a: (-float(test_scores[a]), a))
    if 0 < k_test <= len(ranked_test):
        cutoff_score = float(test_scores[ranked_test[k_test - 1]])
    else:
        cutoff_score = float(threshold)
    metrics["cutoff_score_test"] = cutoff_score
    metrics["cutoff_tie_count_test"] = sum(
        1 for a in test_accounts if float(test_scores[a]) == cutoff_score
    )
    metrics["cutoff_tied_fraction_test"] = round(
        metrics["cutoff_tie_count_test"] / max(1, len(test_accounts)), 6
    )
    # A 1% queue can contain only a handful of alerts; the bootstrap PPV interval
    # degenerates when no false positive is drawn. Wilson intervals on the
    # reported counts stay honest at small alert volumes.
    tp = int(metrics["TP"])
    alerts = int(metrics["TP"] + metrics["FP"])
    metrics["precision_wilson_95"] = (
        [round(value, 6) for value in wilson_interval(tp, alerts)]
        if alerts
        else [None, None]
    )
    metrics["recall_wilson_95"] = [
        round(value, 6)
        for value in wilson_interval(tp, int(metrics["TP"] + metrics["FN"]))
    ]
    metrics["precision_at_k"] = precision_at_k(
        test_truth, test_scores, int(sum(1 for v in test_truth.values() if v))
    )
    budget_k = max(1, int(math.ceil(ALERT_BUDGET * len(test_truth))))
    metrics["precision_at_alert_budget"] = precision_at_k(
        test_truth, test_scores, budget_k
    )
    metrics["alert_budget_k"] = budget_k
    metrics["alert_to_case_ratio_at_cohort_prevalence"] = alert_to_case_ratio(
        metrics["Precision"]
    )
    metrics["selected_threshold"] = threshold
    metrics["selected_k_validation"] = k_val
    metrics["selected_k_test"] = k_test
    metrics["selected_alert_rate_validation"] = op.get("alert_rate")
    metrics["validation"] = binary_metrics(val_truth, val_pred)
    metrics["validation"]["AP"] = average_precision(val_truth, val_scores)
    metrics["validation"]["AP_calibrated"] = average_precision(val_truth, val_probs)
    metrics["validation_operating_point"] = op

    prevalence_rows: dict[str, Any] = {}
    for prevalence in PREVALENCES:
        tpr = float(metrics["Recall"])
        fpr = float(metrics["FPR"])
        alerts = int(metrics["Alerts"])
        ppv = prevalence_adjusted_precision(tpr, fpr, prevalence)
        prevalence_rows[f"{prevalence:.2%}"] = {
            "prevalence": prevalence,
            "ppv": None if ppv is None else round(ppv, 6),
            "alerts_per_case": None
            if ppv is None
            else round(alert_to_case_ratio(ppv), 6)
            if ppv > 0
            else None,
            "alerts_per_1000": round(
                (prevalence * tpr + (1.0 - prevalence) * fpr) * 1000.0, 3
            ),
            "recall": round(tpr, 6),
            "fpr": round(fpr, 6),
            "ap_adjusted": prevalence_adjusted_average_precision(
                test_truth, test_scores, prevalence
            ),
        }
    metrics["prevalence"] = prevalence_rows

    metrics["recall_at_fixed_fpr"] = {
        f"{target:.0%}": recall_at_fpr(
            val_truth, val_scores, test_truth, test_scores, target
        )
        for target in FIXED_FPR_TARGETS
    }
    # Headline ranking summaries. These are descriptive test-set points; the
    # operating queue remains the validation-selected top-k above.
    metrics["precision_at_recall"] = {
        f"{target:.0%}": precision_at_recall(test_truth, test_scores, target)
        for target in (0.50, 0.80)
    }
    metrics["recall_at_precision"] = {
        f"{target:.0%}": recall_at_precision(test_truth, test_scores, target)
        for target in (0.90, 0.95, 0.99)
    }
    metrics["alert_budget_metrics"] = {
        f"{budget:.0%}": alert_budget_metrics(test_truth, test_scores, budget)
        for budget in PREVALENCES
    }
    metrics["test_base_rate"] = (
        sum(1 for value in test_truth.values() if value) / max(1, len(test_truth))
    )

    metrics["ci"] = bootstrap_intervals(
        test_truth,
        test_scores,
        preds=test_pred,
        prevalences=list(PREVALENCES),
        iterations=bootstrap_iterations,
        seed=seed,
    )

    sensitivity_thresholds = thresholds_for_alert_rates(
        [val_scores[a] for a in val_accounts], list(ALERT_RATES)
    )
    sensitivity_thresholds.append(
        {"target_alert_rate": None, "threshold": threshold, "validation_alert_rate": op["alert_rate"], "selected_on": "validation_operating_point"}
    )
    metrics["threshold_sensitivity"] = threshold_sensitivity(
        [test_scores[a] for a in test_accounts],
        [test_labels[a] for a in test_accounts],
        [row["threshold"] for row in sensitivity_thresholds],
        prevalence=OPERATING_PREVALENCE,
    )
    for row, source in zip(metrics["threshold_sensitivity"], sensitivity_thresholds):
        row["source"] = source

    metrics["calibration"] = calibration
    metrics["description"] = description
    metrics["test_scores"] = {a: round(float(test_scores[a]), 8) for a in test_accounts}
    metrics["validation_scores"] = {
        a: round(float(val_scores[a]), 8) for a in val_accounts
    }
    metrics["test_probabilities"] = {a: round(test_probs[a], 8) for a in test_accounts}
    metrics["validation_probabilities"] = {a: round(val_probs[a], 8) for a in val_accounts}
    metrics["test_predictions"] = {a: bool(test_pred[a]) for a in test_accounts}
    return metrics


# ---------------------------------------------------------------------------
# Report rendering
# ---------------------------------------------------------------------------
def _pct(value, digits=2):
    return "n/a" if value is None else f"{value * 100:.{digits}f}%"


def _num(value, digits=4):
    return "n/a" if value is None else f"{value:.{digits}f}"


def _ci(interval):
    if not interval or interval[0] is None or interval[1] is None:
        return "n/a"
    return f"[{interval[0]:.4f}, {interval[1]:.4f}]"


def _ci_pct(interval):
    if not interval or interval[0] is None or interval[1] is None:
        return "n/a"
    return f"[{interval[0] * 100:.1f}%, {interval[1] * 100:.1f}%]"


def _point_at(entry, kind: str) -> str:
    """Format a PR point with its alert count and Wilson interval."""
    if not entry or entry.get(kind) is None:
        return "n/a"
    interval = entry.get(f"{kind}_wilson_95")
    return f"{_pct(entry[kind])} (n={entry.get('alerts', 0)}; {_ci_pct(interval)})"


def render_markdown(results: dict[str, Any]) -> str:
    """Render docs/EVALUATION.md from a stored JSON artifact."""
    protocol = results["protocol"]
    provenance = results["provenance"]
    methods = results["methods"]
    primary_name = results["primary_method"]
    primary = methods[primary_name]
    best_single = results.get("best_single_signal", {})

    method_rows = "\n".join(
        f"| **{name}** | {_num(m['selected_threshold'])} | {_pct(m['Precision'])} "
        f"({m['Alerts']} alerts; {_ci_pct(m.get('precision_wilson_95'))}) | "
        f"{_pct(m['Recall'])} ({_ci_pct(m.get('recall_wilson_95'))}) | {_num(m['F1'])} | "
        f"{_num(m['AP'])} | {_pct(m['FPR'])} | {m['Alerts']} | "
        f"{_num(m['precision_at_k'])} | {_num(m['precision_at_alert_budget'])} | "
        f"{_pct(m.get('cutoff_tied_fraction_test'))} |"
        for name, m in methods.items()
    )

    headline_rows = "\n".join(
        f"| **{name}** | {_num(m['AP'])} {_ci(m['ci'].get('AP'))} | "
        f"{_point_at(m['precision_at_recall'].get('50%'), 'precision')} | "
        f"{_point_at(m['precision_at_recall'].get('80%'), 'precision')} | "
        f"{_point_at(m['recall_at_precision'].get('90%'), 'recall')} | "
        f"{_point_at(m['recall_at_precision'].get('95%'), 'recall')} | "
        f"{_point_at(m['recall_at_precision'].get('99%'), 'recall')} |"
        for name, m in methods.items()
    )

    budget_rows = "\n".join(
        f"| **{name}** | "
        + " | ".join(
            f"{_pct(m['alert_budget_metrics'][f'{b:.0%}']['precision'])} "
            f"({m['alert_budget_metrics'][f'{b:.0%}']['alerts']} alerts; "
            f"{_ci_pct(m['alert_budget_metrics'][f'{b:.0%}']['precision_wilson_95'])}) / "
            f"{_pct(m['alert_budget_metrics'][f'{b:.0%}']['recall'])}"
            for b in PREVALENCES
        )
        + " |"
        for name, m in methods.items()
    )

    heldout_rows = "\n".join(
        f"| **{name}** | {_pct(row['seen_recall'])} ({row['seen_tp']}/{row['seen_total']}) | "
        f"{_pct(row['unseen_recall'])} ({row['unseen_tp']}/{row['unseen_total']}) | "
        f"{_num(row['seen_mean_score'])} | {_num(row['unseen_mean_score'])} |"
        for name, row in results.get("heldout_typology", {}).get("methods", {}).items()
    )

    ci_rows = "\n".join(
        f"| **{name}** | {_ci(m['ci'].get('AP'))} | {_ci_pct(m['ci'].get('Precision'))} | "
        f"{_ci_pct(m['ci'].get('Recall'))} | {_ci_pct(m['ci'].get('FPR'))} | "
        f"{_ci_pct(m['ci'].get('PPV@0.01'))} | {_ci(m['ci'].get('AlertsPerCase@0.01'))} | "
        f"{_ci_pct(m.get('precision_wilson_95'))} | {_ci_pct(m.get('recall_wilson_95'))} |"
        for name, m in methods.items()
    )

    prevalence_rows = "\n".join(
        f"| **{name}** | "
        + " | ".join(
            f"{_pct(m['prevalence'][f'{p:.2%}']['ppv'])} | "
            f"{_num(m['prevalence'][f'{p:.2%}']['alerts_per_case'])} | "
            f"{_num(m['prevalence'][f'{p:.2%}']['alerts_per_1000'])} | "
            f"{_num(m['prevalence'][f'{p:.2%}']['ap_adjusted'])}"
            for p in PREVALENCES
        )
        + " |"
        for name, m in methods.items()
    )

    fpr_rows = "\n".join(
        f"| **{name}** | "
        + " | ".join(
            f"{_pct(m['recall_at_fixed_fpr'][f'{t:.0%}']['test_recall'])} "
            f"({_pct(m['recall_at_fixed_fpr'][f'{t:.0%}']['test_fpr'])} test FPR)"
            for t in FIXED_FPR_TARGETS
        )
        + " |"
        for name, m in methods.items()
    )

    sensitivity_rows = "\n".join(
        f"| `{row['threshold']:.6f}` | {row.get('source', {}).get('target_alert_rate') if row.get('source', {}).get('target_alert_rate') is not None else 'selected'} | "
        f"{_pct(row['alert_rate'])} | {row['alerts']} | "
        f"{_pct(row['precision'])} ({_ci_pct(row.get('precision_wilson_95'))}) | {_pct(row['recall'])} | "
        f"{_pct(row['fpr'])} | {_pct(row['ppv_at_prevalence'])} | {_num(row['alerts_per_1000'])} |"
        for row in primary["threshold_sensitivity"]
    )

    ablation_rows = "\n".join(
        f"| **{name}** | {_num(m['AP'])} | {_pct(m['Recall'])} | {_pct(m['FPR'])} | "
        f"{_pct(m['prevalence']['1.00%']['ppv'])} | {_num(m['prevalence']['1.00%']['ap_adjusted'])} |"
        for name, m in results.get("ablations", {}).items()
    )

    comparison_rows = "\n".join(
        f"| **{row['a']}** vs **{row['b']}** | {_num(row['ap']['observed_difference'])} | "
        f"{_ci(row['ap']['ci'])} | {_num(row['ap']['p_value'])} | "
        f"{_num(row['mcnemar']['p_value'])} |"
        for row in results.get("paired_comparisons", [])
    )

    recall_rows = "\n".join(
        f"| **{row['b']}** | {_num(row['recall_at_own_operating_point']['observed_difference'])} | "
        f"{_ci(row['recall_at_own_operating_point']['ci'])} | "
        f"{_num(row['recall_at_own_operating_point']['p_value'])} | "
        f"{_pct(row['recall_at_matched_budget']['a'])} | "
        f"{_pct(row['recall_at_matched_budget']['b'])} | "
        f"{_num(row['recall_at_matched_budget']['difference'])} |"
        for row in results.get("paired_comparisons", [])
    )

    latency = results["latency"]
    stage_rows = "\n".join(
        "| **{idx}. {label}** (`{key}`) | `{mean}` | `{p50}` | `{p95}` | `{p99}` | {n} |".format(
            idx=index + 1,
            label=STAGE_BY_NAME[name]["label"],
            key=name,
            mean=fmt_ms(stats["mean"]),
            p50=fmt_ms(stats["p50"]),
            p95=fmt_ms(stats["p95"]),
            p99=fmt_ms(stats["p99"]),
            n=stats["n"],
        )
        for index, name in enumerate(ORCHESTRATOR_STAGES)
        for stats in [results["stage_stats"][name]]
    )

    method_list = "\n".join(
        f"{idx}. **{name}** — {m['description']}"
        for idx, (name, m) in enumerate(methods.items(), start=1)
    )

    circularity = "\n".join(f"- {item}" for item in results.get("circularity", []))

    return f"""# AEGIS Synthetic Evaluation & Benchmark Report (Phase {protocol.get('evaluation_version', '2.1')})

**Dataset label**: `{protocol['dataset_label']}` — generated data only, not customer data  
**Evaluation date**: {provenance['generated_at']}  
**Generator**: `{protocol.get('generator', 'v2')}` (run via `scripts/evaluate_pipeline.py`)  
**Git commit**: `{provenance['git']['commit']}` (tracked files dirty: {provenance['git'].get('dirty_tracked_files')})  
**Data SHA-256**: `{provenance['data_sha256']}`  
**Seed**: `{protocol['seed']}`  
**Specification reference**: VIT FF No. 180 (Section 3 Performance Metrics) and Patent Claims 1-8

> **Status: synthetic benchmark, not independent validation.** The generator
> defines mule archetypes by behaviour; V3.1 additionally removes the identifier
> and timing tells found in V3. The cohort is still generated, not a bank sample.
> These numbers describe pipeline behaviour on generated data, not real-world
> fraud-detection performance. No production, regulatory or sub-100 ms claim is
> made. Legal/regulatory interpretation needs compliance/legal review.

---

## 1. Evaluation Protocol

| Property | Value |
| :--- | :--- |
| Dataset label | `{protocol['dataset_label']}` |
| Generator | `{protocol.get('generator', 'v2')}` |
| Unseen-typology holdout | `{protocol.get('unseen_archetype') or 'not used'}` ({protocol.get('unseen_test_accounts', 0)} test accounts) |
| Split type | Three chronological windows, disjoint account namespaces |
| Train window | {protocol['train_start']} to {protocol['train_end']} |
| Validation window | {protocol['validation_start']} to {protocol['validation_end']} |
| Test window | {protocol['test_start']} to {protocol['test_end']} |
| Accounts per window | {protocol['accounts']} ({protocol['mules']} mules, {protocol['legit']} legitimate) |
| Test base rate | {protocol['test_base_rate']:.2%} |
| Transactions (train / validation / test) | {protocol['train_transactions']} / {protocol['validation_transactions']} / {protocol['test_transactions']} |
| Bootstrap iterations | {protocol['bootstrap_iterations']} |
| Operating prevalence for threshold selection | {protocol['operating_prevalence']:.2%} |
| Alert budget | {protocol['alert_budget']:.2%} of accounts ({protocol['alert_budget'] * 1000:.0f} per 1,000) |
| Cost matrix | C_fp = {protocol['cost_fp']}, C_fn = {protocol['cost_fn']} (documented assumption; needs compliance/legal review) |
| precision@k | k = {protocol['test_mules']} (number of generated mules in test) |
| precision at alert budget | k = {primary['alert_budget_k']} |

The train window fits the comparison baselines. The validation window fits every
calibrator and selects every operating threshold. The test window is scored once
per method after the operating points are frozen. No account appears in more
than one window. The deployed AEGIS behavioural artifact is frozen; the report
also includes a train-window refit as a strict out-of-time diagnostic.

## 2. Methods Compared

{method_list}

## 3. Headline Ranking Results (Test Scored Once)

PR-AUC is the headline. PR points are descriptive summaries of the test ranking,
not operating points selected on test. Every precision figure carries its alert
count and Wilson score interval. `P@R50` means precision when the ranking first
reaches 50% recall; `R@P90` means the highest recall among prefixes whose
precision is at least 90%.

| Method | PR-AUC (95% CI) | P@R50 (alerts; Wilson) | P@R80 (alerts; Wilson) | R@P90 (alerts; Wilson) | R@P95 (alerts; Wilson) | R@P99 (alerts; Wilson) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
{headline_rows}

### Thresholded Alert Queue at the Validation-Selected Budget

The queue is the top-k ranked by raw score, where k comes from the validation
window only. "Tied at cutoff" is the fraction of test accounts sharing the cutoff
score; a large tied block means the selection inside that block is arbitrary and
only the score band, not the individual account, is evidence.

| Method | Threshold | Precision (alerts; Wilson) | Recall (Wilson) | F1 | PR-AUC | FPR | Alerts | precision@k | precision@budget | Tied at cutoff |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{method_rows}

The test cohort is {protocol['test_base_rate']:.1%} mules by construction, and the
{protocol['alert_budget']:.0%} budget selects only {primary['selected_k_test']} of
{protocol['accounts']} accounts. Precision at this queue size is a small-sample
number; read it with the Wilson interval and with the prevalence-matched rows
below, not as a deployment precision estimate.

### 95% Bootstrap Confidence Intervals

Percentile bootstrap over test accounts ({protocol['bootstrap_iterations']} resamples, seed {protocol['bootstrap_seed']}). The last two columns are Wilson score intervals on the reported TP/FP/FN counts; they are the reliable interval when the alert queue contains only a few accounts.

| Method | AP 95% CI | Precision 95% CI | Recall 95% CI | FPR 95% CI | PPV@1% 95% CI | Alerts/case@1% 95% CI | Precision Wilson 95% | Recall Wilson 95% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{ci_rows}

## 4. Held-Out Typology (Unseen Archetype)

The generator holds one behavioural archetype out of train and validation and
injects it only into test: **`{results.get('heldout_typology', {}).get('unseen_archetype', 'n/a')}`**.
No model, threshold or calibrator saw this archetype before the test scoring.
Recall is measured on each method's own frozen queue.

| Method | Seen-archetype recall | Unseen-archetype recall | Mean score, seen | Mean score, unseen |
| :--- | ---: | ---: | ---: | ---: |
{heldout_rows}

## 5. Prevalence-Matched Alert Budgets and Prevalence-Adjusted PPV

A prevalence-matched budget cuts the queue at the same fraction as the cohort
prevalence. At a 5% budget on a 5%-prevalence cohort a random ranker would fill
the queue with about one mule per twenty alerts. Values are
`precision / recall`; precision is followed by its alert count and Wilson interval.

| Method | 25% budget (P / R) | 5% budget (P / R) | 1% budget (P / R) |
| :--- | ---: | ---: | ---: |
{budget_rows}

For each prevalence the table below shows: PPV, alerts per true case, alerts per
1,000 accounts, and prevalence-adjusted PR-AUC. Recall does not depend on
prevalence and is in Section 3.

| Method | PPV@25% | Alerts/case@25% | Alerts/1k@25% | AP@25% | PPV@5% | Alerts/case@5% | Alerts/1k@5% | AP@5% | PPV@1% | Alerts/case@1% | Alerts/1k@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{prevalence_rows}

## 6. Recall at Fixed FPR

Each threshold is selected on the validation window to meet the target FPR, then
applied once to the test window. The test FPR is shown in parentheses.

| Method | Recall@1% FPR | Recall@5% FPR | Recall@10% FPR | Recall@25% FPR |
| :--- | ---: | ---: | ---: | ---: |
{fpr_rows}

## 7. Paired Comparisons

Paired bootstrap over the same test accounts ({protocol['paired_bootstrap_iterations']} resamples). AP differences use the full ranking. McNemar is the exact two-sided test on the two frozen alert queues. The primary method's queue already contains only {primary['selected_k_test']} accounts (the {protocol['alert_budget']:.0%} budget), so a recall comparison against a method that alerts far more accounts is not a like-for-like comparison; both views are shown.

| Comparison | ΔAP | ΔAP 95% CI | ΔAP p | McNemar p |
| :--- | ---: | ---: | ---: | ---: |
{comparison_rows}

Recall on the frozen decisions. "Own queue" compares each method's own validation-selected queue (paired bootstrap over the reported decisions). "At matched k" cuts **both** rankings to the primary queue size of {primary['selected_k_test']} accounts and is a descriptive point estimate, not a significance test.

| Method vs primary | ΔRecall own queue | 95% CI | p | Primary recall@k | Method recall@k | ΔRecall@k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
{recall_rows}

## 8. Threshold Sensitivity (Primary AEGIS Fusion)

Thresholds are validation quantiles at the stated alert rates, plus the
validation-selected operating point. Metrics are measured on test only. Every
row uses `score >= threshold` semantics, so a row can alert more accounts than
the deployed queue: the queue is cut at the validation-selected top-k and breaks
ties deterministically. The selected row and the 1% row therefore share the same
threshold but not the same alert count.

| Threshold | Source alert rate | Test alert rate | Alerts | Precision (Wilson) | Recall | FPR | PPV@1% | Alerts/1k |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{sensitivity_rows}

## 9. Ablation (Diagnostic)

The deployed formula is a fixed weighted sum with weights 0.25 temporal, 0.25
behavioral, 0.30 graph, 0.10 historical and 0.10 contextual; the contextual
score is currently always zero, so the deployed maximum is 90. The "minus"
variants renormalise the remaining weights and are **diagnostics, not the
deployed formula**. They are not a basis for changing graph rules, its weight or
its inclusion: any such decision must come from train/validation evidence on V3
and public datasets, with patent approval for rule changes.

| Variant | AP | Recall | FPR | PPV@1% | AP@1% |
| :--- | ---: | ---: | ---: | ---: | ---: |
{ablation_rows}

**Best single signal selected on validation AP**: {best_single.get('name', 'n/a')}
(validation AP = {_num(best_single.get('validation_ap'))}, test AP = {_num(best_single.get('test_ap'))}).
Signals tied at the same validation AP: {', '.join(best_single.get('tied_on_validation_ap', [])) or 'none'}.
The primary fusion test AP is {_num(primary['AP'])}. The paired comparison table above
states whether the difference is distinguishable from zero. A tie on validation AP is
reported explicitly so a single name is not presented as a unique winner.

## 10. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator.
Stage keys come from `config/pipeline_stages.json`; an unknown stage aborts the
run. With a batch context, preprocessing is amortised across accounts and the
graph is built once per window.

| Pipeline Stage | Mean (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
{stage_rows}
| **Total full pipeline (mean per account)** | **`{fmt_ms(latency['mean'])}`** | **`{fmt_ms(latency['p50'])}`** | **`{fmt_ms(latency['p95'])}`** | **`{fmt_ms(latency['p99'])}`** | **{latency['n']}** |

Batch context timings (milliseconds, one build per window):

| Window | Preprocessing | Graph build | Verification index | Accounts |
| :--- | ---: | ---: | ---: | ---: |
| Validation | `{fmt_ms(results['context_timings']['validation'].get('preprocessing_ms'))}` | `{fmt_ms(results['context_timings']['validation'].get('graph_build_ms'))}` | `{fmt_ms(results['context_timings']['validation'].get('verification_index_ms'))}` | {results['context_timings']['validation'].get('account_count')} |
| Test | `{fmt_ms(results['context_timings']['test'].get('preprocessing_ms'))}` | `{fmt_ms(results['context_timings']['test'].get('graph_build_ms'))}` | `{fmt_ms(results['context_timings']['test'].get('verification_index_ms'))}` | {results['context_timings']['test'].get('account_count')} |

`n/a` means the stage produced no samples in this run.

## 11. Calibration Details

| Method | Calibration | Selection | Validation Brier | Test Brier | Selected threshold | Validation alert rate |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
""" + "\n".join(
        f"| **{name}** | {m['calibration']['method']} | "
        f"{m['calibration'].get('diagnostics', {}).get('selection', 'n/a')} | "
        f"{_num(m['calibration'].get('brier_validation'))} | "
        f"{_num(m['calibration'].get('brier_test'))} | "
        f"{_num(m['selected_threshold'], 6)} | "
        f"{_pct(m['calibration'].get('validation_operating_point', {}).get('alert_rate'))} |"
        for name, m in methods.items()
    ) + f"""

## 12. Machine and Reproduction

| Property | Value |
| :--- | :--- |
| Platform | `{provenance['machine']['platform']}` |
| Machine | `{provenance['machine']['machine']}` |
| Processor | `{provenance['machine']['processor']}` |
| CPU count | {provenance['machine']['cpu_count']} |
| Memory (GB) | {provenance['machine']['memory_gb']} |
| Python | `{provenance['machine']['versions']['python']}` |
| numpy | `{provenance['machine']['versions']['numpy']}` |
| pandas | `{provenance['machine']['versions']['pandas']}` |
| scikit-learn | `{provenance['machine']['versions']['scikit-learn']}` |
| xgboost | `{provenance['machine']['versions']['xgboost']}` |
| Runtime (s) | {provenance['runtime_seconds']} |

Reproduce with:

```bash
python scripts/evaluate_pipeline.py --accounts {protocol['accounts']} --mules {protocol['mules']} --seed {protocol['seed']} --end-time {protocol['end_time']}
```

`seed` plus `--end-time` fully describes the synthetic cohort; the data SHA-256
above pins the exact transactions.

The JSON artifact is stored at `{results['artifact_path']}`. Regenerate this
report from the artifact with:

```bash
python scripts/render_evaluation.py --artifact {results['artifact_path']}
```

## 13. What Is Still Circular or Unresolved

{circularity}

## 14. What This Run Shows

1. **Measurement is train/validation/test separated.** Baselines are fitted on
   train, calibrators and thresholds on validation, and test is scored once.
2. **The generator no longer copies detector thresholds.** V3 defines archetypes
   by behaviour and holds one archetype out of train and validation. Device ids
   belong to the sending account, and the legitimate population includes
   merchant, payroll, shared-device and fan-out structures.
3. **The held-out archetype is the generalisation probe.** Seen versus unseen
   recall is in Section 4. A method that only works on the archetypes it was
   tuned for will show a gap there.
4. **Prevalence is reported honestly.** PR-AUC with CI is the headline, followed
   by precision at fixed recall, recall at fixed precision, prevalence-matched
   alert budgets and analytic 25%/5%/1% PPV. Every precision figure carries its
   alert count and Wilson interval.
5. **The graph engine remains experimental.** Its rule score is evaluated alone
   and in ablations, and its wording is marked experimental/unproven for
   performance claims. No graph rule, threshold or weight was changed, and no
   graph decision is taken from the test window.
6. **The supervised baseline is an upper bound.** XGBoost sees the generated
   labels and is not a deployable comparator on unlabelled bank data.
7. **The cohort is still synthetic.** V3 reduces generator circularity; it does
   not create external validity. Public-dataset status is reported separately and
   is "not run" until the local files exist.
8. **The transformer remains experimental.** Its checkpoint is unverified and its
   output is not used in the fused score.
"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def _build_artifact_path(output: str | None, generator: str = "v3") -> Path:
    if output:
        return Path(output).resolve()
    filename = "phase2_2_artifact.json" if generator == "v3_1" else "phase2_1_artifact.json"
    return (ROOT / "docs" / "evaluation" / filename).resolve()


def run_evaluation(
    *,
    accounts: int,
    mules: int,
    seed: int,
    bootstrap_iterations: int,
    paired_iterations: int,
    output_path: Path,
    report_path: Path | None = None,
    end_time: datetime | None = None,
    progress: bool = True,
    generator: str = "v3",
    holdout_archetype: str | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    # A frozen window end makes (seed, end_time) a complete dataset description.
    now = end_time or datetime.now(timezone.utc)
    split = build_time_split(
        seed=seed,
        accounts=accounts,
        mules=mules,
        now=now,
        generator=generator,
        holdout_archetype=holdout_archetype,
    )
    frames = split["frames"]
    truths = split["truths"]

    print("=" * 72)
    print(
        f"AEGIS PHASE {'2.2' if generator == 'v3_1' else '2.1'} EVALUATION "
        "(SYNTHETIC, NOT INDEPENDENT VALIDATION)"
    )
    print("=" * 72)
    print(
        f"Train: {len(truths['train'])} accounts / {len(frames['train'])} tx "
        f"(ends {split['windows']['train'].date()})"
    )
    print(
        f"Validation: {len(truths['validation'])} accounts / {len(frames['validation'])} tx "
        f"(ends {split['windows']['validation'].date()})"
    )
    print(
        f"Test: {len(truths['test'])} accounts / {len(frames['test'])} tx "
        f"(ends {split['windows']['test'].date()})"
    )

    # --- Train-only baseline fits -----------------------------------------
    print("\n[1/6] Fitting train-only baselines...")
    if_model, if_fit_ms = fit_isolation_forest(
        frames["train"], truths["train"], seed=seed
    )
    xgb_model, xgb_fit_ms = fit_xgboost(frames["train"], truths["train"], seed=seed)

    # --- Batch contexts and AEGIS scoring ---------------------------------
    print("[2/6] Building batch contexts and scoring validation/test with AEGIS...")
    orchestrator = pipeline_orchestrator
    val_context = orchestrator.build_context(frames["validation"])
    test_context = orchestrator.build_context(frames["test"])
    val_aegis = evaluate_aegis_signals(
        frames["validation"],
        truths["validation"],
        orchestrator=orchestrator,
        context=val_context,
        progress=progress,
    )
    test_aegis = evaluate_aegis_signals(
        frames["test"],
        truths["test"],
        orchestrator=orchestrator,
        context=test_context,
        progress=progress,
    )

    # Strict out-of-time behavioural refit (in memory, no artifact writes).
    print("[3/6] Fitting evaluation-only behavioural refit on the train window...")
    refit_detector = BehavioralAnomalyDetector()
    refit_detector.fit_in_memory(frames["train"], dataset_name="phase2_1_train_window")
    val_refit_behavioral = {
        acc: refit_detector.assess_account(acc, val_context.clean_df).behavioral_score
        for acc in truths["validation"]
    }
    test_refit_behavioral = {
        acc: refit_detector.assess_account(acc, test_context.clean_df).behavioral_score
        for acc in truths["test"]
    }

    # --- Score maps --------------------------------------------------------
    val_signals = val_aegis["signals"]
    test_signals = test_aegis["signals"]

    def _signal_map(signals, key):
        return {acc: float(signals[acc][key]) for acc in signals}

    def _fusion_refit(signals, behavioral_scores):
        return {
            acc: round(
                0.25 * signals[acc]["temporal"]
                + 0.25 * float(behavioral_scores[acc])
                + 0.30 * signals[acc]["graph"]
                + 0.10 * signals[acc]["historical"]
                + 0.10 * signals[acc]["contextual"],
                2,
            )
            for acc in signals
        }

    def _fusion_minus(signals, removed: str):
        weights = {
            "temporal": 0.25,
            "behavioral": 0.25,
            "graph": 0.30,
            "historical": 0.10,
            "contextual": 0.10,
        }
        kept = {key: weight for key, weight in weights.items() if key != removed}
        denominator = sum(kept.values())
        return {
            acc: round(
                sum(weight * signals[acc][key] for key, weight in kept.items())
                / denominator,
                2,
            )
            for acc in signals
        }

    val_silo_pred, val_silo, val_silo_ms = evaluate_silo_baseline(
        frames["validation"], truths["validation"]
    )
    test_silo_pred, test_silo, test_silo_ms = evaluate_silo_baseline(
        frames["test"], truths["test"]
    )
    val_if_scores, val_if_ms = score_isolation_forest(
        if_model, frames["validation"], truths["validation"]
    )
    test_if_scores, test_if_ms = score_isolation_forest(
        if_model, frames["test"], truths["test"]
    )
    if xgb_model is not None:
        val_xgb_scores, val_xgb_ms = score_xgboost(
            xgb_model, frames["validation"], truths["validation"]
        )
        test_xgb_scores, test_xgb_ms = score_xgboost(
            xgb_model, frames["test"], truths["test"]
        )

    # --- Evaluate every method --------------------------------------------
    print("[4/6] Calibrating on validation and evaluating test once per method...")
    methods: dict[str, Any] = {}
    methods["Siloed Threshold"] = evaluate_method(
        "Siloed Threshold",
        val_scores=val_silo,
        test_scores=test_silo,
        val_truth=truths["validation"],
        test_truth=truths["test"],
        calibrate=False,
        fixed_threshold=1.0,
        description=(
            "Pre-registered single-dimension AML rule: max ticket >= 9,500 or "
            "total volume >= 18,000. Not calibrated; its original threshold is kept."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["Plain Isolation Forest"] = evaluate_method(
        "Plain Isolation Forest",
        val_scores=val_if_scores,
        test_scores=test_if_scores,
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description=(
            "Unsupervised behavioural Isolation Forest fitted on the train window "
            f"only ({if_fit_ms:.1f} ms fit, {test_if_ms:.4f} ms/account score)."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    if xgb_model is not None:
        methods["XGBoost"] = evaluate_method(
            "XGBoost",
            val_scores=val_xgb_scores,
            test_scores=test_xgb_scores,
            val_truth=truths["validation"],
            test_truth=truths["test"],
            description=(
                "Supervised gradient-boosted trees on behavioural features, fitted "
                f"on train-window labels only ({xgb_fit_ms:.1f} ms fit). Reference "
                "upper bound, not deployable on unlabelled bank data."
            ),
            bootstrap_iterations=bootstrap_iterations,
            seed=seed,
        )

    methods["AEGIS Temporal"] = evaluate_method(
        "AEGIS Temporal",
        val_scores=_signal_map(val_signals, "temporal"),
        test_scores=_signal_map(test_signals, "temporal"),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description="Temporal velocity, burst, pass-through and structuring rules alone.",
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Behavioral (deployed B4)"] = evaluate_method(
        "AEGIS Behavioral (deployed B4)",
        val_scores=_signal_map(val_signals, "behavioral"),
        test_scores=_signal_map(test_signals, "behavioral"),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description=(
            "Hash-verified Isolation Forest artifact from the B4 provenance run, "
            "scored unchanged. Its training window overlaps the test window in wall "
            "time; see the strict refit row for an out-of-time comparison."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Behavioral (train-window refit)"] = evaluate_method(
        "AEGIS Behavioral (train-window refit)",
        val_scores=val_refit_behavioral,
        test_scores=test_refit_behavioral,
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description=(
            "Evaluation-only Isolation Forest fitted in memory on the train window "
            "and never persisted. Strict out-of-time comparison."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Graph"] = evaluate_method(
        "AEGIS Graph",
        val_scores=_signal_map(val_signals, "graph"),
        test_scores=_signal_map(test_signals, "graph"),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description="Graph topology rules alone (fan-in, fan-out, conduit, cycle, shared device).",
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Threat Memory"] = evaluate_method(
        "AEGIS Threat Memory",
        val_scores=_signal_map(val_signals, "historical"),
        test_scores=_signal_map(test_signals, "historical"),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description="Threat-memory similarity score alone; synthetic seed records only.",
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Fusion (deployed, raw threshold 40)"] = evaluate_method(
        "AEGIS Fusion (deployed, raw threshold 40)",
        val_scores=_signal_map(val_signals, "fusion"),
        test_scores=_signal_map(test_signals, "fusion"),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        calibrate=False,
        fixed_threshold=LEGACY_FUSION_THRESHOLD,
        description=(
            "Deployed weighted fusion with the legacy hand-set composite threshold "
            "40/100. Kept as the before-calibration baseline."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Fusion (deployed, calibrated)"] = evaluate_method(
        "AEGIS Fusion (deployed, calibrated)",
        val_scores=_signal_map(val_signals, "fusion"),
        test_scores=_signal_map(test_signals, "fusion"),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description=(
            "Deployed weighted fusion, calibrated on validation, threshold selected "
            "on validation under the alert budget and cost matrix."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Fusion (train-window refit, calibrated)"] = evaluate_method(
        "AEGIS Fusion (train-window refit, calibrated)",
        val_scores=_fusion_refit(val_signals, val_refit_behavioral),
        test_scores=_fusion_refit(test_signals, test_refit_behavioral),
        val_truth=truths["validation"],
        test_truth=truths["test"],
        description=(
            "Same fusion formula with the evaluation-only train-window behavioural "
            "refit. Strict out-of-time diagnostic."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )

    ablations: dict[str, Any] = {}
    for removed in ("Graph", "Behavioral", "Temporal", "Threat Memory"):
        key = (
            "graph"
            if removed == "Graph"
            else "behavioral"
            if removed == "Behavioral"
            else "temporal"
            if removed == "Temporal"
            else "historical"
        )
        label = f"AEGIS Fusion minus {removed} (diagnostic)"
        ablations[label] = evaluate_method(
            label,
            val_scores=_fusion_minus(val_signals, key),
            test_scores=_fusion_minus(test_signals, key),
            val_truth=truths["validation"],
            test_truth=truths["test"],
            description=(
                f"Renormalised weighted average without the {removed.lower()} signal. "
                "Diagnostic only; not the deployed formula."
            ),
            bootstrap_iterations=bootstrap_iterations,
            seed=seed,
        )

    # --- Held-out typology --------------------------------------------------
    unseen_accounts = set(split.get("unseen_accounts", {}).get("test", []))
    seen_mules = [
        account
        for account, is_mule in truths["test"].items()
        if is_mule and account not in unseen_accounts
    ]
    unseen_mules = [account for account in truths["test"] if account in unseen_accounts]
    heldout_methods: dict[str, Any] = {}
    for method_name, method_metrics in methods.items():
        predictions = method_metrics["test_predictions"]
        scores = method_metrics["test_scores"]
        seen_tp = sum(1 for account in seen_mules if predictions[account])
        unseen_tp = sum(1 for account in unseen_mules if predictions[account])
        heldout_methods[method_name] = {
            "seen_total": len(seen_mules),
            "seen_tp": seen_tp,
            "seen_recall": round(seen_tp / len(seen_mules), 6) if seen_mules else None,
            "unseen_total": len(unseen_mules),
            "unseen_tp": unseen_tp,
            "unseen_recall": round(unseen_tp / len(unseen_mules), 6)
            if unseen_mules
            else None,
            "seen_mean_score": round(
                float(np.mean([scores[account] for account in seen_mules])), 6
            )
            if seen_mules
            else None,
            "unseen_mean_score": round(
                float(np.mean([scores[account] for account in unseen_mules])), 6
            )
            if unseen_mules
            else None,
        }
    heldout_typology = {
        "unseen_archetype": split.get("unseen_archetype") or None,
        "unseen_accounts": sorted(unseen_accounts),
        "note": (
            "The held-out archetype appears only in the test window. These recalls "
            "are descriptive test-set measurements on each method's frozen queue."
        ),
        "methods": heldout_methods,
    }

    # --- Paired comparisons ------------------------------------------------
    print("[5/6] Paired bootstrap and McNemar comparisons...")
    primary_name = "AEGIS Fusion (deployed, calibrated)"
    primary = methods[primary_name]
    paired: list[dict[str, Any]] = []
    for other_name in (
        "AEGIS Fusion (deployed, raw threshold 40)",
        "AEGIS Fusion (train-window refit, calibrated)",
        "Plain Isolation Forest",
        "XGBoost",
        "AEGIS Graph",
    ):
        if other_name not in methods:
            continue
        other = methods[other_name]
        ap = paired_bootstrap_difference(
            truths["test"],
            primary["test_scores"],
            other["test_scores"],
            metric="AP",
            iterations=paired_iterations,
            seed=seed,
        )
        recall = paired_recall_difference(
            truths["test"],
            primary["test_predictions"],
            other["test_predictions"],
            iterations=paired_iterations,
            seed=seed,
        )
        matched_k = int(primary["selected_k_test"])
        recall_a = recall_at_k(truths["test"], primary["test_scores"], matched_k)
        recall_b = recall_at_k(truths["test"], other["test_scores"], matched_k)
        mcnemar = mcnemar_test(
            truths["test"],
            primary["test_predictions"],
            other["test_predictions"],
        )
        paired.append(
            {
                "a": primary_name,
                "b": other_name,
                "ap": ap,
                "recall_at_own_operating_point": recall,
                "recall_at_matched_budget": {
                    "k": matched_k,
                    "a": round(float(recall_a), 6),
                    "b": round(float(recall_b), 6),
                    "difference": round(float(recall_a - recall_b), 6),
                    "note": "Descriptive point estimate at the same alert volume; no interval.",
                },
                "mcnemar": mcnemar,
            }
        )

    # Best single signal chosen on validation AP, never on test.
    single_signal_names = [
        "Plain Isolation Forest",
        "XGBoost",
        "AEGIS Temporal",
        "AEGIS Behavioral (deployed B4)",
        "AEGIS Behavioral (train-window refit)",
        "AEGIS Graph",
        "AEGIS Threat Memory",
    ]
    available_singles = [name for name in single_signal_names if name in methods]
    best_single_name = max(
        available_singles,
        key=lambda name: (
            methods[name]["validation"]["AP"]
            if methods[name]["validation"]["AP"] is not None
            else -1.0
        ),
    )
    best_validation_ap = methods[best_single_name]["validation"]["AP"]
    tied_on_validation = [
        name
        for name in available_singles
        if methods[name]["validation"]["AP"] is not None
        and best_validation_ap is not None
        and abs(methods[name]["validation"]["AP"] - best_validation_ap) <= 1e-9
    ]
    best_single = {
        "name": best_single_name,
        "selection_metric": "validation AP",
        "validation_ap": best_validation_ap,
        "test_ap": methods[best_single_name]["AP"],
        "tied_on_validation_ap": tied_on_validation,
    }

    # --- Latency and protocol metadata ------------------------------------
    stage_stats = {
        name: summary_stats(test_aegis["stage_latencies"][name])
        for name in ORCHESTRATOR_STAGES
    }
    context_timings = {
        "validation": {
            "preprocessing_ms": val_context.preprocessing_ms,
            "graph_build_ms": val_context.graph_build_ms,
            "verification_index_ms": val_context.verification_index_ms,
            "account_count": val_context.account_count,
        },
        "test": {
            "preprocessing_ms": test_context.preprocessing_ms,
            "graph_build_ms": test_context.graph_build_ms,
            "verification_index_ms": test_context.verification_index_ms,
            "account_count": test_context.account_count,
        },
    }

    dataset_label = {
        "v2": "SYNTHETIC_DETECTOR_ALIGNED_V2",
        "v3": DATASET_LABEL,
        "v3_1": "SYNTHETIC_BEHAVIOUR_DEFINED_V3_1",
    }.get(generator, DATASET_LABEL)
    protocol = {
        "dataset_label": dataset_label,
        "evaluation_version": "2.2" if generator == "v3_1" else EVALUATION_VERSION,
        "generator": split.get("generator", "v2"),
        "holdout_archetype": holdout_archetype,
        "unseen_archetype": split.get("unseen_archetype") or None,
        "unseen_test_accounts": len(split.get("unseen_accounts", {}).get("test", [])),
        "split_type": "three chronological windows with disjoint account namespaces",
        "accounts": accounts,
        "mules": mules,
        "legit": accounts - mules,
        "test_mules": int(sum(1 for value in truths["test"].values() if value)),
        "test_base_rate": int(sum(1 for value in truths["test"].values() if value)) / max(1, len(truths["test"])),
        "seed": seed,
        "end_time": now.isoformat(),
        "bootstrap_seed": seed,
        "bootstrap_iterations": bootstrap_iterations,
        "paired_bootstrap_iterations": paired_iterations,
        "operating_prevalence": OPERATING_PREVALENCE,
        "alert_budget": ALERT_BUDGET,
        "cost_fp": COST_FP,
        "cost_fn": COST_FN,
        "train_start": frames["train"]["timestamp"].min().isoformat(),
        "train_end": frames["train"]["timestamp"].max().isoformat(),
        "validation_start": frames["validation"]["timestamp"].min().isoformat(),
        "validation_end": frames["validation"]["timestamp"].max().isoformat(),
        "test_start": frames["test"]["timestamp"].min().isoformat(),
        "test_end": frames["test"]["timestamp"].max().isoformat(),
        "train_transactions": len(frames["train"]),
        "validation_transactions": len(frames["validation"]),
        "test_transactions": len(frames["test"]),
    }

    circularity = [
        "V3 archetypes are behaviour-defined and one archetype is held out, but the cohort is still synthetic. No independent labelled bank dataset has been used.",
        "The held-out archetype was fixed by the generator before any model was fitted, yet only one archetype is unseen; other archetypes share generator conventions.",
        "The supervised XGBoost baseline is fitted on the generated labels and is an upper-bound reference, not a deployable comparator on unlabelled bank data.",
        "Legitimate merchant, payroll, shared-device and fan-out structures are deliberately present, so a naive topology rule can flag them. That is the point of V3; the graph result is experimental and no rule or weight was changed.",
        "The deployed B4 behavioural artifact was created before this run but its synthetic training window overlaps the test window in wall time. The train-window refit row is the strict out-of-time diagnostic.",
        "Threat-memory matches come from synthetic seed records. A similarity match is not evidence of a real prior case.",
        "The transformer checkpoint remains unverified and its output is excluded from the fused score.",
        "Prevalence-adjusted PPV/AP at 5% and 1% are analytic extrapolations from measured TPR/FPR; they are not a re-labelled test set.",
        "Public datasets are not part of this synthetic run. `scripts/evaluate_public.py` reports each dataset as 'not run' until the documented local files exist.",
    ]

    provenance = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "git": _git_info(),
        "data_sha256": _split_hash(frames),
        "machine": machine_spec(),
        "runtime_seconds": round(time.monotonic() - started, 2),
        "artifact_path": str(output_path),
    }

    results = {
        "protocol": protocol,
        "provenance": provenance,
        "methods": methods,
        "ablations": ablations,
        "paired_comparisons": paired,
        "heldout_typology": heldout_typology,
        "best_single_signal": best_single,
        "primary_method": primary_name,
        "latency": summary_stats(test_aegis["latencies"]),
        "stage_stats": stage_stats,
        "context_timings": context_timings,
        "circularity": circularity,
        "artifact_path": str(output_path),
    }

    # --- Console summary ---------------------------------------------------
    print("\n" + "=" * 72)
    print("TEST RESULTS (cohort prevalence)")
    print("=" * 72)
    header = f"{'Method':<44} {'AP':>7} {'P':>8} {'R':>8} {'FPR':>8} {'PPV@1%':>8}"
    print(header)
    print("-" * len(header))
    for name, metrics in methods.items():
        print(
            f"{name:<44} {_num(metrics['AP']):>7} {_pct(metrics['Precision']):>8} "
            f"{_pct(metrics['Recall']):>8} {_pct(metrics['FPR']):>8} "
            f"{_pct(metrics['prevalence']['1.00%']['ppv']):>8}"
        )
    print("\nPrimary:", primary_name)
    print("Paired comparisons:", len(paired))
    print("=" * 72)

    # --- Persist -----------------------------------------------------------
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(results, handle, indent=2, default=_json_default)
    print(f"Artifact written to: {output_path}")

    report = render_markdown(results)
    report_path = report_path or (ROOT / "docs" / "EVALUATION.md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    print(f"Report written to: {report_path}")
    return results


def _parse_end_time(value: str | None) -> datetime:
    if value is None:
        # Stable within a UTC day, and recorded in the artifact for exact replay.
        return datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=int, default=DEFAULT_ACCOUNTS)
    parser.add_argument("--mules", type=int, default=DEFAULT_MULES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--generator",
        type=str,
        default="v3",
        choices=["v2", "v3", "v3_1"],
        help="Synthetic generator. v3 is Phase 2.1; v3_1 is the Phase 2.2 tell-reduced generator.",
    )
    parser.add_argument(
        "--holdout-archetype",
        type=str,
        default=None,
        help="Generator v3_1 only: exclude this archetype from train/validation and force it into test.",
    )
    parser.add_argument("--bootstrap", type=int, default=DEFAULT_BOOTSTRAP)
    parser.add_argument("--paired-bootstrap", type=int, default=2000)
    parser.add_argument(
        "--end-time",
        type=str,
        default=None,
        help=(
            "ISO-8601 end of the test window. Defaults to 00:00 UTC today so the "
            "cohort is stable for the day; pass the value from the artifact to "
            "reproduce it exactly."
        ),
    )
    parser.add_argument("--output", type=str, default=None)
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Small smoke run (120 accounts / 30 mules, 200 bootstrap iterations).",
    )
    args = parser.parse_args()

    if args.quick:
        args.accounts = 120
        args.mules = 30
        args.bootstrap = 200
        args.paired_bootstrap = 300

    results = run_evaluation(
        accounts=args.accounts,
        mules=args.mules,
        seed=args.seed,
        bootstrap_iterations=args.bootstrap,
        paired_iterations=args.paired_bootstrap,
        output_path=_build_artifact_path(args.output, args.generator),
        end_time=_parse_end_time(args.end_time),
        generator=args.generator,
        holdout_archetype=args.holdout_archetype,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
