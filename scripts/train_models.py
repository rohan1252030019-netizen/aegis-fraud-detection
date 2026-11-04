"""
Explicit offline model training.

This script is the only supported way to (re)build model artifacts. It is
never invoked from the scoring path, so a scoring batch cannot quietly become
a training batch.

Usage:
    python scripts/train_models.py --csv data/seed_transactions.csv \
        --dataset-name synthetic_seed
    python scripts/train_models.py --synthetic-seed 7 --dataset-name synthetic_seed_v1

The Isolation Forest is unsupervised. The temporal transformer is not trained
here because it requires an explicit, grounded label map; see
TemporalTransformerEngine.train_baseline(labels=...).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.behavioral.detector import BehavioralAnomalyDetector  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Train AEGIS model artifacts explicitly.")
    parser.add_argument("--csv", help="Transaction CSV with the standard columns.")
    parser.add_argument(
        "--synthetic-seed",
        type=int,
        help="Generate a separate synthetic seed cohort with this RNG seed instead of --csv.",
    )
    parser.add_argument("--legit-accounts", type=int, default=80)
    parser.add_argument("--mule-accounts", type=int, default=25)
    parser.add_argument("--dataset-name", default="caller_provided", help="Provenance label.")
    args = parser.parse_args()

    if args.synthetic_seed is None and not args.csv:
        parser.error("Provide --csv or --synthetic-seed")
    if args.synthetic_seed is not None and args.csv:
        parser.error("Use either --csv or --synthetic-seed, not both")

    if args.synthetic_seed is not None:
        from evaluate_pipeline import generate_benchmark_dataset  # noqa: E402

        df, _ = generate_benchmark_dataset(
            num_legit=args.legit_accounts,
            num_mule=args.mule_accounts,
            seed=args.synthetic_seed,
        )
    else:
        df = pd.read_csv(args.csv)

    detector = BehavioralAnomalyDetector()
    result = detector.train(df, dataset_name=args.dataset_name)
    print(result)
    return 0 if result.get("status") == "TRAINED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
