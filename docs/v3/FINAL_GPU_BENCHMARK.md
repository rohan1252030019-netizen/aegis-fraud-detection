# AEGIS v3 - Final GPU Benchmark (H-09)

**Date:** 2026-12-18  
**Script:** `scripts/benchmark_gpu_v3.py`  
**Raw evidence:** `docs/v3/evidence/2026-12-18-gpu-benchmark-v3.json` (log: `docs/v3/evidence/logs-2026-12-18/gpu-benchmark-v3.log`)  
**Result:** PASS - all three real model workloads ran on both CPU and CUDA with parity checks passing.

## Host and runtime

| Item | Value |
| :--- | :--- |
| GPU | NVIDIA GeForce RTX 4050 Laptop GPU (compute capability 8.9, 20 SMs, 6140.5 MiB VRAM) |
| Runtime | Python 3.12.14, PyTorch 2.14.1+cu126 (CUDA 12.6), XGBoost 3.4.1 |
| Host | Windows 11 laptop, 12 logical CPUs, 16 GB RAM (shared with unrelated containers; free RAM ~1.9-2 GB during phase) |
| Inputs | BAF held-out replay rows for XGBoost; seeded synthetic tensors for GNN and transformer (no customer data) |

## Results

| Workload | CPU median | CUDA median | CPU throughput | CUDA throughput | Speedup | Parity max abs delta | CUDA VRAM (allocated / reserved peak) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| XGBoost BAF tabular, 20,000 rows x 40 features (fresh DMatrix per call) | 86.50 ms (p95 95.07) | 36.92 ms (p95 43.47) | 231,218 rows/s | 541,713 rows/s | 2.34x | 1.19e-07 | n/a (XGBoost pool not exposed via torch) |
| HybridGraphSAGEGATNet (`ml/models/gnn_sage_gat.pt`), 256 nodes x 52 features | 4.15 ms (p95 5.03) | 3.46 ms (p95 5.70) | 61,754 nodes/s | 73,953 nodes/s | 1.20x | 5.07e-06 | 8.5 MB / 22.0 MB |
| Temporal Sequence Transformer (`ml/models/temporal_transformer.pt`), batch 64 x 32 steps x 6 features | 11.23 ms (p95 17.03) | 2.98 ms (p95 3.23) | 5,698 seq/s | 21,506 seq/s | 3.77x | 1.19e-07 | 8.6 MB / 24.0 MB |

Cold first-run notes: CUDA cold starts include lazy kernel/module loading (GNN first forward
893.8 ms vs warm 3.46 ms; transformer 116.4 ms vs warm 2.98 ms), so serving processes
should warm up before latency SLOs are measured. XGBoost timing includes fresh DMatrix
construction; an earlier run that reused one DMatrix was discarded because XGBoost 3.4.1
caches per-DMatrix predictions and produced impossibly low timings.

## Interpretation and limits

- CUDA gives a real 2.3x speedup for the BAF XGBoost bundle and 3.8x for the transformer
  batch workload on this laptop; the small GNN graph (256 nodes) is launch-latency bound
  and only ~1.2x faster on GPU.
- VRAM use for these small serving models is tiny (tens of MB); 6 GB VRAM is far more than
  enough for the current checkpoint sizes. Memory for the full test harness/API is dominated
  by host RAM and the unrelated containers on this laptop, not the models.
- Measurements are single-host laptop numbers, not production GPU capacity or a latency SLO
  guarantee. No model was trained during this benchmark and no production data was used.
- The benchmark uses synthetic/held-out inputs only; values should be re-measured on the
  approved staging GPU host before capacity planning.
