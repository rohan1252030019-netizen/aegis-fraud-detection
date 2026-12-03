"""Reproducible training and lineage verification of AEGIS Temporal Sequence Transformer.

Uses CUDA GPU (NVIDIA RTX 4050) when available, explicit ground-truth labels from
generator_v3_1 (never circular heuristic rules), produces temporal_transformer.pt
and temporal_transformer_meta.json, and verifies artifact integrity.
"""
from __future__ import annotations

from pathlib import Path
import sys
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.evaluation.generator_v3_1 import generate_v31_dataset  # noqa: E402
from ml.model_store import verify_artifact  # noqa: E402
from ml.temporal.transformer import TemporalTransformerEngine  # noqa: E402


def run():
    print("=== AEGIS Temporal Sequence Transformer Training ===")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    device_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
    print(f"Device: {device} ({device_name})")

    seed = 2026
    print(f"Generating grounded temporal dataset with seed {seed}...")
    df, labels_bool, manifest_gen = generate_v31_dataset(
        num_legit=250,
        num_mule=70,
        seed=seed,
    )
    labels = {str(k): 1.0 if v else 0.0 for k, v in labels_bool.items()}
    pos_count = sum(1 for v in labels.values() if v > 0.5)
    print(f"Total labelled accounts: {len(labels)} (Fraud: {pos_count}, Legitimate: {len(labels) - pos_count})")
    print(f"Total transactions: {len(df)}")

    engine = TemporalTransformerEngine(model_dir=str(ROOT / "ml" / "models"))
    print(f"Beginning training on {device}...")
    manifest = engine.train_baseline(
        df=df,
        labels=labels,
        epochs=30,
        dataset_name="synthetic_bank_v3_1_grounded",
        val_fraction=0.2,
        test_fraction=0.2,
        patience=6,
        seed=seed,
        device=device,
    )

    print("\nTraining complete!")
    print(f"Status: {manifest.get('status')}")
    print(f"Artifact SHA-256: {manifest.get('sha256')}")
    print(f"Best Epoch: {manifest.get('training', {}).get('best_epoch')}")
    print(f"Device Used: {manifest.get('training', {}).get('device')}")
    print(f"Test Metrics: {manifest.get('metrics', {}).get('test')}")
    print(f"Deployment Status: {manifest.get('deployment', {}).get('status')}")
    print(f"Deployment Reasons: {manifest.get('deployment', {}).get('reasons')}")
    print(f"Fusion Eligible: {manifest.get('deployment', {}).get('fusion_enabled')}")

    # Verify loaded engine
    status = verify_artifact(engine.model_path, engine.meta_path)
    print(f"\nArtifact Verification: {status.status}")
    assert status.status == "VERIFIED", f"Verification failed: {status.reason}"
    assert engine.model_path.exists()
    assert engine.meta_path.exists()
    print("temporal_transformer_meta.json verified successfully!")


if __name__ == "__main__":
    run()
