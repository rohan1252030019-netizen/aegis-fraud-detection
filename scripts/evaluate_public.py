"""Phase 2.1e: local public-dataset loaders and out-of-time evaluation.

Design rules
------------
* No downloads. Every loader reads a file the operator placed under ``data/``.
  A missing file is reported as ``not run``; it is never replaced by synthetic
  data and never silently skipped in the report.
* The split is chronological (60% / 20% / 20% of transactions by timestamp).
  Public account ids persist across time, so these splits are *not* account
  disjoint. That is a known limitation and is printed with every result.
* Baselines are fitted on the train window only. Calibrators and the top-k
  operating point are fitted on validation only. Test is scored once.
* Every engine is evaluated alone and the fusion is evaluated separately. For
  IBM AML the graph engine is called out explicitly because the dataset contains
  laundering topologies.
* Metrics and confidence intervals come from ``ml.evaluation``; this script
  contains no metric implementation of its own.

Leak warnings carried from ``docs/research/02_DATASETS_AND_EVALUATION.md``:
* IBM AML: post-cutoff transactions are all laundering, and the timestamp column
  must drive the split or the test window is trivially separable.
* PaySim: balance columns are leak-prone. They are dropped and never used.
* Elliptic: classes are node-level and many nodes are unknown; unknown nodes are
  excluded from scoring but kept as graph context. The licence is
  non-commercial/no-derivatives.

Run:
    python scripts/evaluate_public.py
    python scripts/evaluate_public.py --max-accounts 500 --max-rows 200000
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.behavioral.detector import BehavioralAnomalyDetector  # noqa: E402
from ml.evaluation.metrics import average_precision  # noqa: E402
from evaluate_pipeline import (  # noqa: E402
    evaluate_aegis_signals,
    evaluate_method,
    fit_isolation_forest,
    fit_xgboost,
    pipeline_orchestrator,
    score_isolation_forest,
    score_xgboost,
)


DATA_DIR = ROOT / "data"
OUTPUT_JSON = ROOT / "docs" / "evaluation" / "public_datasets.json"
OUTPUT_MD = ROOT / "docs" / "evaluation" / "PUBLIC_DATASETS.md"
DEFAULT_SEED = 20260201
PREVALENCES = (0.25, 0.05, 0.01)

DATASETS: dict[str, dict[str, Any]] = {
    "ibm_aml_hi_small": {
        "family": "ibm_aml",
        "dataset_category": "SIMULATED_FINANCIAL",
        "prediction_unit": "account",
        "files": ("HI-Small_Trans.csv",),
        "source": "https://github.com/IBM/AML-Data",
        "licence": "Community Data License Agreement - Sharing - Version 1.0 (CDLA-Sharing-1.0)",
        "licence_url": "https://cdla.dev/sharing-1-0/",
        "notes": "Simulated bank transactions with AML laundering subgraphs; account truth is participation in a laundering row in the same window.",
        "graph_featured": True,
    },
    "ibm_aml_hi_medium": {
        "family": "ibm_aml",
        "dataset_category": "SIMULATED_FINANCIAL",
        "prediction_unit": "account",
        "files": ("HI-Medium_Trans.csv",),
        "source": "https://github.com/IBM/AML-Data",
        "licence": "Community Data License Agreement - Sharing - Version 1.0 (CDLA-Sharing-1.0)",
        "licence_url": "https://cdla.dev/sharing-1-0/",
        "notes": "Simulated bank transactions with AML laundering subgraphs; account truth is participation in a laundering row in the same window.",
        "graph_featured": True,
    },
    "ibm_aml_li_small": {
        "family": "ibm_aml",
        "dataset_category": "SIMULATED_FINANCIAL",
        "prediction_unit": "account",
        "files": ("LI-Small_Trans.csv",),
        "source": "https://github.com/IBM/AML-Data",
        "licence": "Community Data License Agreement - Sharing - Version 1.0 (CDLA-Sharing-1.0)",
        "licence_url": "https://cdla.dev/sharing-1-0/",
        "notes": "Simulated bank transactions with AML laundering subgraphs; account truth is participation in a laundering row in the same window.",
        "graph_featured": True,
    },
    "ibm_aml_li_medium": {
        "family": "ibm_aml",
        "dataset_category": "SIMULATED_FINANCIAL",
        "prediction_unit": "account",
        "files": ("LI-Medium_Trans.csv",),
        "source": "https://github.com/IBM/AML-Data",
        "licence": "Community Data License Agreement - Sharing - Version 1.0 (CDLA-Sharing-1.0)",
        "licence_url": "https://cdla.dev/sharing-1-0/",
        "notes": "Simulated bank transactions with AML laundering subgraphs; account truth is participation in a laundering row in the same window.",
        "graph_featured": True,
    },
    "paysim": {
        "family": "paysim",
        "dataset_category": "SIMULATED_FINANCIAL",
        "prediction_unit": "account",
        "files": ("PS_20174392719_1491204439457_log.csv",),
        "source": "https://www.kaggle.com/datasets/ealaxi/paysim1",
        "licence": "CC BY-SA 4.0",
        "licence_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "notes": "Simulated mobile money log. Balance columns are dropped. Account truth is the sending account of a fraud row in the same window.",
        "graph_featured": False,
    },
    "elliptic": {
        "family": "elliptic",
        "dataset_category": "BLOCKCHAIN_GRAPH",
        "prediction_unit": "transaction_node",
        "files": (
            "elliptic_txs_features.csv",
            "elliptic_txs_classes.csv",
            "elliptic_txs_edgelist.csv",
        ),
        "source": "https://www.kaggle.com/datasets/ellipticco/elliptic-data-set",
        "licence": "Attribution-NonCommercial-NoDerivatives 4.0 International (CC BY-NC-ND 4.0)",
        "licence_url": "https://creativecommons.org/licenses/by-nc-nd/4.0/",
        "notes": (
            "Blockchain illicit-activity graph. Nodes are Bitcoin transactions; edges are flows. "
            "Unknown-class nodes stay in the graph but are not scored. Licence is "
            "non-commercial/no-derivatives: needs compliance/legal review before any "
            "product use."
        ),
        "graph_featured": False,
    },
    "ieee_cis": {
        "family": "ieee_cis",
        "dataset_category": "GENUINE_TRANSACTIONS",
        "prediction_unit": "transaction",
        "files": ("train_transaction.csv",),
        "source": "https://www.kaggle.com/c/ieee-fraud-detection",
        "licence": "IEEE-CIS Competition Rules / Vesta Corporation",
        "licence_url": "https://www.kaggle.com/c/ieee-fraud-detection/rules",
        "notes": "Genuine e-commerce card transactions (transaction-level task; card1+addr1 card proxy, ProductCD receiver, TransactionDT chronological split).",
        "graph_featured": False,
    },
    "creditcard_fraud": {
        "family": "creditcard",
        "dataset_category": "GENUINE_TRANSACTIONS",
        "prediction_unit": "transaction",
        "files": ("creditcard.csv",),
        "source": "https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud",
        "licence": "Open Database License (ODbL) v1.0",
        "licence_url": "https://opendatacommons.org/licenses/odbl/1-0/",
        "notes": "Genuine European cardholder transactions (transaction-level task without account IDs; preserves V1-V28 PCA features; Time drives chronological split).",
        "graph_featured": False,
    },
}


# ---------------------------------------------------------------------------
# Provenance and file status
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_status(files: tuple[str, ...]) -> dict[str, Any]:
    rows = []
    for name in files:
        path = DATA_DIR / name
        rows.append(
            {
                "filename": name,
                "path": str(path),
                "present": path.exists(),
                "sha256": sha256_file(path) if path.exists() else None,
                "bytes": path.stat().st_size if path.exists() else None,
            }
        )
    return {
        "files": rows,
        "present": all(row["present"] for row in rows),
        "missing": [row["filename"] for row in rows if not row["present"]],
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(column).strip() for column in df.columns]
    return df


def _read_csv_bounded(
    path: Path,
    *,
    max_rows: int | None = None,
    seed: int = DEFAULT_SEED,
    chunksize: int = 50_000,
) -> pd.DataFrame:
    """Memory-safe CSV reader supporting bounded chunked streaming for large files."""
    if max_rows is None:
        return _normalise_columns(pd.read_csv(path))

    # Stream in chunks so multi-GB files do not exhaust 16 GB laptop RAM
    collected: list[pd.DataFrame] = []
    rows_seen = 0
    for chunk in pd.read_csv(path, chunksize=chunksize):
        chunk = _normalise_columns(chunk)
        collected.append(chunk)
        rows_seen += len(chunk)
        # Keep a chronological prefix window if max_rows is reached
        if rows_seen >= max_rows:
            break
    if not collected:
        return pd.DataFrame()
    combined = pd.concat(collected, ignore_index=True)
    if len(combined) > max_rows:
        combined = combined.iloc[:max_rows].copy()
    return combined


def _column(df: pd.DataFrame, *names: str) -> str:
    lowered = {str(column).strip().lower(): str(column) for column in df.columns}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    raise KeyError(f"none of {names} present in columns {list(df.columns)}")


def time_split(
    df: pd.DataFrame,
    *,
    train_fraction: float = 0.60,
    validation_fraction: float = 0.20,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Chronological transaction split. Account ids may repeat across windows."""
    if df.empty:
        raise ValueError("cannot split an empty frame")
    ordered = df.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    n = len(ordered)
    if n < 3:
        raise ValueError("need at least three transactions for a time split")
    train_end = max(1, int(math.floor(n * train_fraction)) - 1)
    validation_end = max(train_end + 1, int(math.floor(n * (train_fraction + validation_fraction))) - 1)
    train = ordered.iloc[: train_end + 1].copy()
    validation = ordered.iloc[train_end + 1 : validation_end + 1].copy()
    test = ordered.iloc[validation_end + 1 :].copy()
    if train.empty or validation.empty or test.empty:
        raise ValueError("time split produced an empty window")
    return train, validation, test


