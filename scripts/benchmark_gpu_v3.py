"""Real CPU vs CUDA inference benchmark for persisted AEGIS v3 models (H-09).

Workloads (real artifacts, synthetic/held-out input rows, no training):
1. BAF XGBoost tabular bundle (models/baf/xgboost.joblib) scoring 20,000 rows
   from cache/baf/replay_test.parquet. Measures CPU vs CUDA batch latency,
   throughput and CPU/GPU probability parity.
2. Hybrid GraphSAGE-GAT checkpoint (ml/models/gnn_sage_gat.pt) forward pass on
   a seeded synthetic graph (256 nodes, 52 features) on CPU vs CUDA with
   latency, throughput, VRAM and parity.
3. Temporal Sequence Transformer checkpoint (ml/models/temporal_transformer.pt)
   forward pass on [64, 32, 6] synthetic sequences on CPU vs CUDA.

Device selection is honest: if CUDA is unavailable the GPU side is reported as
UNAVAILABLE and the script fails instead of faking numbers. Results are for this
laptop host (RTX 4050 Laptop 6 GB, 16 GB RAM) and are not production capacity.

Usage: python scripts/benchmark_gpu_v3.py
"""
from __future__ import annotations

import gc
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import joblib
import numpy as np
import pandas as pd
import psutil
import torch
import xgboost as xgb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.graph.gnn_model import HybridGraphSAGEGATNet  # noqa: E402
from ml.temporal.transformer import TransformerSequenceModel  # noqa: E402

OUTPUT = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-gpu-benchmark-v3.json"
PROC = psutil.Process(os.getpid())


def _rss_mb() -> float:
    return round(PROC.memory_info().rss / (1024 * 1024), 2)


