"""Run multi-seed scientific baseline, ablation, calibration, and XAI validation."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.evaluation.scientific_validation import run_multi_seed_validation  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run AEGIS scientific benchmark suite")
    parser.add_argument("--seeds", type=int, default=3, help="Number of deterministic seeds")
    parser.add_argument("--legit", type=int, default=120)
    parser.add_argument("--mule", type=int, default=30)
    parser.add_argument(
        "--output",
        default=str(ROOT / "ml" / "models" / "scientific_validation_report.json"),
    )
    args = parser.parse_args()

    seeds = [20260101 + i for i in range(args.seeds)]
    report = run_multi_seed_validation(
        seeds=seeds,
        num_legit=args.legit,
        num_mule=args.mule,
        output_json=Path(args.output),
    )
    print(f"Wrote scientific validation report to {args.output}")
    for model, stats in report["summary_by_model"].items():
        print(
            f"  {model:30s} ROC-AUC={stats['roc_auc_mean']:.4f}+/-{stats['roc_auc_std']:.4f} "
            f"PR-AUC={stats['pr_auc_mean']:.4f} F1={stats['f1_mean']:.4f} P@10={stats['precision_at_10_mean']:.4f}"
        )
    print("Calibration summary:", report["calibration_summary"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