def limit_truth(
    truth: Mapping[str, bool],
    *,
    max_accounts: int | None,
    seed: int,
) -> dict[str, bool]:
    """Deterministically cap scored accounts while preserving both classes."""
    if max_accounts is None or len(truth) <= max_accounts:
        return dict(truth)
    rng = np.random.default_rng(seed)
    positives = sorted(account for account, value in truth.items() if value)
    negatives = sorted(account for account, value in truth.items() if not value)
    keep_positives = positives[: max(1, max_accounts // 4)]
    remaining = max_accounts - len(keep_positives)
    chosen_negatives = (
        rng.choice(negatives, size=min(remaining, len(negatives)), replace=False).tolist()
        if negatives
        else []
    )
    keep = set(keep_positives).union(chosen_negatives)
    return {account: truth[account] for account in sorted(keep)}


def _safe_ap(truth: Mapping[str, bool], scores: Mapping[str, float]) -> float | None:
    if not truth or len(set(truth.values())) < 2:
        return None
    return round(float(average_precision(truth, scores)), 6)


def _signal_map(signals: Mapping[str, Mapping[str, Any]], key: str) -> dict[str, float]:
    return {account: float(signals[account][key]) for account in signals}


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------
def load_ibm_aml(path: Path, *, max_rows: int | None = None, seed: int = DEFAULT_SEED) -> pd.DataFrame:
    """Load IBM AML transaction rows into the AEGIS transaction schema.

    The file schema is documented as Timestamp, From Bank, Account, To Bank,
    Account.1, Amount Received, Receiving Currency, Amount Paid, Payment
    Currency, Payment Format, Is Laundering. Column lookup is case-insensitive.
    """
    df = _read_csv_bounded(path, max_rows=max_rows, seed=seed)
    timestamp_col = _column(df, "Timestamp", "Time", "Date")
    from_bank = _column(df, "From Bank")
    from_account = _column(df, "Account")
    to_bank = _column(df, "To Bank")
    to_account = _column(df, "Account.1")
    amount_col = _column(df, "Amount Paid", "Amount Received")
    label_col = _column(df, "Is Laundering")

    timestamps = pd.to_datetime(df[timestamp_col], errors="coerce", utc=True)
    if timestamps.isna().all():
        # Some copies provide epoch seconds in a separate Time column.
        timestamps = pd.to_datetime(
            pd.to_numeric(df[timestamp_col], errors="coerce"), unit="s", utc=True
        )
    frame = pd.DataFrame(
        {
            "transaction_id": [f"IBM_{index}" for index in range(len(df))],
            "sender_account_id": df[from_bank].astype(str) + ":" + df[from_account].astype(str),
            "receiver_account_id": df[to_bank].astype(str) + ":" + df[to_account].astype(str),
            "amount": pd.to_numeric(df[amount_col], errors="coerce"),
            "timestamp": timestamps,
            "device_id": "",
            "is_laundering": pd.to_numeric(df[label_col], errors="coerce").fillna(0).astype(int),
        }
    )
    frame = frame.dropna(subset=["amount", "timestamp"])
    frame = frame[frame["amount"] >= 0.0]
    frame = frame.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"IBM AML loader produced no rows from {path.name}")
    return frame


def truth_ibm_aml(window: pd.DataFrame) -> dict[str, bool]:
    """Account is positive if it participates in a laundering row in this window."""
    positives: set[str] = set()
    laundering = window[window["is_laundering"] == 1]
    positives.update(laundering["sender_account_id"].astype(str))
    positives.update(laundering["receiver_account_id"].astype(str))
    accounts = set(window["sender_account_id"].astype(str)).union(
        window["receiver_account_id"].astype(str)
    )
    return {account: account in positives for account in sorted(accounts)}


def load_paysim(path: Path, *, max_rows: int | None = None, seed: int = DEFAULT_SEED) -> pd.DataFrame:
    """Load PaySim. Balance columns are dropped and never used."""
    df = _read_csv_bounded(path, max_rows=max_rows, seed=seed)
    required = {
        "step": _column(df, "step"),
        "type": _column(df, "type"),
        "amount": _column(df, "amount"),
        "nameOrig": _column(df, "nameOrig"),
        "nameDest": _column(df, "nameDest"),
        "isFraud": _column(df, "isFraud"),
    }
    base = pd.Timestamp("2023-01-01", tz="UTC")
    frame = pd.DataFrame(
        {
            "transaction_id": [f"PAYSIM_{index}" for index in range(len(df))],
            "sender_account_id": df[required["nameOrig"]].astype(str),
            "receiver_account_id": df[required["nameDest"]].astype(str),
            "amount": pd.to_numeric(df[required["amount"]], errors="coerce"),
            "timestamp": base
            + pd.to_timedelta(pd.to_numeric(df[required["step"]], errors="coerce"), unit="h"),
            "device_id": "",
            "transaction_type": df[required["type"]].astype(str),
            "is_fraud": pd.to_numeric(df[required["isFraud"]], errors="coerce").fillna(0).astype(int),
        }
    )
    frame = frame.dropna(subset=["amount", "timestamp"])
    frame = frame[frame["amount"] >= 0.0]
    frame = frame.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"PaySim loader produced no rows from {path.name}")
    return frame


