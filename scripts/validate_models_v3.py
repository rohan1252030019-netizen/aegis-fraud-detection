"""Independent final validation of the v3 public-dataset model artifacts.

What this script does (all evidence is written to JSON, no data is modified):
1. Loads every persisted tabular model bundle from ``models/<dataset>/*.joblib``.
2. Re-scores the held-out ``cache/<dataset>/replay_test.parquet`` window from
   scratch with the artifact's own preprocessor/calibrator and recomputes
   PR-AUC, ROC-AUC, recall@1%FPR, precision@1000, F1/precision/recall at the
   stored threshold, Brier score and ECE with scikit-learn / ``ml.evaluation``.
3. Compares the recomputed values against ``reports/<dataset>_metrics.json``
   and the metrics embedded in the artifact (test/metric stamp).
4. Runs a leakage check on the stored feature list (labels, row ids, replay ids
   and post-hoc balance columns must not be model inputs).
5. Runs a serving-parity check: single-record scoring through the production
   ``FraudPredictor`` path (precomputed features) must match batch scoring.
6. Records SHA-256 digests for artifacts and reports, plus provenance notes.

Composite artifacts (IBM AML stacked ensemble and SAGE-GAT checkpoint) require
a separate graph/OOF pipeline and are recorded as NOT_RECOMPUTED rather than
silently treated as validated.

Usage:
    python scripts/validate_models_v3.py [--datasets baf ibm_aml ieee_cis paysim]
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "apps" / "api"), str(ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from ml.evaluation.calibration import expected_calibration_error  # noqa: E402
from src.api.predict import FraudPredictor  # noqa: E402
from src.models.tabular import predict_calibrated  # noqa: E402

DATASETS = {
    "baf": {"target": "fraud_bool", "label_note": "synthetic bank-account fraud (BAF)"},
    "ibm_aml": {"target": "is_laundering", "label_note": "IBM AML simulated transactions"},
    "ieee_cis": {"target": "isFraud", "label_note": "IEEE-CIS public fraud dataset"},
    "paysim": {"target": "isFraud", "label_note": "PaySim simulated mobile-money fraud"},
}

# Hard label/id leakage: any hit fails validation.
HARD_FORBIDDEN_FEATURES = {
    "fraud_bool",
    "isFraud",
    "is_laundering",
    "replay_tx_id",
    "TransactionID",
    "pattern_type",
}
# Documented as leak-prone / dropped in docs/evaluation notes; usage is
# surfaced as a model-risk finding (PaySim legacy artifacts still use the
# pre-transaction balance columns, contradicting the "dropped" prose).
LEAK_PRONE_FEATURES = {
    "oldbalanceOrg",
    "newbalanceOrig",
    "oldbalanceDest",
    "newbalanceDest",
}
COMPOSITE_MODELS = {"stacked_ensemble", "gnn_sage_gat"}
TOLERANCE = 0.006
SMALL_TOLERANCE = 1e-4


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _metrics(y: np.ndarray, probs: np.ndarray, threshold: float) -> dict[str, Any]:
    preds = (probs >= threshold).astype(int)
    tp = int(np.sum((preds == 1) & (y == 1)))
    fp = int(np.sum((preds == 1) & (y == 0)))
    tn = int(np.sum((preds == 0) & (y == 0)))
    fn = int(np.sum((preds == 0) & (y == 1)))
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    neg_scores = probs[y == 0]
    cutoff = float(np.quantile(neg_scores, 0.99)) if len(neg_scores) else 1.0
    recall_1pct = float(np.mean(probs[y == 1] >= cutoff)) if np.any(y == 1) else 0.0
    k = min(1000, len(probs))
    top_idx = np.argpartition(-probs, k - 1)[:k]
    precision_1000 = float(np.sum(y[top_idx] == 1) / k) if k else 0.0
    return {
        "n_samples": int(len(y)),
        "n_positives": int(np.sum(y == 1)),
        "positive_rate": float(np.mean(y)) if len(y) else 0.0,
        "pr_auc": float(average_precision_score(y, probs)),
        "roc_auc": float(roc_auc_score(y, probs)),
        "recall_at_1pct_fpr": recall_1pct,
        "precision_at_1000": precision_1000,
        "f1": float(f1),
        "precision": float(precision),
        "recall": float(recall),
        "brier": float(np.mean((np.clip(probs, 0.0, 1.0) - y) ** 2)),
        "ece": float(expected_calibration_error(y, np.clip(probs, 0.0, 1.0))),
        "threshold": float(threshold),
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
    }


def _compare(recomputed: dict[str, Any], reported: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    deltas: dict[str, float] = {}
    mismatches: list[str] = []
    for field in fields:
        if field not in reported or reported.get(field) is None:
            continue
        rec = float(recomputed[field])
        rep = float(reported[field])
        delta = rec - rep
        deltas[field] = round(delta, 8)
        tol = SMALL_TOLERANCE if field in {"brier", "ece"} else TOLERANCE
        if abs(delta) > tol:
            mismatches.append(field)
    return {"deltas": deltas, "mismatches": mismatches}


def _validate_tabular(dataset: str, model_path: Path, report: dict[str, Any], df: pd.DataFrame) -> dict[str, Any]:
    target = DATASETS[dataset]["target"]
    payload = joblib.load(model_path)
    model_name = str(payload.get("model_name") or model_path.stem)
    feature_names = list(payload.get("feature_names") or [])
    preprocessor = payload["preprocessor"]
    bundle = payload["bundle"]
    artifact_threshold = float(payload.get("threshold", 0.5))
    # Production FraudPredictor applies a 0.05 threshold floor for PaySim.
    effective_threshold = max(0.05, artifact_threshold) if dataset == "paysim" else artifact_threshold
    input_cols = list(preprocessor.numeric_cols) + list(preprocessor.categorical_cols)
    leaked = sorted(
        col for col in input_cols if col in HARD_FORBIDDEN_FEATURES or col == target
    )
    leak_prone_used = sorted(col for col in input_cols if col in LEAK_PRONE_FEATURES)
    target_in_features = target in set(feature_names) or target in set(input_cols)
    missing_input_cols = sorted(col for col in input_cols if col not in df.columns)

    warnings: list[str] = []
    if dataset == "paysim":
        warnings.append(
            "PaySim replay metrics are near-perfect; post-hoc audit reports note leakage-prone "
            "synthetic mechanics. Treat as pipeline validation, not real-world fraud efficacy."
        )
        if leak_prone_used:
            warnings.append(
                "Legacy PaySim artifacts include balance-derived inputs: "
                + ", ".join(leak_prone_used)
                + ". docs/evaluation prose says balance columns are dropped; this is a "
                "documentation/feature-policy conflict and a residual model risk."
            )

    # Match production FraudPredictor: force CPU scoring for XGBoost bundles so
    # validation is deterministic and cannot consume scarce host VRAM.
    estimator = bundle.get("model")
    if estimator is not None and type(estimator).__name__.startswith("XGB"):
        try:
            estimator.set_params(device="cpu")
            estimator.get_booster().set_param({"device": "cpu"})
        except (AttributeError, RuntimeError, ValueError):
            pass
    y = df[target].to_numpy(dtype=int)
    work = df
    if missing_input_cols:
        # Match serving behaviour: missing required inputs are filled from train medians.
        fills = {}
        for col in preprocessor.numeric_cols:
            if col not in work.columns:
                fills[col] = preprocessor.medians_.get(col, 0.0)
        for col in preprocessor.categorical_cols:
            if col not in work.columns:
                fills[col] = "__MISSING__"
        if fills:
            work = pd.concat([work, pd.DataFrame([fills], index=work.index)], axis=1)

    t0 = time.perf_counter()
    matrix = preprocessor.transform(work)
    probs = np.clip(predict_calibrated(bundle, matrix), 0.0, 1.0)
    score_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    recomputed = _metrics(y, probs, effective_threshold)

    report_model = (report.get("models") or {}).get(model_name, {}).get("test", {})
    embedded = payload.get("test_metrics") or {}
    # recall_at_1pct_fpr in the report is selected on a validation split that
    # is not present in cache/ (only replay_test.parquet is available), so a
    # test-only recomputation cannot reproduce the validation-selected cutoff.
    # It is recorded as diagnostics and explicitly not used as a mismatch.
    comparison_fields = [
        "n_samples",
        "n_positives",
        "pr_auc",
        "roc_auc",
        "precision_at_1000",
        "f1",
        "precision",
        "recall",
        "brier",
        "ece",
    ]
    vs_report = _compare(recomputed, report_model, comparison_fields)
    vs_embedded = _compare(recomputed, embedded, comparison_fields)
    embedded_status = "MATCH" if not vs_embedded["mismatches"] else "STALE_METADATA"
    if embedded_status != "MATCH":
        warnings.append(
            "Embedded artifact test_metrics do not match the post-hoc re-evaluated report: "
            + ", ".join(vs_embedded["mismatches"])
            + ". The artifact's threshold field and scoring still reproduce the report metrics."
        )

    # Serving parity: production single-record path with precomputed features.
    parity_rows: list[dict[str, Any]] = []
    parity_max_delta = 0.0
    try:
        predictor = FraudPredictor(model_path)
        sample_idx = np.linspace(0, len(df) - 1, num=min(16, len(df)), dtype=int)
        columns = [c for c in df.columns if c != target]
        for idx in sample_idx:
            record = {c: df.iloc[int(idx)][c] for c in columns}
            score = predictor.score(record, explain=False, precomputed=True)
            if isinstance(record.get("replay_tx_id"), str):
                pass
            prob_single = float(score["fraud_score"])
            prob_batch = float(probs[int(idx)])
            delta = abs(prob_single - prob_batch)
            parity_max_delta = max(parity_max_delta, delta)
            parity_rows.append(
                {"row": int(idx), "batch": round(prob_batch, 6), "single": round(prob_single, 6), "delta": round(delta, 8)}
            )
        parity_ok = parity_max_delta <= 2e-6
    except Exception as exc:  # noqa: BLE001
        parity_ok = False
        warnings.append(f"serving parity probe failed: {type(exc).__name__}: {exc}")

    ok = (
        not leaked
        and not target_in_features
        and not missing_input_cols
        and not vs_report["mismatches"]
        and parity_ok
    )
    return {
        "model": model_name,
        "artifact": str(model_path.relative_to(ROOT)).replace("\\", "/"),
        "artifact_sha256": _sha256(model_path),
        "artifact_bytes": model_path.stat().st_size,
        "dataset": dataset,
        "input_feature_count": len(input_cols),
        "declared_feature_count": len(feature_names),
        "artifact_threshold_field": artifact_threshold,
        "effective_serving_threshold": effective_threshold,
        "threshold": effective_threshold,
        "score_latency_ms_full_replay": score_ms,
        "rows_per_second_full_replay": round(len(df) / max(score_ms / 1000.0, 1e-9), 1),
        "recomputed": recomputed,
        "reported": {k: report_model.get(k) for k in comparison_fields if k in report_model},
        "vs_report": vs_report,
        "vs_artifact_embedded": vs_embedded,
        "artifact_embedded_metrics_status": embedded_status,
        "recall_at_1pct_fpr_note": (
            "Report value is measured at a validation-selected threshold not available in "
            "cache/; recomputed diagnostic is a test-only 1%-negative-quantile recall and is "
            "not compared as a mismatch."
        ),
        "test_only_recall_at_1pct_fpr_diagnostic": recomputed["recall_at_1pct_fpr"],
        "leakage": {
            "target": target,
            "target_in_features": target_in_features,
            "forbidden_feature_hits": leaked,
            "leak_prone_features_used": leak_prone_used,
            "missing_input_columns": missing_input_cols,
        },
        "serving_parity": {
            "passed": parity_ok,
            "max_abs_delta": round(parity_max_delta, 8),
            "samples": parity_rows[:8],
            "method": "FraudPredictor.score(precomputed=True, explain=False) vs batch predict_calibrated",
        },
        "warnings": warnings,
        "status": "VALIDATED" if ok else "FAILED",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", nargs="*", default=list(DATASETS))
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "v3" / "evidence" / "2026-12-18-model-validation-v3.json"),
    )
    args = parser.parse_args()

    started = datetime.now(timezone.utc)
    report_all: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "script": "scripts/validate_models_v3.py",
        "python": sys.version.split()[0],
        "datasets": {},
        "composite_models": [],
        "summary": {},
    }
    all_ok = True
    for dataset in args.datasets:
        if dataset not in DATASETS:
            continue
        data_path = ROOT / "cache" / dataset / "replay_test.parquet"
        metrics_path = ROOT / "reports" / f"{dataset}_metrics.json"
        if not data_path.is_file() or not metrics_path.is_file():
            report_all["datasets"][dataset] = {
                "status": "UNAVAILABLE",
                "reason": "cache replay_test.parquet or reports metrics missing",
            }
            all_ok = False
            continue
        report = json.loads(metrics_path.read_text(encoding="utf-8"))
        ds_report: dict[str, Any] = {
            "status": "RUNNING",
            "label_note": DATASETS[dataset]["label_note"],
            "target": DATASETS[dataset]["target"],
            "replay_test": str(data_path.relative_to(ROOT)).replace("\\", "/"),
            "replay_test_sha256": _sha256(data_path),
            "replay_rows": None,
            "replay_prevalence": None,
            "metrics_report": str(metrics_path.relative_to(ROOT)).replace("\\", "/"),
            "metrics_report_sha256": _sha256(metrics_path),
            "reported_best_model": report.get("best_model"),
            "models": {},
        }
        df = pd.read_parquet(data_path)
        ds_report["replay_rows"] = int(len(df))
        ds_report["replay_prevalence"] = float(df[DATASETS[dataset]["target"]].mean())
        for model_path in sorted((ROOT / "models" / dataset).glob("*.joblib")):
            if model_path.stem in COMPOSITE_MODELS:
                report_all["composite_models"].append(
                    {
                        "dataset": dataset,
                        "model": model_path.stem,
                        "artifact": str(model_path.relative_to(ROOT)).replace("\\", "/"),
                        "artifact_sha256": _sha256(model_path),
                        "status": "NOT_RECOMPUTED",
                        "reason": "requires graph/OOF pipeline; metrics are traceable to reports only",
                    }
                )
                continue
            result = _validate_tabular(dataset, model_path, report, df)
            ds_report["models"][model_path.stem] = result
            if result["status"] != "VALIDATED":
                all_ok = False
        statuses = [m["status"] for m in ds_report["models"].values()]
        ds_report["status"] = "VALIDATED" if statuses and all(s == "VALIDATED" for s in statuses) else "FAILED"
        report_all["datasets"][dataset] = ds_report
        del df
        gc.collect()

    validated = [
        (ds, name, m)
        for ds, d in report_all["datasets"].items()
        for name, m in (d.get("models") or {}).items()
        if m.get("status") == "VALIDATED"
    ]
    report_all["summary"] = {
        "datasets_evaluated": len(report_all["datasets"]),
        "tabular_models_validated": len(validated),
        "tabular_models_failed": sum(
            1
            for d in report_all["datasets"].values()
            for m in (d.get("models") or {}).values()
            if m.get("status") == "FAILED"
        ),
        "composite_models_not_recomputed": len(report_all["composite_models"]),
        "max_parity_delta": max(
            (m["serving_parity"]["max_abs_delta"] for _, _, m in validated), default=None
        ),
        "leakage_findings": sum(
            len(m["leakage"]["forbidden_feature_hits"])
            + (1 if m["leakage"]["target_in_features"] else 0)
            for _, _, m in validated
        ),
        "leak_prone_feature_models": {
            f"{ds}/{name}": m["leakage"]["leak_prone_features_used"]
            for ds, name, m in validated
            if m["leakage"].get("leak_prone_features_used")
        },
        "stale_embedded_metadata_models": [
            f"{ds}/{name}"
            for ds, name, m in validated
            if m.get("artifact_embedded_metrics_status") == "STALE_METADATA"
        ],
        "real_world_or_bank_data_validated": False,
        "note": (
            "Recomputation on public/simulated replay data only. This validates artifact "
            "reproducibility, calibration, leakage hygiene and serving parity; it is not "
            "an independent real-bank or production validation."
        ),
    }
    has_findings = bool(
        report_all["summary"].get("leak_prone_feature_models")
        or report_all["summary"].get("stale_embedded_metadata_models")
    )
    report_all["status"] = ("PASS_WITH_FINDINGS" if has_findings else "PASS") if all_ok else "FAIL"
    report_all["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report_all, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": report_all["status"],
                "summary": report_all["summary"],
                "evidence": str(output),
            },
            indent=2,
        )
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
