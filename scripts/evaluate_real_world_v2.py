"""Full Natural-Prevalence Real-World External Evaluation on ULB Credit Card Fraud.

Evaluates on ALL 284,807 observed genuine cardholder transactions under strict
chronological 60% / 20% / 20% split (preserving natural ~0.17% class prevalence,
zero synthetic edges, zero balance/post-event leakage).

Compares Champion/Challenger Supervised models (LogisticRegression,
RandomForest d8/d12, XGBoost, HistGradientBoosting) trained ONLY on chronological
Train, calibrated/thresholded ONLY on Validation, and scored ONCE on frozen Test,
alongside EvidenceFusionV2 with Graph/Temporal explicitly UNAVAILABLE.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, brier_score_loss

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.evaluation.calibration import fit_calibrator  # noqa: E402
from ml.evaluation.metrics import select_threshold_for_fpr  # noqa: E402
from ml.fusion.engine_v2 import EvidenceFusionV2, LayerEvidenceInput  # noqa: E402
from ml.supervised.champion import _build_candidates, compute_full_metrics  # noqa: E402


def main() -> int:
    t0 = time.monotonic()
    csv_path = ROOT / "data" / "creditcard.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"Missing real-world dataset: {csv_path}")

    sha = hashlib.sha256()
    with open(csv_path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            sha.update(chunk)
    file_sha256 = sha.hexdigest()

    df = pd.read_csv(csv_path)
    df = df.sort_values("Time", kind="mergesort").reset_index(drop=True)
    df["LogAmount"] = np.log1p(np.clip(df["Amount"].to_numpy(float), 0.0, None))
    feature_cols = [f"V{i}" for i in range(1, 29)] + ["Amount", "LogAmount"]

    n = len(df)
    i1 = int(n * 0.60)
    i2 = int(n * 0.80)
    tr_df, va_df, te_df = df.iloc[:i1], df.iloc[i1:i2], df.iloc[i2:]

    X_tr = tr_df[feature_cols].to_numpy(float)
    X_va = va_df[feature_cols].to_numpy(float)
    X_te = te_df[feature_cols].to_numpy(float)
    y_tr = tr_df["Class"].to_numpy(int)
    y_va = va_df["Class"].to_numpy(int)
    y_te = te_df["Class"].to_numpy(int)

    candidates = _build_candidates(20260101, int((y_tr == 1).sum()), int((y_tr == 0).sum()))
    val_truth = {str(i): bool(y_va[i] == 1) for i in range(len(y_va))}

    models_out: dict[str, Any] = {}
    val_probs: dict[str, np.ndarray] = {}
    test_probs: dict[str, np.ndarray] = {}
    val_pr_aucs: dict[str, float] = {}

    import xgboost as xgb

    for name, clf in candidates.items():
        if hasattr(clf, "n_jobs"):
            clf.set_params(n_jobs=4)
        print(f"Fitting {name} on {len(X_tr)} train rows...", flush=True)
        t_fit0 = time.monotonic()
        if isinstance(clf, xgb.XGBClassifier):
            clf.fit(X_tr, y_tr, eval_set=[(X_va, y_va)], verbose=False)
        else:
            clf.fit(X_tr, y_tr)
        fit_ms = round((time.monotonic() - t_fit0) * 1000.0, 2)

        t_inf0 = time.monotonic()
        raw_va = clf.predict_proba(X_va)[:, 1]
        raw_te = clf.predict_proba(X_te)[:, 1]
        inf_ms = round((time.monotonic() - t_inf0) * 1000.0, 2)

        platt = fit_calibrator(raw_va * 100.0, y_va, method="platt", seed=20260101)
        iso = fit_calibrator(raw_va * 100.0, y_va, method="isotonic", seed=20260101)
        p_va_pl = platt.predict(raw_va * 100.0)
        p_va_iso = iso.predict(raw_va * 100.0)
        cal = iso if brier_score_loss(y_va, p_va_iso) <= brier_score_loss(y_va, p_va_pl) else platt
        cal_va = cal.predict(raw_va * 100.0)
        cal_te = cal.predict(raw_te * 100.0)

        op_thr = float(
            select_threshold_for_fpr(val_truth, {str(i): float(cal_va[i]) for i in range(len(y_va))}, target_fpr=0.05)
        )
        va_m = compute_full_metrics(y_va, cal_va, op_thr)
        te_m = compute_full_metrics(y_te, cal_te, op_thr)
        te_m["classification_accuracy"] = round(float(accuracy_score(y_te, (cal_te >= op_thr).astype(int))), 4)

        val_probs[name] = cal_va
        test_probs[name] = cal_te
        val_pr_aucs[name] = float(va_m["pr_auc"])
        models_out[f"sup_{name}"] = {
            **te_m,
            "val_pr_auc": va_m["pr_auc"],
            "val_roc_auc": va_m["roc_auc"],
            "train_duration_ms": fit_ms,
            "inference_batch_ms": inf_ms,
        }

    champion_name = max(val_pr_aucs, key=lambda k: (val_pr_aucs[k], models_out[f"sup_{k}"]["val_roc_auc"]))
    fusion = EvidenceFusionV2(primary_dominance_floor=0.85, residual_alpha=0.10)

    def _fuse(probs: np.ndarray) -> np.ndarray:
        out = np.zeros(len(probs), dtype=float)
        for idx, p in enumerate(probs):
            dec = fusion.fuse_with_supporting_intelligence(
                f"ULB_{idx}",
                primary_layer=LayerEvidenceInput(
                    layer_name="supervised_champion",
                    score=float(p * 100.0),
                    available=True,
                    informative=True,
                    confidence=0.95,
                ),
                supporting_layers=[
                    LayerEvidenceInput(layer_name="graph", score=0.0, available=False, informative=False, confidence=0.0),
                    LayerEvidenceInput(layer_name="temporal", score=0.0, available=False, informative=False, confidence=0.0),
                ],
            )
            out[idx] = float(dec.composite_risk_score) / 100.0
        return out

    f_va = _fuse(val_probs[champion_name])
    f_te = _fuse(test_probs[champion_name])
    thr_f = float(select_threshold_for_fpr(val_truth, {str(i): float(f_va[i]) for i in range(len(f_va))}, target_fpr=0.05))
    fus_m = compute_full_metrics(y_te, f_te, thr_f)
    fus_m["classification_accuracy"] = round(float(accuracy_score(y_te, (f_te >= thr_f).astype(int))), 4)
    models_out["evidence_fusion_v2_no_graph"] = fus_m

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runtime_sec": round(time.monotonic() - t0, 2),
        "dataset": "ulb_creditcard_fraud_openml_1597",
        "source": "https://www.openml.org/d/1597 (OpenML data_id=1597 / ULB ML Group; DbCL v1.0 Public)",
        "file_path": str(csv_path.relative_to(ROOT)),
        "file_sha256": file_sha256,
        "dataset_category": "GENUINE_TRANSACTIONS",
        "prediction_unit": "transaction",
        "total_rows": n,
        "total_frauds": int(df["Class"].sum()),
        "splits": {
            "train": {"rows": len(tr_df), "frauds": int(y_tr.sum()), "prevalence": round(float(y_tr.mean()), 6)},
            "validation": {"rows": len(va_df), "frauds": int(y_va.sum()), "prevalence": round(float(y_va.mean()), 6)},
            "test": {"rows": len(te_df), "frauds": int(y_te.sum()), "prevalence": round(float(y_te.mean()), 6)},
        },
        "graph_and_sequence_applicable": False,
        "limitation": "Transaction-level dataset without persistent customer account IDs or transfer topology; evaluates tabular/supervised V2 + missing-modality Fusion V2 only.",
        "champion_selected_on_val": champion_name,
        "models": models_out,
    }
    out_path = ROOT / "ml" / "models" / "external_real_world_validation.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"champion": champion_name, "models": models_out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