def truth_paysim(window: pd.DataFrame) -> dict[str, bool]:
    """PaySim fraud is committed by nameOrig; do not label the receiving merchant."""
    positives = set(window.loc[window["is_fraud"] == 1, "sender_account_id"].astype(str))
    accounts = set(window["sender_account_id"].astype(str)).union(
        window["receiver_account_id"].astype(str)
    )
    return {account: account in positives for account in sorted(accounts)}


def load_ieee_cis(path: Path, *, max_rows: int | None = None, seed: int = DEFAULT_SEED) -> pd.DataFrame:
    """Load IEEE-CIS fraud detection transactions into AEGIS schema (transaction-level task)."""
    df = _read_csv_bounded(path, max_rows=max_rows, seed=seed)
    required = {
        "tx_id": _column(df, "TransactionID"),
        "is_fraud": _column(df, "isFraud"),
        "time": _column(df, "TransactionDT"),
        "amount": _column(df, "TransactionAmt"),
        "card": _column(df, "card1"),
    }
    lowered_cols = {c.lower(): c for c in df.columns}
    product_col = lowered_cols.get("productcd")
    email_col = lowered_cols.get("p_emaildomain")
    receiver_series = (
        df[product_col].astype(str) + "_" + df[email_col].fillna("unknown").astype(str)
        if product_col and email_col
        else (df[product_col].astype(str) if product_col else pd.Series(["MERCHANT_ONLINE"] * len(df)))
    )
    base = pd.Timestamp("2023-01-01", tz="UTC")
    frame = pd.DataFrame(
        {
            "transaction_id": df[required["tx_id"]].astype(str),
            # Preserve transaction-level identity so distinct cards sharing card1 BIN are never merged
            "sender_account_id": "TX_" + df[required["tx_id"]].astype(str),
            "receiver_account_id": receiver_series,
            "card1_bin": df[required["card"]].astype(str),
            "amount": pd.to_numeric(df[required["amount"]], errors="coerce"),
            "timestamp": base + pd.to_timedelta(pd.to_numeric(df[required["time"]], errors="coerce"), unit="s"),
            "device_id": "",
            "is_fraud": pd.to_numeric(df[required["is_fraud"]], errors="coerce").fillna(0).astype(int),
        }
    )
    frame = frame.dropna(subset=["amount", "timestamp"])
    frame = frame[frame["amount"] >= 0.0]
    frame = frame.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"IEEE-CIS loader produced no rows from {path.name}")
    return frame