def _stats(samples_ms: list[float], items_per_run: int) -> dict[str, Any]:
    ordered = sorted(samples_ms)
    n = len(ordered)
    median = statistics.median(ordered)
    p95 = ordered[min(n - 1, int(round(0.95 * (n - 1))))]
    return {
        "runs": n,
        "samples_ms": [round(value, 3) for value in samples_ms],
        "median_ms": round(median, 3),
        "p95_ms": round(p95, 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
        "items_per_run": items_per_run,
        "throughput_items_per_sec": round(items_per_run / max(median / 1000.0, 1e-9), 2),
    }


def _benchmark(fn: Callable[[], Any], *, warmup: int, repeats: int, items: int) -> tuple[dict[str, Any], Any, float]:
    for _ in range(warmup):
        fn()
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    samples: list[float] = []
    cold_ms = None
    result = None
    for index in range(repeats):
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        start = time.perf_counter()
        result = fn()
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if index == 0:
            cold_ms = round(elapsed_ms, 3)
        samples.append(elapsed_ms)
    stats = _stats(samples, items)
    stats["first_timed_run_ms"] = cold_ms
    return stats, result, cold_ms or 0.0


def _xgboost_workload(df: pd.DataFrame) -> dict[str, Any]:
    payload = joblib.load(ROOT / "models" / "baf" / "xgboost.joblib")
    preprocessor = payload["preprocessor"]
    matrix = preprocessor.transform(df.iloc[:20000].copy())
    x_np = matrix.to_numpy(dtype=np.float32)
    feature_names = [str(c) for c in matrix.columns]
    out: dict[str, Any] = {
        "artifact": "models/baf/xgboost.joblib",
        "rows": int(len(x_np)),
        "features": int(x_np.shape[1]),
        "device_status": {},
        "parity": {},
    }
    probs: dict[str, np.ndarray] = {}

    # CPU
    model = payload["bundle"]["model"]
    booster = model.get_booster()
    booster.set_param({"device": "cpu"})
    # XGBoost caches per-DMatrix predictions, so each timed call must build a
    # fresh DMatrix to measure real inference (DMatrix construction included).
    def predict_cpu():
        return booster.predict(xgb.DMatrix(x_np, feature_names=feature_names))

    cpu_stats, cpu_probs, _ = _benchmark(predict_cpu, warmup=2, repeats=7, items=len(x_np))
    probs["cpu"] = np.asarray(cpu_probs, dtype=np.float64)
    out["device_status"]["cpu"] = {"available": True, "stats": cpu_stats}

    # CUDA
    if torch.cuda.is_available():
        try:
            booster_gpu = payload["bundle"]["model"].get_booster()
            booster_gpu.set_param({"device": "cuda:0"})
            try:
                xgb.DMatrix(x_np, feature_names=feature_names, device="cuda:0")
                gpu_device_input = True
            except Exception:
                gpu_device_input = False
            def predict_gpu():
                try:
                    fresh = xgb.DMatrix(x_np, feature_names=feature_names, device="cuda:0") if gpu_device_input else xgb.DMatrix(x_np, feature_names=feature_names)
                except Exception:
                    fresh = xgb.DMatrix(x_np, feature_names=feature_names)
                return booster_gpu.predict(fresh)

            gpu_stats, gpu_probs, _ = _benchmark(
                predict_gpu, warmup=2, repeats=7, items=len(x_np)
            )
            probs["cuda"] = np.asarray(gpu_probs, dtype=np.float64)
            out["device_status"]["cuda"] = {
                "available": True,
                "dmatrix_on_device": gpu_device_input,
                "device_flag_set": "cuda" in booster_gpu.save_config().lower(),
                "stats": gpu_stats,
            }
            out["parity"] = {
                "max_abs_delta": float(np.max(np.abs(probs["cpu"] - probs["cuda"]))),
                "mean_abs_delta": float(np.mean(np.abs(probs["cpu"] - probs["cuda"]))),
            }
            out["speedup_cuda_vs_cpu"] = round(
                cpu_stats["median_ms"] / max(gpu_stats["median_ms"], 1e-9), 3
            )
        except Exception as exc:  # noqa: BLE001
            out["device_status"]["cuda"] = {
                "available": False,
                "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            }
    else:
        out["device_status"]["cuda"] = {"available": False, "error": "CUDA unavailable"}
    gc.collect()
    return out


def _torch_workload(
    name: str,
    model_factory: Callable[[], torch.nn.Module],
    state_dict: Any,
    inputs_factory: Callable[[], tuple[torch.Tensor, ...]],
    *,
    items_per_run: int,
    repeats: int,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "model": name,
        "items_per_run": items_per_run,
        "device_status": {},
        "parity": {},
    }
    base_inputs = inputs_factory()
    outputs: dict[str, np.ndarray] = {}
    for device_name in ("cpu", "cuda"):
        if device_name == "cuda" and not torch.cuda.is_available():
            out["device_status"]["cuda"] = {"available": False, "error": "CUDA unavailable"}
            continue
        try:
            device = torch.device(device_name)
            if device_name == "cuda":
                torch.cuda.empty_cache()
                torch.cuda.reset_peak_memory_stats()
            rss_before = _rss_mb()
            model = model_factory()
            model.load_state_dict(state_dict)
            model.to(device)
            model.eval()
            inputs = [tensor.to(device) for tensor in base_inputs]

            with torch.inference_mode():
                # warmup/cold are handled by _benchmark; do one explicit cold run first
                t0 = time.perf_counter()
                _ = model(*inputs)
                if device_name == "cuda":
                    torch.cuda.synchronize()
                cold_ms = round((time.perf_counter() - t0) * 1000.0, 3)

                def run():
                    return model(*inputs)

                stats, result, _ = _benchmark(run, warmup=3, repeats=repeats, items=items_per_run)
            outputs[device_name] = result.detach().cpu().numpy().astype(np.float64).reshape(-1)
            device_info: dict[str, Any] = {
                "available": True,
                "cold_first_forward_ms": cold_ms,
                "stats": stats,
                "rss_mb_before": rss_before,
                "rss_mb_after": _rss_mb(),
            }
            if device_name == "cuda":
                device_info["vram_allocated_mb"] = round(torch.cuda.memory_allocated() / (1024 * 1024), 2)
                device_info["vram_reserved_mb"] = round(torch.cuda.memory_reserved() / (1024 * 1024), 2)
                device_info["vram_peak_allocated_mb"] = round(
                    torch.cuda.max_memory_allocated() / (1024 * 1024), 2
                )
                device_info["vram_peak_reserved_mb"] = round(
                    torch.cuda.max_memory_reserved() / (1024 * 1024), 2
                )
            out["device_status"][device_name] = device_info
            if device_name == "cuda":
                torch.cuda.empty_cache()
            gc.collect()
        except Exception as exc:  # noqa: BLE001
            out["device_status"][device_name] = {
                "available": False,
                "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            }
    if "cpu" in out["device_status"] and out["device_status"]["cpu"].get("available") and outputs.get("cpu") is not None and outputs.get("cuda") is not None:
        out["parity"] = {
            "max_abs_delta": float(np.max(np.abs(outputs["cpu"] - outputs["cuda"]))),
            "mean_abs_delta": float(np.mean(np.abs(outputs["cpu"] - outputs["cuda"]))),
        }
        out["speedup_cuda_vs_cpu"] = round(
            out["device_status"]["cpu"]["stats"]["median_ms"]
            / max(out["device_status"]["cuda"]["stats"]["median_ms"], 1e-9),
            3,
        )
    return out


def main() -> int:
    started = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "command": "python scripts/benchmark_gpu_v3.py",
        "host": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count_logical": os.cpu_count(),
            "ram_total_gb": round(psutil.virtual_memory().total / (1024**3), 2),
            "ram_available_gb": round(psutil.virtual_memory().available / (1024**3), 2),
        },
        "runtime": {
            "python": sys.version.split()[0],
            "torch": torch.__version__,
            "torch_cuda_version": torch.version.cuda,
            "cuda_available": torch.cuda.is_available(),
            "xgboost": xgb.__version__,
        },
        "workloads": {},
        "notes": [
            "Inputs for tabular scoring are held-out BAF replay rows; GNN and transformer inputs are seeded synthetic tensors (no data leakage).",
            "PyTorch cold latency is a single first forward after model load; warm stats exclude warmup runs.",
            "XGBoost timing builds a fresh DMatrix per call (XGBoost caches predictions per DMatrix object); DMatrix construction is included. CUDA timing depends on XGBoost device/DMatrix handling and is reported with device flags.",
            "Single-host laptop measurements; not production capacity and not a banking-scale guarantee.",
        ],
    }
    if torch.cuda.is_available():
        props = torch.cuda.get_device_properties(0)
        free, total = torch.cuda.mem_get_info(0)
        report["host"]["gpu"] = {
            "name": props.name,
            "compute_capability": f"{props.major}.{props.minor}",
            "vram_total_mb": round(total / (1024 * 1024), 1),
            "vram_free_mb": round(free / (1024 * 1024), 1),
            "multi_processor_count": props.multi_processor_count,
        }

    checks: dict[str, bool] = {}
    try:
        # 1) Tabular XGBoost
        df = pd.read_parquet(ROOT / "cache" / "baf" / "replay_test.parquet")
        report["workloads"]["xgboost_baf_tabular"] = _xgboost_workload(df)
        del df
        gc.collect()
        xg = report["workloads"]["xgboost_baf_tabular"]
        checks["xgboost_cpu_and_cuda"] = bool(
            xg["device_status"].get("cpu", {}).get("available")
            and xg["device_status"].get("cuda", {}).get("available")
        )
        checks["xgboost_parity"] = bool(
            xg.get("parity", {}).get("max_abs_delta", 1.0) <= 1e-4
        )

        # 2) Hybrid GNN
        gnn_ckpt = torch.load(ROOT / "ml" / "models" / "gnn_sage_gat.pt", map_location="cpu", weights_only=False)
        gnn_report = _torch_workload(
            "HybridGraphSAGEGATNet (gnn_sage_gat.pt)",
            lambda: HybridGraphSAGEGATNet(
                in_dim=int(gnn_ckpt["in_dim"]),
                hidden_dim=int(gnn_ckpt["hidden_dim"]),
                dropout=float(gnn_ckpt["dropout"]),
            ),
            gnn_ckpt["state_dict"],
            _gnn_inputs_factory(int(gnn_ckpt["in_dim"]), nodes=256),
            items_per_run=256,
            repeats=30,
        )
        gnn_report["artifact"] = "ml/models/gnn_sage_gat.pt"
        gnn_report["input"] = "seeded synthetic graph: 256 nodes x 52 features, normalized dense adjacency"
        report["workloads"]["gnn_sage_gat"] = gnn_report
        checks["gnn_cpu_and_cuda"] = bool(
            gnn_report["device_status"].get("cpu", {}).get("available")
            and gnn_report["device_status"].get("cuda", {}).get("available")
        )
        checks["gnn_parity"] = bool(gnn_report.get("parity", {}).get("max_abs_delta", 1.0) <= 1e-4)

        # 3) Temporal Transformer
        transformer_state = torch.load(
            ROOT / "ml" / "models" / "temporal_transformer.pt", map_location="cpu", weights_only=False
        )
        transformer_report = _torch_workload(
            "TransformerSequenceModel (temporal_transformer.pt)",
            lambda: TransformerSequenceModel(
                input_dim=6, d_model=64, nhead=4, num_layers=2, dim_feedforward=128, dropout=0.1
            ),
            transformer_state,
            _transformer_inputs_factory(batch=64, seq_len=32),
            items_per_run=64,
            repeats=30,
        )
        transformer_report["artifact"] = "ml/models/temporal_transformer.pt"
        transformer_report["input"] = "seeded synthetic batch: 64 sequences x 32 steps x 6 features"
        report["workloads"]["temporal_transformer"] = transformer_report
        checks["transformer_cpu_and_cuda"] = bool(
            transformer_report["device_status"].get("cpu", {}).get("available")
            and transformer_report["device_status"].get("cuda", {}).get("available")
        )
        checks["transformer_parity"] = bool(
            transformer_report.get("parity", {}).get("max_abs_delta", 1.0) <= 1e-4
        )
    except Exception as exc:  # noqa: BLE001
        report["error"] = f"{type(exc).__name__}: {exc}"

    report["verdict_checks"] = checks
    report["status"] = "PASS" if checks and all(checks.values()) else "FAIL"
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    summary = {
        "status": report["status"],
        "checks": checks,
        "evidence": str(OUTPUT),
        "speedups": {
            k: v.get("speedup_cuda_vs_cpu")
            for k, v in report["workloads"].items()
            if isinstance(v, dict)
        },
    }
    print(json.dumps(summary, indent=2))
    return 0 if report["status"] == "PASS" else 1


def _gnn_inputs_factory(in_dim: int, *, nodes: int = 256):
    def factory() -> tuple[torch.Tensor, torch.Tensor]:
        generator = torch.Generator().manual_seed(20261218)
        x = torch.randn(nodes, in_dim, generator=generator, dtype=torch.float32)
        adj = torch.eye(nodes, dtype=torch.float32)
        index = torch.arange(nodes)
        adj[index, (index + 1) % nodes] = 1.0
        adj[(index + 1) % nodes, index] = 1.0
        deg = adj.sum(dim=1).clamp(min=1.0)
        inv = deg.pow(-0.5)
        return x, adj * inv[:, None] * inv[None, :]

    return factory


def _transformer_inputs_factory(*, batch: int = 64, seq_len: int = 32):
    def factory() -> tuple[torch.Tensor]:
        generator = torch.Generator().manual_seed(20261218)
        return (torch.randn(batch, seq_len, 6, generator=generator, dtype=torch.float32),)

    return factory


if __name__ == "__main__":
    raise SystemExit(main())
