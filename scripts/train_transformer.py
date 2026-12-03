"""Train the experimental temporal transformer with grounded labels.

This script refuses to run without an explicit account-level label file. It
never derives labels from detector rules, because that would be circular.

Example label file (JSON object mapping account id to 0/1)::

    {
      "ACC_1001": 1,
      "ACC_1002": 0
    }

Usage::

    python scripts/train_transformer.py \
        --dataset data/labelled/transactions.csv \
        --labels data/labelled/labels.json \
        --dataset-name bank_holdout_2026 \
        --epochs 50
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import pandas as pd  # noqa: E402

from ml.preprocessing.pipeline import DataQualityPipeline  # noqa: E402
from ml.temporal.transformer import TemporalTransformerEngine  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Train the AEGIS temporal transformer with explicit labels."
    )
    parser.add_argument("--dataset", required=True, help="Transaction CSV path.")
    parser.add_argument(
        "--labels",
        required=True,
        help="JSON file mapping account_id to a grounded 0/1 label.",
    )
    parser.add_argument("--dataset-name", default="caller_provided")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--patience", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--model-dir", default=str(ROOT / "ml" / "models"))
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    labels_path = Path(args.labels)
    if not dataset_path.exists():
        print(f"ERROR: dataset not found: {dataset_path}")
        return 2
    if not labels_path.exists():
        print(
            "ERROR: a grounded label file is required. "
            "The transformer is not trained on heuristic labels."
        )
        return 2

    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    if not isinstance(labels, dict) or not labels:
        print("ERROR: labels must be a non-empty JSON object of account_id -> 0/1.")
        return 2

    raw = pd.read_csv(dataset_path)
    clean, report = DataQualityPipeline().process(raw)
    if clean.empty:
        print(f"ERROR: dataset failed quality validation: {report.summary}")
        return 2
    print(
        f"Dataset: received={report.records_received} valid={report.records_valid} "
        f"quality={report.quality_score}"
    )

    engine = TemporalTransformerEngine(model_dir=args.model_dir)
    manifest = engine.train_baseline(
        clean,
        labels={str(k): float(v) for k, v in labels.items()},
        epochs=args.epochs,
        dataset_name=args.dataset_name,
        patience=args.patience,
        seed=args.seed,
    )

    if manifest.get("status") == "SKIPPED":
        print(f"SKIPPED: {manifest['reason']}")
        return 1

    test_metrics = manifest["metrics"]["test"]
    deployment = manifest["deployment"]
    print(json.dumps(
        {
            "artifact": manifest["artifact"],
            "sha256": manifest["sha256"],
            "training": {
                key: manifest["training"][key]
                for key in ("samples", "split", "epochs_run", "best_epoch", "dataset_hash")
            },
            "calibration": manifest["calibration"],
            "test_metrics": test_metrics,
            "deployment": {
                "status": deployment["status"],
                "reasons": deployment["reasons"],
            },
        },
        indent=2,
    ))
    print(
        "NOTE: the transformer remains excluded from the fused score until an "
        "operator explicitly enables AEGIS_ENABLE_TRANSFORMER_FUSION=true and the "
        "checkpoint is PROMOTED."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