def truth_ieee_cis(window: pd.DataFrame) -> dict[str, bool]:
    """Transaction-level truth map keyed by transaction sender entity (TX_<id>)."""
    return {
        str(row["sender_account_id"]): bool(int(row["is_fraud"]) == 1)
        for _, row in window.iterrows()
    }


def load_creditcard(path: Path, *, max_rows: int | None = None, seed: int = DEFAULT_SEED) -> pd.DataFrame:
    """Load ULB Credit Card fraud detection into AEGIS schema (transaction-level task).

    Preserves V1..V28 PCA columns when available and never synthesizes fake modulo account IDs.
    """
    df = _read_csv_bounded(path, max_rows=max_rows, seed=seed)
    time_col = _column(df, "Time")
    amount_col = _column(df, "Amount")
    class_col = _column(df, "Class")
    base = pd.Timestamp("2023-01-01", tz="UTC")
    tx_ids = [f"ULB_{idx}" for idx in range(len(df))]
    data: dict[str, Any] = {
        "transaction_id": tx_ids,
        "sender_account_id": tx_ids,
        "receiver_account_id": [f"UNLINKED_POS_{idx}" for idx in range(len(df))],
        "amount": pd.to_numeric(df[amount_col], errors="coerce"),
        "timestamp": base + pd.to_timedelta(pd.to_numeric(df[time_col], errors="coerce"), unit="s"),
        "device_id": "",
        "is_fraud": pd.to_numeric(df[class_col], errors="coerce").fillna(0).astype(int),
    }
    for v_idx in range(1, 29):
        v_col = f"V{v_idx}"
        if v_col in df.columns:
            data[v_col] = pd.to_numeric(df[v_col], errors="coerce").fillna(0.0)
    frame = pd.DataFrame(data)
    frame = frame.dropna(subset=["amount", "timestamp"])
    frame = frame[frame["amount"] >= 0.0]
    frame = frame.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"Credit Card Fraud loader produced no rows from {path.name}")
    return frame


