"""Regenerate docs/EVALUATION.md from a stored Phase 2.1 JSON artifact.

Usage:
    python scripts/render_evaluation.py --artifact docs/evaluation/phase2_1_artifact.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import render_markdown  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifact",
        default=str(ROOT / "docs" / "evaluation" / "phase2_1_artifact.json"),
        help="Path to the stored JSON artifact.",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "EVALUATION.md"),
        help="Path to write the rendered Markdown report.",
    )
    args = parser.parse_args()

    artifact_path = Path(args.artifact).resolve()
    with open(artifact_path, "r", encoding="utf-8") as handle:
        results = json.load(handle)

    report = render_markdown(results)
    output_path = Path(args.output).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    print(f"Rendered {artifact_path} -> {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
