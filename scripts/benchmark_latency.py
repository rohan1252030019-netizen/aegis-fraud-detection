"""Phase 2.1d: five-run per-account latency benchmark.

This measures the AEGIS orchestrator on the V3 test window. It reports median
and range across five independent repetitions for mean, p50, p95 and p99. It
also records the machine spec and whether other processes were active.

It makes no real-time or sub-X-ms claim. A single run is not a latency result;
the point of five runs is to show run-to-run spread on shared hardware.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import (  # noqa: E402
    build_time_split,
    evaluate_aegis_signals,
    machine_spec,
    pipeline_orchestrator,
    summary_stats,
)


DEFAULT_SEED = 20260201
DEFAULT_OUTPUT = ROOT / "docs" / "evaluation" / "latency_5run.json"
DEFAULT_REPORT = ROOT / "docs" / "evaluation" / "LATENCY_5RUN.md"


def _process_context() -> dict[str, Any]:
    """Sample CPU use for one second and list the busiest other processes."""
    try:
        import psutil  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on environment
        return {
            "other_processes_running": None,
            "reason": f"psutil unavailable ({type(exc).__name__}); cannot sample processes",
        }
    try:
        pids = psutil.pids()
        processes = []
        for pid in pids:
            try:
                process = psutil.Process(pid)
                process.cpu_percent(None)  # initialise the counter
                processes.append(process)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        time.sleep(1.0)
        rows = []
        for process in processes:
            try:
                cpu = process.cpu_percent(None)
                rows.append(
                    {
                        "pid": process.pid,
                        "name": process.name(),
                        "cpu_percent": round(float(cpu), 2),
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        rows.sort(key=lambda row: row["cpu_percent"], reverse=True)
        other = [
            row
            for row in rows
            if row["pid"] != os.getpid() and row["cpu_percent"] > 0.5
        ]
        return {
            "other_processes_running": bool(other),
            "process_count": len(rows),
            "top_processes": rows[:5],
            "note": "A process is counted as active if it used >0.5% CPU over a 1 s sample.",
        }
    except Exception as exc:  # pragma: no cover - depends on environment
        return {
            "other_processes_running": None,
            "reason": f"process sampling failed ({type(exc).__name__}: {exc})",
        }


def _aggregate(rows: list[dict[str, float]]) -> dict[str, Any]:
    keys = ("mean", "p50", "p95", "p99")
    result: dict[str, Any] = {}
    for key in keys:
        values = [row[key] for row in rows]
        result[key] = {
            "median": round(float(statistics.median(values)), 4),
            "min": round(float(min(values)), 4),
            "max": round(float(max(values)), 4),
        }
    return result


def _render(payload: dict[str, Any]) -> str:
    aggregate = payload["aggregate"]
    lines = [
        "# AEGIS Latency Benchmark (5 runs)",
        "",
        f"Generated: {payload['generated_at']}  ",
        f"Window: V3 test, {payload['accounts']} accounts / {payload['mules']} mules  ",
        f"Repetitions: {payload['repeats']}  ",
        f"Platform: `{payload['machine']['platform']}`  ",
        f"CPU count: {payload['machine']['cpu_count']}  ",
        f"Memory (GB): {payload['machine']['memory_gb']}  ",
        f"Python: {payload['machine']['versions']['python']}  ",
        "",
        "> These are per-account wall-clock measurements from one shared dev machine.",
        "> No real-time, sub-100 ms or production SLA claim is made.",
        "",
        "## Process context",
        "",
        f"* Other processes running during the benchmark: **{payload['process_context'].get('other_processes_running')}**",
        f"* Note: {payload['process_context'].get('note', payload['process_context'].get('reason', 'n/a'))}",
    ]
    for row in payload["process_context"].get("top_processes", []):
        lines.append(
            f"* `{row['name']}` (pid {row['pid']}): {row['cpu_percent']}% CPU"
        )
    lines += [
        "",
        "## Aggregate per-account latency (ms)",
        "",
        "| Statistic | Median across 5 runs | Min | Max |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for key, label in (("mean", "Mean"), ("p50", "p50"), ("p95", "p95"), ("p99", "p99")):
        row = aggregate[key]
        lines.append(
            f"| {label} | {row['median']:.2f} | {row['min']:.2f} | {row['max']:.2f} |"
        )
    lines += [
        "",
        "## Per-run values (ms)",
        "",
        "| Run | Accounts | Mean | p50 | p95 | p99 | Context build (ms) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for index, row in enumerate(payload["runs"], start=1):
        lines.append(
            f"| {index} | {row['n']} | {row['mean']:.2f} | {row['p50']:.2f} | "
            f"{row['p95']:.2f} | {row['p99']:.2f} | {row['context_build_ms']:.2f} |"
        )
    lines += [
        "",
        "`n` is the number of scored accounts in the run. Context build is measured",
        "once per run and is not included in the per-account percentiles.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=int, default=900)
    parser.add_argument("--mules", type=int, default=228)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--end-time", type=str, default=None)
    parser.add_argument("--output", type=str, default=str(DEFAULT_OUTPUT))
    parser.add_argument("--report", type=str, default=str(DEFAULT_REPORT))
    args = parser.parse_args()

    end_time = None
    if args.end_time:
        end_time = datetime.fromisoformat(args.end_time.replace("Z", "+00:00"))
        if end_time.tzinfo is None:
            end_time = end_time.replace(tzinfo=timezone.utc)
    split = build_time_split(
        seed=args.seed,
        accounts=args.accounts,
        mules=args.mules,
        now=end_time,
        generator="v3",
    )
    test_df = split["frames"]["test"]
    test_truth = split["truths"]["test"]

    context_before = _process_context()
    runs: list[dict[str, Any]] = []
    for repeat in range(1, args.repeats + 1):
        print(f"[{repeat}/{args.repeats}] scoring {len(test_truth)} accounts...", flush=True)
        start = time.monotonic()
        context = pipeline_orchestrator.build_context(test_df)
        context_ms = (time.monotonic() - start) * 1000.0
        result = evaluate_aegis_signals(
            test_df,
            test_truth,
            context=context,
            progress=False,
        )
        stats = summary_stats(result["latencies"])
        runs.append(
            {
                "run": repeat,
                "n": stats["n"],
                "mean": round(stats["mean"], 4),
                "p50": round(stats["p50"], 4),
                "p95": round(stats["p95"], 4),
                "p99": round(stats["p99"], 4),
                "context_build_ms": round(context_ms, 4),
            }
        )

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "accounts": args.accounts,
        "mules": args.mules,
        "seed": args.seed,
        "repeats": args.repeats,
        "split_generator": split.get("generator"),
        "machine": machine_spec(),
        "process_context_before": context_before,
        "process_context": _process_context(),
        "runs": runs,
        "aggregate": _aggregate(runs),
        "note": (
            "Median and range across five runs; per-account latencies are inside "
            "the orchestrator. No real-time or sub-100 ms claim."
        ),
    }
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_render(payload), encoding="utf-8")
    print(json.dumps(payload["aggregate"], indent=2))
    print(f"Wrote {output_path}")
    print(f"Wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