def truth_creditcard(window: pd.DataFrame) -> dict[str, bool]:
    """Transaction-level truth map keyed by ULB_<idx>."""
    return {
        str(row["transaction_id"]): bool(int(row["is_fraud"]) == 1)
        for _, row in window.iterrows()
    }


def load_elliptic(
    features_path: Path,
    classes_path: Path,
    edges_path: Path,
    *,
    max_rows: int | None = None,
    seed: int = DEFAULT_SEED,
) -> tuple[pd.DataFrame, dict[str, bool]]:
    """Load the Elliptic transaction graph into the AEGIS edge schema.

    Elliptic has no amounts or wall-clock timestamps. Each node gets a synthetic
    amount of 1.0 and a timestamp derived from its time step (1-49). This is an
    adaptation, not the original task format; it is documented in the report.
    """
    features = _normalise_columns(pd.read_csv(features_path))
    classes = _normalise_columns(pd.read_csv(classes_path))
    edges = _normalise_columns(pd.read_csv(edges_path))
    tx_col = _column(features, "txId", "tx_id")
    step_col = _column(features, "Time step", "time_step", "time")
    class_tx = _column(classes, "txId", "tx_id")
    class_col = _column(classes, "class")
    edge_src = _column(edges, "txId1", "txId_1", "source")
    edge_dst = _column(edges, "txId2", "txId_2", "target")

    classes["_label"] = pd.to_numeric(classes[class_col], errors="coerce")
    known = classes[classes["_label"].isin([1, 2])].copy()
    known["_is_illicit"] = known["_label"] == 1
    label_map = dict(zip(known[class_tx].astype(str), known["_is_illicit"]))
    step_map = dict(
        zip(features[tx_col].astype(str), pd.to_numeric(features[step_col], errors="coerce"))
    )

    edges = edges[[edge_src, edge_dst]].copy()
    edges.columns = ["sender_account_id", "receiver_account_id"]
    edges["sender_account_id"] = edges["sender_account_id"].astype(str)
    edges["receiver_account_id"] = edges["receiver_account_id"].astype(str)
    if max_rows is not None and len(edges) > max_rows:
        edges = edges.sample(n=max_rows, random_state=seed)
    edges = edges.reset_index(drop=True)
    edges["transaction_id"] = [f"ELLIPTIC_{index}" for index in range(len(edges))]
    edges["amount"] = 1.0
    edges["device_id"] = ""
    base = pd.Timestamp("2016-01-01", tz="UTC")
    # Use the later endpoint's time step so the edge lands in the window where
    # the receiving node is observable.
    later_steps = [
        max(step_map.get(str(src), 1), step_map.get(str(dst), 1))
        for src, dst in zip(edges["sender_account_id"], edges["receiver_account_id"])
    ]
    edges["timestamp"] = base + pd.to_timedelta(later_steps, unit="D")
    edges["_src_label"] = edges["sender_account_id"].map(label_map)
    edges["_dst_label"] = edges["receiver_account_id"].map(label_map)
    edges = edges.dropna(subset=["timestamp"]).sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    if edges.empty:
        raise ValueError("Elliptic loader produced no edges")
    return edges, {str(key): bool(value) for key, value in label_map.items()}


