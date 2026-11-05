"""Graph root-cause diagnostics (measurement only, no rule changes).

Rebuilds one evaluation window from the Phase 2.1 seed and reports, separately
for legitimate and mule accounts:

* graph score distribution and rule trigger counts,
* in/out degree, unique counterparties and repeat-edge ratios,
* shared-device exposure,
* how often the generator puts the *receiver's* device on an employer-sent
  salary row (device attribution artifact).

Usage:
    python scripts/graph_diagnostics.py --window test \
        --artifact docs/evaluation/phase2_1_artifact.json \
        --output docs/evaluation/graph_diagnostics.json

The script never fits, tunes or edits the graph engine.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import build_time_split  # noqa: E402
from ml.graph.engine import FinancialGraphEngine  # noqa: E402


def _summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "mean": None, "median": None, "p90": None, "max": None}
    arr = np.asarray(values, dtype=float)
    return {
        "n": int(arr.size),
        "mean": round(float(np.mean(arr)), 4),
        "median": round(float(np.median(arr)), 4),
        "p90": round(float(np.percentile(arr, 90)), 4),
        "max": round(float(np.max(arr)), 4),
    }


def _fraction(flags: list[bool]) -> float:
    return round(sum(1 for flag in flags if flag) / len(flags), 4) if flags else 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", choices=("validation", "test"), default="test")
    parser.add_argument(
        "--artifact",
        default=str(ROOT / "docs" / "evaluation" / "phase2_1_artifact.json"),
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "evaluation" / "graph_diagnostics.json"),
    )
    args = parser.parse_args()

    artifact = json.loads(Path(args.artifact).read_text(encoding="utf-8"))
    protocol = artifact["protocol"]
    # Rebuild the exact cohort: ``end_time`` is the generator anchor, while
    # ``test_end`` is only the latest transaction timestamp inside that window.
    now = datetime.fromisoformat(protocol["end_time"])
    split = build_time_split(
        seed=protocol["seed"],
        accounts=protocol["accounts"],
        mules=protocol["mules"],
        now=now,
    )
    frame = split["frames"][args.window]
    truth = split["truths"][args.window]

    engine = FinancialGraphEngine()
    context = engine.build_context(frame)
    accounts = sorted(truth)

    rows: dict[str, list[dict[str, Any]]] = {"legit": [], "mule": []}
    pattern_counts: dict[str, Counter] = {"legit": Counter(), "mule": Counter()}
    for account in accounts:
        label = "mule" if truth[account] else "legit"
        evidence = engine.analyze_account(account, frame, context=context)
        features = context.account_features(account)
        pattern_counts[label].update(p["pattern"] for p in evidence.detected_patterns)
        rows[label].append(
            {
                "account": account,
                "graph_score": evidence.network_risk_score,
                **features,
            }
        )

    summary: dict[str, Any] = {}
    for label, label_rows in rows.items():
        scores = [float(row["graph_score"]) for row in label_rows]
        summary[label] = {
            "accounts": len(label_rows),
            "graph_score": _summary(scores),
            "graph_score_zero_fraction": _fraction([score == 0.0 for score in scores]),
            "graph_score_at_least_35_fraction": _fraction(
                [score >= 35.0 for score in scores]
            ),
            "graph_score_at_least_55_fraction": _fraction(
                [score >= 55.0 for score in scores]
            ),
            "out_degree": _summary([float(row["out_degree"]) for row in label_rows]),
            "in_degree": _summary([float(row["in_degree"]) for row in label_rows]),
            "out_degree_at_least_4_fraction": _fraction(
                [row["out_degree"] >= 4 for row in label_rows]
            ),
            "in_degree_at_least_4_fraction": _fraction(
                [row["in_degree"] >= 4 for row in label_rows]
            ),
            "conduit_both_at_least_3_fraction": _fraction(
                [row["in_degree"] >= 3 and row["out_degree"] >= 3 for row in label_rows]
            ),
            "shared_device_accounts": _summary(
                [float(row["shared_device_accounts"]) for row in label_rows]
            ),
            "shared_device_fraction": _fraction(
                [row["shared_device_accounts"] > 0 for row in label_rows]
            ),
            "in_repeat_ratio": _summary(
                [float(row["in_repeat_ratio"]) for row in label_rows]
            ),
            "out_repeat_ratio": _summary(
                [float(row["out_repeat_ratio"]) for row in label_rows]
            ),
            "patterns": dict(pattern_counts[label]),
        }

    # Device attribution artifact: employer-sent salary rows carry the
    # receiver's device id, so the device index attributes that device to the
    # employer. Count the affected rows instead of inferring it.
    sender = frame["sender_account_id"].astype(str)
    device = frame["device_id"].astype(str)
    has_device = frame["device_id"].notna()
    employer_sent = sender.str.startswith("EMPLOYER_")
    employee_device = device.str.contains("_LEGIT_", regex=False)
    salary_rows = int((employer_sent & has_device).sum())
    misattributed = int((employer_sent & employee_device & has_device).sum())

    top = sorted(
        (row for label_rows in rows.values() for row in label_rows),
        key=lambda row: (-row["out_degree"], row["account"]),
    )[:15]

    output = {
        "window": args.window,
        "seed": protocol["seed"],
        "window_end": protocol[f"{args.window}_end"],
        "cohort_end_time": protocol["end_time"],
        "data_sha256": artifact["provenance"]["data_sha256"],
        "accounts": len(accounts),
        "mules": sum(1 for value in truth.values() if value),
        "summary": summary,
        "top_out_degree_accounts": top,
        "device_attribution": {
            "note": (
                "device_id on an employer-sent salary row is the employee's "
                "device; the graph device index attributes a row's device to its "
                "sender, so the employer appears to share the employee's device"
            ),
            "employer_sent_rows": salary_rows,
            "employer_sent_rows_carrying_receiver_device": misattributed,
        },
        "rule_source": {
            "fan_in_threshold": "in_degree >= 4 and out_degree <= 2",
            "fan_out_threshold": "out_degree >= 4 and in_degree <= 2",
            "conduit_threshold": "in_degree >= 3 and out_degree >= 3",
            "weights_unchanged": True,
        },
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(json.dumps(output["summary"], indent=2))
    print(json.dumps(output["device_attribution"], indent=2))
    print(f"Written to: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
