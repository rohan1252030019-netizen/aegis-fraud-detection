"""Explicit offline trainer for AEGIS Hybrid GraphSAGE-GAT live checkpoint."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2  # noqa: E402
from ml.graph.gnn_model import train_hybrid_gnn_artifact  # noqa: E402
from ml.supervised.champion import ChampionDetector  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Train AEGIS Hybrid SAGE-GAT GNN checkpoint.")
    parser.add_argument("--seed", type=int, default=202609)
    parser.add_argument("--epochs", type=int, default=60)
    args = parser.parse_args()

    end_ts = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    tr_df, tr_truth, _ = generate_v4_dataset(
        num_legit=280, num_mule=70, seed=args.seed, end_time=end_ts - timedelta(days=14), namespace="GNN_TR"
    )
    va_df, va_truth, _ = generate_v4_dataset(
        num_legit=120, num_mule=30, seed=args.seed + 1000, end_time=end_ts - timedelta(days=7), namespace="GNN_VA"
    )
    te_df, te_truth, _ = generate_v4_dataset(
        num_legit=120, num_mule=30, seed=args.seed + 2000, end_time=end_ts, namespace="GNN_TE"
    )

    rf_val_probs: dict[str, float] | None = None
    det = ChampionDetector()
    if not det.degraded and det.bundle is not None:
        va_accs = sorted(va_truth)
        va_feats = FeatureExtractorV2.extract_batch(va_df, va_accs)
        est = det.bundle.get("estimator")
        cal = det.bundle.get("calibrator")
        if est is not None and cal is not None:
            raw = est.predict_proba(va_feats[list(FEATURE_NAMES_V2)].to_numpy(dtype=float))[:, 1]
            cal_p = cal.predict(raw * 100.0)
            rf_val_probs = {a: float(p) for a, p in zip(va_accs, cal_p)}

    res = train_hybrid_gnn_artifact(
        tr_df,
        tr_truth,
        va_df,
        va_truth,
        te_df,
        te_truth,
        seed=args.seed,
        epochs=args.epochs,
        rf_val_probs=rf_val_probs,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