def truth_elliptic(window: pd.DataFrame, label_map: Mapping[str, bool]) -> dict[str, bool]:
    """Known-class nodes in this window; unknown nodes stay as graph context."""
    accounts = set(window["sender_account_id"].astype(str)).union(
        window["receiver_account_id"].astype(str)
    )
    return {
        account: bool(label_map[account])
        for account in sorted(accounts)
        if account in label_map
    }


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------
def _evaluate_windows(
    *,
    dataset_name: str,
    family: str,
    train: pd.DataFrame,
    validation: pd.DataFrame,
    test: pd.DataFrame,
    train_truth: dict[str, bool],
    validation_truth: dict[str, bool],
    test_truth: dict[str, bool],
    seed: int,
    bootstrap_iterations: int,
    paired_iterations: int,
    max_accounts: int | None,
) -> dict[str, Any]:
    train_truth = limit_truth(train_truth, max_accounts=max_accounts, seed=seed)
    validation_truth = limit_truth(validation_truth, max_accounts=max_accounts, seed=seed + 1)
    test_truth = limit_truth(test_truth, max_accounts=max_accounts, seed=seed + 2)
    if not test_truth:
        raise ValueError("test window has no scorable accounts")
    if not validation_truth:
        raise ValueError("validation window has no scorable accounts")

    if_model, if_fit_ms = fit_isolation_forest(train, train_truth, seed=seed)
    xgb_model, xgb_fit_ms = fit_xgboost(train, train_truth, seed=seed)
    val_context = pipeline_orchestrator.build_context(validation)
    test_context = pipeline_orchestrator.build_context(test)
    val_aegis = evaluate_aegis_signals(
        validation, validation_truth, context=val_context, progress=False
    )
    test_aegis = evaluate_aegis_signals(
        test, test_truth, context=test_context, progress=False
    )

    refit = BehavioralAnomalyDetector()
    refit.fit_in_memory(train, dataset_name=f"public_{dataset_name}_train")
    val_refit = {
        account: refit.assess_account(account, val_context.clean_df).behavioral_score
        for account in validation_truth
    }
    test_refit = {
        account: refit.assess_account(account, test_context.clean_df).behavioral_score
        for account in test_truth
    }

    val_signals = val_aegis["signals"]
    test_signals = test_aegis["signals"]

    def _fusion_refit(signals, behavioral_scores):
        return {
            account: round(
                0.25 * signals[account]["temporal"]
                + 0.25 * float(behavioral_scores[account])
                + 0.30 * signals[account]["graph"]
                + 0.10 * signals[account]["historical"]
                + 0.10 * signals[account]["contextual"],
                2,
            )
            for account in signals
        }

    val_if, _ = score_isolation_forest(if_model, validation, validation_truth)
    test_if, _ = score_isolation_forest(if_model, test, test_truth)

    methods: dict[str, Any] = {}
    methods["Plain Isolation Forest"] = evaluate_method(
        "Plain Isolation Forest",
        val_scores=val_if,
        test_scores=test_if,
        val_truth=validation_truth,
        test_truth=test_truth,
        description=(
            "Unsupervised Isolation Forest on AEGIS behavioural features, fitted "
            f"on the train window only ({if_fit_ms:.1f} ms fit)."
        ),
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    if xgb_model is not None:
        val_xgb, _ = score_xgboost(xgb_model, validation, validation_truth)
        test_xgb, _ = score_xgboost(xgb_model, test, test_truth)
        methods["XGBoost"] = evaluate_method(
            "XGBoost",
            val_scores=val_xgb,
            test_scores=test_xgb,
            val_truth=validation_truth,
            test_truth=test_truth,
            description=(
                "Supervised upper bound on train-window labels; not deployable on "
                f"unlabelled bank data ({xgb_fit_ms:.1f} ms fit)."
            ),
            bootstrap_iterations=bootstrap_iterations,
            seed=seed,
        )

    for label, key, description in (
        ("AEGIS Temporal", "temporal", "Temporal rules alone."),
        ("AEGIS Behavioral (train-window refit)", "behavioral_refit", "Evaluation-only behavioural refit on the train window."),
        ("AEGIS Graph", "graph", "Graph topology rules alone (fan-in, fan-out, conduit, cycle, shared device)."),
        ("AEGIS Threat Memory", "historical", "Threat-memory similarity alone; synthetic seeds."),
    ):
        if key == "behavioral_refit":
            val_scores = val_refit
            test_scores = test_refit
        else:
            val_scores = _signal_map(val_signals, key)
            test_scores = _signal_map(test_signals, key)
        methods[label] = evaluate_method(
            label,
            val_scores=val_scores,
            test_scores=test_scores,
            val_truth=validation_truth,
            test_truth=test_truth,
            description=description,
            bootstrap_iterations=bootstrap_iterations,
            seed=seed,
        )

    methods["AEGIS Fusion (deployed, calibrated)"] = evaluate_method(
        "AEGIS Fusion (deployed, calibrated)",
        val_scores=_signal_map(val_signals, "fusion"),
        test_scores=_signal_map(test_signals, "fusion"),
        val_truth=validation_truth,
        test_truth=test_truth,
        description="Deployed weighted fusion, calibrated and thresholded on validation only.",
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )
    methods["AEGIS Fusion (train-window refit, calibrated)"] = evaluate_method(
        "AEGIS Fusion (train-window refit, calibrated)",
        val_scores=_fusion_refit(val_signals, val_refit),
        test_scores=_fusion_refit(test_signals, test_refit),
        val_truth=validation_truth,
        test_truth=test_truth,
        description="Same weighted fusion with the train-window behavioural refit.",
        bootstrap_iterations=bootstrap_iterations,
        seed=seed,
    )

    primary = "AEGIS Fusion (deployed, calibrated)"
    paired = []
    for other_name in ("Plain Isolation Forest", "XGBoost", "AEGIS Graph"):
        if other_name not in methods:
            continue
        from ml.evaluation.metrics import (
            mcnemar_test,
            paired_bootstrap_difference,
            paired_recall_difference,
        )

        other = methods[other_name]
        paired.append(
            {
                "a": primary,
                "b": other_name,
                "ap": paired_bootstrap_difference(
                    test_truth,
                    methods[primary]["test_scores"],
                    other["test_scores"],
                    metric="AP",
                    iterations=paired_iterations,
                    seed=seed,
                ),
                "recall_at_own_operating_point": paired_recall_difference(
                    test_truth,
                    methods[primary]["test_predictions"],
                    other["test_predictions"],
                    iterations=paired_iterations,
                    seed=seed,
                ),
                "mcnemar": mcnemar_test(
                    test_truth,
                    methods[primary]["test_predictions"],
                    other["test_predictions"],
                ),
            }
        )

    return {
        "dataset": dataset_name,
        "family": family,
        "status": "run",
        "protocol": {
            "split": "chronological 60/20/20 by transaction timestamp",
            "account_disjoint": False,
            "seed": seed,
            "bootstrap_iterations": bootstrap_iterations,
            "paired_bootstrap_iterations": paired_iterations,
            "train_transactions": len(train),
            "validation_transactions": len(validation),
            "test_transactions": len(test),
            "train_accounts": len(train_truth),
            "validation_accounts": len(validation_truth),
            "test_accounts": len(test_truth),
            "test_positives": int(sum(1 for value in test_truth.values() if value)),
            "test_base_rate": round(
                sum(1 for value in test_truth.values() if value) / max(1, len(test_truth)), 6
            ),
            "test_ap_upper_bound_note": (
                "Accounts repeat across windows; this is an out-of-time transaction "
                "split, not account-disjoint validation."
            ),
        },
        "methods": methods,
        "paired_comparisons": paired,
        "primary_method": primary,
    }


def _render_markdown(results: dict[str, Any]) -> str:
    lines = [
        "# Public-Dataset Evaluation (Phase 2.2)",
        "",
        "All datasets are read from local files under `data/`. Nothing is downloaded.",
        "A missing file is reported as **not run**; it is never replaced by synthetic data.",
        "Public splits are chronological transaction splits, not account-disjoint splits,",
        "because account ids persist across time in these datasets.",
        "",
        "Legal/regulatory use of any row below needs compliance/legal review. PaySim is",
        "CC BY-SA 4.0 (**SA**: share-alike); Elliptic is CC BY-NC-ND 4.0 (**NC + ND**:",
        "non-commercial, no derivatives); IBM AML data is CDLA-Sharing-1.0 (**SA**:",
        "data-sharing terms). Every row needs legal review before any commercial or",
        "bank-facing use. See `data/README.md` for the exact file list and caution flags.",
        "",
    ]
    for name, entry in results.items():
        lines.append(f"## `{name}`")
        lines.append("")
        status = entry["status"]
        lines.append(f"**Status:** `{status}`")
        if status != "run":
            lines.append("")
            lines.append(f"**Reason:** {entry.get('reason', 'not run')}")
            if entry.get("missing"):
                lines.append("")
                lines.append("Missing files: " + ", ".join(f"`{item}`" for item in entry["missing"]))
            lines.append("")
            continue
        protocol = entry["protocol"]
        lines.append("")
        lines.append(
            f"Transactions train/validation/test: {protocol['train_transactions']} / "
            f"{protocol['validation_transactions']} / {protocol['test_transactions']}. "
            f"Test accounts: {protocol['test_accounts']} "
            f"({protocol['test_positives']} positive, {protocol['test_base_rate']:.2%})."
        )
        lines.append("")
        lines.append("| Method | PR-AUC (95% CI) | P@R50 (alerts; Wilson) | R@P90 (alerts; Wilson) | PPV@1% | Alerts |")
        lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
        for method_name, metrics in entry["methods"].items():
            p50 = metrics["precision_at_recall"].get("50%", {})
            r90 = metrics["recall_at_precision"].get("90%", {})
            ap_ci = metrics["ci"].get("AP") or (None, None)
            ap = "n/a" if metrics["AP"] is None else f"{metrics['AP']:.4f}"
            if ap_ci[0] is None or ap_ci[1] is None:
                ap_cell = ap
            else:
                ap_cell = f"{ap} [{ap_ci[0]:.4f}, {ap_ci[1]:.4f}]"
            lines.append(
                f"| **{method_name}** | {ap_cell} | "
                f"{_fmt_point(p50, 'precision')} | {_fmt_point(r90, 'recall')} | "
                f"{_fmt_pct(metrics['prevalence']['1.00%']['ppv'])} | {metrics['Alerts']} |"
            )
        if entry.get("graph_featured"):
            graph = entry["methods"].get("AEGIS Graph")
            if graph:
                lines.append("")
                lines.append(
                    "Graph alone (required for IBM AML): PR-AUC "
                    f"{graph['AP']:.4f}, recall {_fmt_pct(graph['Recall'])}, "
                    f"precision {_fmt_pct(graph['Precision'])} at {graph['Alerts']} alerts "
                    f"(Wilson {_fmt_ci(graph.get('precision_wilson_95'))})."
                )
        lines.append("")
    return "\n".join(lines)


def _fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.2f}%"


