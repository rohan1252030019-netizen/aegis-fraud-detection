"""
Export a V5 synthetic AML cohort and benchmark the champion model on it.

Writes (all SYNTHETIC, never real banking data):
  data/synthetic/aegis_synth_v5_transactions.csv
  data/synthetic/aegis_synth_v5_labels.csv
  data/synthetic/aegis_synth_v5_manifest.json
  docs/evaluation/synthetic_v5.json   (only with --evaluate)
  docs/evaluation/SYNTHETIC_V5.md     (only with --evaluate)

The evaluation trains on an earlier time window with one V5 typology withheld,
selects the threshold on a validation window, and scores a later test window in
which the withheld typology appears for the first time.

Usage:
  python scripts/generate_synthetic_v5.py [--seed 2026] [--evaluate]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.evaluation.generator_v5 import (  # noqa: E402
    LAYERING_CHAIN,
    V5_DECOY_ARCHETYPES,
    V5_NEW_ARCHETYPES,
    generate_v5_dataset,
)

OUT_DIR = ROOT / "data" / "synthetic"
DOCS = ROOT / "docs" / "evaluation"
BASE_END = datetime(2026, 9, 30, tzinfo=timezone.utc)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export(seed: int, num_legit: int, num_mule: int, num_v5_mule: int, num_v5_decoy: int) -> dict:
    frame, truth, meta = generate_v5_dataset(
        num_legit=num_legit,
        num_mule=num_mule,
        num_v5_mule=num_v5_mule,
        num_v5_decoy=num_v5_decoy,
        seed=seed,
        end_time=BASE_END,
        namespace="V5",
        lookback_days=10.0,
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tx_path = OUT_DIR / "aegis_synth_v5_transactions.csv"
    label_path = OUT_DIR / "aegis_synth_v5_labels.csv"
    out = frame.copy()
    out["timestamp"] = out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    out["currency"] = "INR"
    out.to_csv(tx_path, index=False)
    with label_path.open("w", encoding="utf-8", newline="") as handle:
        handle.write("account_id,is_mule,typology\n")
        for account in sorted(truth):
            handle.write(f"{account},{int(truth[account])},{meta['archetypes'][account]}\n")

    manifest = {
        "dataset": "AEGIS synthetic cohort V5",
        "warning": meta["warning"],
        "generator": "ml/evaluation/generator_v5.py",
        "seed": seed,
        "window_end_utc": BASE_END.isoformat(),
        "lookback_days": 10.0,
        "accounts": meta["num_accounts"],
        "mule_accounts": meta["num_mule_accounts"],
        "transactions": meta["num_transactions"],
        "typology_counts": meta["archetype_counts"],
        "new_v5_typologies": list(V5_NEW_ARCHETYPES),
        "v5_legitimate_lookalikes": list(V5_DECOY_ARCHETYPES),
        "files": {
            tx_path.name: _sha256(tx_path),
            label_path.name: _sha256(label_path),
        },
    }
    (OUT_DIR / "aegis_synth_v5_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def evaluate(seed: int, heldout: str = LAYERING_CHAIN) -> dict:
    from ml.evaluation.metrics import select_threshold_for_fpr
    from ml.evaluation.provenance import verify_temporal_entity_split
    from ml.features.extractor_v2 import FeatureExtractorV2
    from ml.supervised.champion import compute_full_metrics, train_and_select_champion

    def split(offset_days: int, split_seed: int, namespace: str, only_seen: bool, scale: float):
        return generate_v5_dataset(
            num_legit=int(220 * scale),
            num_mule=int(40 * scale),
            num_v5_mule=int(50 * scale),
            num_v5_decoy=int(45 * scale),
            seed=split_seed,
            end_time=BASE_END - timedelta(days=offset_days),
            namespace=namespace,
            lookback_days=6.5,
            heldout_archetype=heldout,
            only_seen=only_seen,
        )

    tr_df, tr_truth, _ = split(14, seed, "TR", True, 1.0)
    va_df, va_truth, _ = split(7, seed + 1000, "VA", True, 0.6)
    te_df, te_truth, te_meta = split(0, seed + 2000, "TE", False, 0.6)
    audit = verify_temporal_entity_split(tr_df, va_df, te_df)
    if not audit["valid"]:
        raise AssertionError(audit["errors"])

    def xy(df, truth):
        accounts = sorted(truth)
        return accounts, FeatureExtractorV2.extract_batch(df, accounts), np.asarray([int(truth[a]) for a in accounts])

    _, X_tr, y_tr = xy(tr_df, tr_truth)
    _, X_va, y_va = xy(va_df, va_truth)
    te_acc, X_te, y_te = xy(te_df, te_truth)
    result = train_and_select_champion(
        X_tr, y_tr, X_va, y_va, X_te, y_te, seed=seed, dataset_name="synthetic_v5", persist_artifact=False
    )

    champion = result["champion_name"]
    val_scores = np.asarray(result["val_probs"], dtype=float)
    test_scores = np.asarray(result["test_probs"], dtype=float)
    thr = float(
        select_threshold_for_fpr(
            {str(i): bool(y) for i, y in enumerate(y_va)},
            {str(i): float(s) for i, s in enumerate(val_scores)},
            target_fpr=0.05,
        )
    )
    unseen = set(te_meta["unseen_accounts"])
    idx = [i for i, a in enumerate(te_acc) if a in unseen]
    report: dict = {
        "dataset": "synthetic_v5",
        "warning": "SYNTHETIC_INTERNAL: Do not report as real banking performance.",
        "seed": seed,
        "heldout_typology": heldout,
        "split_audit_valid": True,
        "train": {"accounts": int(len(y_tr)), "mules": int(y_tr.sum())},
        "validation": {"accounts": int(len(y_va)), "mules": int(y_va.sum())},
        "test": {"accounts": int(len(y_te)), "mules": int(y_te.sum()), "heldout_typology_accounts": len(idx)},
        "champion": champion,
        "threshold_selected_on_validation_at_5pct_fpr": round(thr, 6),
        "test_metrics": compute_full_metrics(y_te, test_scores, thr),
        "heldout_typology_recall": round(float(np.mean(test_scores[idx] >= thr)), 4) if idx else None,
        "candidates_test": {
            name: report_.get("test") for name, report_ in result["candidates"].items()
        },
    }
    return report


def write_markdown(manifest: dict, report: dict) -> None:
    lines = [
        "# Synthetic cohort V5 (SYNTHETIC — not real banking performance)",
        "",
        "Generated by `scripts/generate_synthetic_v5.py` from `ml/evaluation/generator_v5.py`.",
        "",
        f"- Accounts: {manifest['accounts']} ({manifest['mule_accounts']} mule)",
        f"- Transactions: {manifest['transactions']}",
        f"- New laundering typologies: {', '.join(manifest['new_v5_typologies'])}",
        f"- Legitimate look-alikes: {', '.join(manifest['v5_legitimate_lookalikes'])}",
        "",
        "## Unseen-typology evaluation",
        "",
        f"Train and validation windows exclude `{report['heldout_typology']}`; the later test window includes it.",
        f"Temporal and entity split audit: {'passed' if report['split_audit_valid'] else 'failed'}.",
        "",
        "```json",
        json.dumps(report, indent=2, default=str),
        "```",
        "",
        "Every figure above comes from generated data and is not evidence of real-world detection performance.",
    ]
    (DOCS / "SYNTHETIC_V5.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--legit", type=int, default=1500)
    parser.add_argument("--mule", type=int, default=120)
    parser.add_argument("--v5-mule", type=int, default=150)
    parser.add_argument("--v5-decoy", type=int, default=240)
    parser.add_argument("--evaluate", action="store_true", help="also run the unseen-typology benchmark")
    args = parser.parse_args()

    manifest = export(args.seed, args.legit, args.mule, args.v5_mule, args.v5_decoy)
    print(json.dumps({k: manifest[k] for k in ("accounts", "mule_accounts", "transactions")}))
    if args.evaluate:
        report = evaluate(args.seed)
        DOCS.mkdir(parents=True, exist_ok=True)
        (DOCS / "synthetic_v5.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        write_markdown(manifest, report)
        print(json.dumps({k: report.get(k) for k in ("champion", "test_metrics", "heldout_typology_recall")}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
