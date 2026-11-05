# AEGIS Latency Benchmark (5 runs)

Generated: 2026-11-05 19:00:16 UTC  
Window: V3 test, 900 accounts / 228 mules  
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
* `System Idle Process` (pid 0): 1074.8% CPU
* `svchost.exe` (pid 4476): 41.4% CPU
* `python.exe` (pid 11992): 31.2% CPU
* `System` (pid 4): 16.8% CPU
* `WindowsTerminal.exe` (pid 9208): 7.5% CPU

## Aggregate per-account latency (ms)

| Statistic | Median across 5 runs | Min | Max |
| :--- | ---: | ---: | ---: |
| Mean | 34.09 | 32.15 | 35.29 |
| p50 | 33.95 | 31.78 | 36.14 |
| p95 | 48.33 | 45.30 | 49.82 |
| p99 | 56.31 | 54.37 | 60.98 |

## Per-run values (ms)

| Run | Accounts | Mean | p50 | p95 | p99 | Context build (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 900 | 34.69 | 33.95 | 49.51 | 60.98 | 382.61 |
| 2 | 900 | 34.09 | 34.34 | 47.84 | 55.21 | 292.38 |
| 3 | 900 | 35.29 | 36.14 | 49.82 | 56.31 | 317.47 |
| 4 | 900 | 32.15 | 31.78 | 45.30 | 60.71 | 170.16 |
| 5 | 900 | 32.87 | 33.79 | 48.33 | 54.37 | 373.89 |

`n` is the number of scored accounts in the run. Context build is measured
once per run and is not included in the per-account percentiles.