def _fmt_ci(interval) -> str:
    if not interval or interval[0] is None or interval[1] is None:
        return "n/a"
    return f"{interval[0] * 100:.1f}%-{interval[1] * 100:.1f}%"


def _fmt_point(entry: Mapping[str, Any], kind: str) -> str:
    value = entry.get(kind)
    if value is None:
        return "n/a"
    return f"{value * 100:.2f}% (n={entry.get('alerts', 0)}; {_fmt_ci(entry.get(f'{kind}_wilson_95'))})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--bootstrap", type=int, default=500)
    parser.add_argument("--paired-bootstrap", type=int, default=500)
    parser.add_argument("--max-accounts", type=int, default=1000)
    parser.add_argument("--max-rows", type=int, default=None)
    parser.add_argument("--output", type=str, default=str(OUTPUT_JSON))
    parser.add_argument("--report", type=str, default=str(OUTPUT_MD))
    args = parser.parse_args()

    results: dict[str, Any] = {}
    for name, spec in DATASETS.items():
        status = file_status(spec["files"])
        base = {
            "dataset_category": spec["dataset_category"],
            "prediction_unit": spec["prediction_unit"],
            "source": spec["source"],
            "licence": spec["licence"],
            "licence_url": spec["licence_url"],
            "notes": spec["notes"],
            "graph_featured": spec["graph_featured"],
            **status,
        }
        if not status["present"]:
            results[name] = {
                **base,
                "status": "not run",
                "reason": (
                    "Expected local file(s) are absent. No download was attempted and "
                    "no result is claimed."
                ),
            }
            print(f"[not run] {name}: missing {', '.join(status['missing'])}")
            continue

        try:
            family = spec["family"]
            if family == "ibm_aml":
                frame = load_ibm_aml(
                    DATA_DIR / spec["files"][0], max_rows=args.max_rows, seed=args.seed
                )
                train, validation, test = time_split(frame)
                train_truth = truth_ibm_aml(train)
                validation_truth = truth_ibm_aml(validation)
                test_truth = truth_ibm_aml(test)
                if args.max_rows:
                    base["sampled_rows"] = args.max_rows
            elif family == "paysim":
                frame = load_paysim(
                    DATA_DIR / spec["files"][0], max_rows=args.max_rows, seed=args.seed
                )
                train, validation, test = time_split(frame)
                train_truth = truth_paysim(train)
                validation_truth = truth_paysim(validation)
                test_truth = truth_paysim(test)
                if args.max_rows:
                    base["sampled_rows"] = args.max_rows
            elif family == "ieee_cis":
                frame = load_ieee_cis(
                    DATA_DIR / spec["files"][0], max_rows=args.max_rows, seed=args.seed
                )
                train, validation, test = time_split(frame)
                train_truth = truth_ieee_cis(train)
                validation_truth = truth_ieee_cis(validation)
                test_truth = truth_ieee_cis(test)
                if args.max_rows:
                    base["sampled_rows"] = args.max_rows
            elif family == "creditcard":
                frame = load_creditcard(
                    DATA_DIR / spec["files"][0], max_rows=args.max_rows, seed=args.seed
                )
                train, validation, test = time_split(frame)
                train_truth = truth_creditcard(train)
                validation_truth = truth_creditcard(validation)
                test_truth = truth_creditcard(test)
                if args.max_rows:
                    base["sampled_rows"] = args.max_rows
            else:
                features = DATA_DIR / spec["files"][0]
                classes = DATA_DIR / spec["files"][1]
                edges = DATA_DIR / spec["files"][2]
                frame, label_map = load_elliptic(
                    features, classes, edges, max_rows=args.max_rows, seed=args.seed
                )
                train, validation, test = time_split(frame)
                train_truth = truth_elliptic(train, label_map)
                validation_truth = truth_elliptic(validation, label_map)
                test_truth = truth_elliptic(test, label_map)
                if args.max_rows:
                    base["sampled_rows"] = args.max_rows

            print(f"[run] {name}: scoring...")
            evaluated = _evaluate_windows(
                dataset_name=name,
                family=family,
                train=train,
                validation=validation,
                test=test,
                train_truth=train_truth,
                validation_truth=validation_truth,
                test_truth=test_truth,
                seed=args.seed,
                bootstrap_iterations=args.bootstrap,
                paired_iterations=args.paired_bootstrap,
                max_accounts=args.max_accounts,
            )
            results[name] = {**base, **evaluated}
        except Exception as exc:  # keep one bad dataset from hiding the others
            results[name] = {
                **base,
                "status": "not run",
                "reason": f"loader/evaluation failed ({type(exc).__name__}: {exc})",
            }
            print(f"[not run] {name}: {type(exc).__name__}: {exc}")

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(results, indent=2, default=str), encoding="utf-8"
    )
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_render_markdown(results), encoding="utf-8")
    print(f"Wrote {output_path}")
    print(f"Wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
