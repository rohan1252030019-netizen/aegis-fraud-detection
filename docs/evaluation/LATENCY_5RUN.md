# AEGIS Latency Benchmark (5 runs)

Generated: 2026-11-30 20:12:20 UTC  
Window: V3 test, 100 accounts / 20 mules  
Repetitions: 5  
Platform: `Windows-11-10.0.26300-SP0`  
CPU count: 12  
Memory (GB): 16.87  
Python: 3.13.14  

> These are per-account wall-clock measurements from one shared dev machine.
> No real-time, sub-100 ms or production SLA claim is made.

## Process context

* Other processes running during the benchmark: **True**
* Note: A process is counted as active if it used >0.5% CPU over a 1 s sample.
* `System Idle Process` (pid 0): 1022.9% CPU
* `python.exe` (pid 23072): 37.1% CPU
* `Antigravity.exe` (pid 22220): 32.3% CPU
* `vmmemWSL` (pid 19936): 28.3% CPU
* `Antigravity.exe` (pid 15864): 13.7% CPU

## Aggregate per-account latency (ms)

| Statistic | Median across 5 runs | Min | Max |
| :--- | ---: | ---: | ---: |
| Mean | 59.29 | 58.17 | 64.17 |
| p50 | 57.59 | 57.38 | 58.12 |
| p95 | 72.01 | 67.47 | 75.42 |
| p99 | 85.72 | 79.32 | 107.08 |

## Per-run values (ms)

| Run | Accounts | Mean | p50 | p95 | p99 | Context build (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 100 | 64.17 | 57.38 | 75.42 | 107.08 | 55.26 |
| 2 | 100 | 59.29 | 57.87 | 68.38 | 79.92 | 56.98 |
| 3 | 100 | 59.15 | 57.45 | 72.81 | 85.81 | 61.96 |
| 4 | 100 | 59.80 | 58.12 | 72.01 | 85.72 | 49.53 |
| 5 | 100 | 58.17 | 57.59 | 67.47 | 79.32 | 56.56 |

`n` is the number of scored accounts in the run. Context build is measured
once per run and is not included in the per-account percentiles.
