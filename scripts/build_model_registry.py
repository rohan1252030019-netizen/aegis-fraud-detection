"""Regenerate the canonical model registry snapshot.

Usage:
    python scripts/build_model_registry.py
    python scripts/build_model_registry.py --model-dir ml/models
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.registry import ModelRegistry  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Write the AEGIS model registry snapshot.")
    parser.add_argument("--model-dir", default=str(ROOT / "ml" / "models"))
    parser.add_argument("--registry-file", default=None)
    args = parser.parse_args()

    registry = ModelRegistry(
        registry_file=args.registry_file,
        model_dir=args.model_dir,
    )
    target = registry.write_snapshot()
    snapshot = registry.snapshot()
    print(json.dumps(registry.health(), indent=2))
    print(f"Wrote {target}")
    for key, model in snapshot.items():
        print(f"  {key}: {model.status} ({model.artifact.get('verification_status', 'n/a')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
