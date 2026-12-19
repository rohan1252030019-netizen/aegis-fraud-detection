# AEGIS v3 - Final Performance Report (H-13)

**Date:** 2026-12-18  
**Scripts / evidence:**
- Sustained staged TPS: `scripts/benchmark_sustained_v3.py` -> `docs/v3/evidence/2026-12-18-sustained-tps-benchmark.json` (log: `docs/v3/evidence/logs-2026-12-18/sustained-tps-benchmark.log`)
- Event-plane laptop baseline: `2026-12-18-v3-event-plane-benchmark.json` / `.md`
- Prior live-stack benchmark: `2026-12-18-live-stack-benchmark.json`
- ML batch scoring throughput: `2026-12-18-model-validation-v3.json`

## Profile and method

- Throw-away SQLite database in WAL mode (`synchronous=NORMAL`) per stage; real
  `ingest_records` unified-ingestion path and real `consume_outbox` consumer, with
  Redis/Neo4j/ClickHouse/Kafka/ML/continuous-ML disabled (the lightweight laptop profile).
- Deterministic synthetic records only. Each accepted transaction writes its Transaction/Account
  rows and enqueues **two** outbox rows (`transaction.ingested` and `audit.event.appended`);
  outbox metrics cover both rows.
- Process-level warm-up (first ingest 56.25 ms) and optional CUDA/torch import warming were done
  before measured stages so stage 0 is not penalized by one-time startup overhead.
- Each stage paced arrivals at the target TPS for 4 s, then drained the backlog to zero
  (45 s timeout). A target counts as sustained only if accepted == offered, zero failures/dead
  letters, outbox drained to zero with zero lost rows, and achieved producer TPS >= 95% of target.
- Hardware: 16 GB Windows laptop (12 logical CPUs), shared with unrelated containers; no GPU
  inference in this profile (VRAM 0 MB).

## Sustained staged results

| Target TPS | Offered / Accepted | Outbox rows published / expected | Produce elapsed | Achieved produce TPS | Drain elapsed | Achieved drain TPS | Ingest p50 / p95 / p99 ms | Backlog max | Final pending | Sustained? |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| 10 | 40 / 40 | 80 / 80 | 3.95 s | 10.13 | 0.75 s | 107.02 | 29.3 / 85.7 / 139.8 | 30 | 0 | YES |
| 25 | 100 / 100 | 200 / 200 | 4.08 s | 24.54 | 1.96 s | 102.10 | 28.7 / 60.8 / 96.2 | 150 | 0 | YES |
| 50 | 200 / 200 | 400 / 400 | 6.05 s | 33.08 | 4.00 s | 100.08 | 28.6 / 37.6 / 64.7 | 350 | 0 | NO |
| 100 | 400 / 400 | 800 / 800 | 12.56 s | 31.85 | 7.95 s | 100.61 | 28.7 / 48.9 / 101.0 | 750 | 0 | NO |
| 250 | 1000 / 1000 | 2000 / 2000 | 31.28 s | 31.97 | 20.16 s | 99.22 | 28.5 / 56.5 / 90.6 | 1950 | 0 | NO |

- **Zero event loss / zero failures / zero dead letters in every stage**; every stage drained
  to zero pending (outbox rows lost = 0).
- **Supported sustained rate (verified):** **10 and 25 target TPS** on this laptop/SQLite
  single-event profile; highest staged sustained target = **25 TPS**.
- **Beyond ~33 TPS offered**, the producer plateaued (single-event ingest commits ~28.5 ms p50
  => ~35 TPS theoretical ceiling) and backlog grew linearly; the consumer drained batches at
  ~100 outbox rows/s (batch=50, ~0.5 s per tick), which is ~50 transactions/s equivalent, so
  backlog would eventually drain but the arrival rate was not sustained in real time.
- **1000 TPS is NOT supported or claimed** on this profile. Also, 10 TPS only passed after
  startup warm-up; without warm-up the cold process showed ~5 s of one-time import overhead.
- Process RSS stayed ~611-616 MB and CPU averaged ~39-41% during measured stages; VRAM 0 MB
  (no GPU work in this profile). Consumer tick p50 ~0.49-0.50 s; p95 ~0.50-0.57 s.

## Other benchmark references

- **Batch event-plane baseline** (`2026-12-18-v3-event-plane-benchmark.json`): unified ingestion
  batch of 25 events took median 141.7 ms warm (vs 274.8 ms cold) on SQLite; simulator ticks
  and outbox drain timings are recorded there. Batch ingestion is substantially faster than
  single-event pacing because it amortizes commit cost - production ingestion should use
  bounded batches (<= `UNIFIED_INGESTION_MAX_BATCH`).
- **Model scoring throughput** (`2026-12-18-model-validation-v3.json`): full replay-window
  batch scoring on CPU took 628 ms for 96,843 BAF rows (~154k rows/s), 9.4 s for 764,739
  IBM AML rows (~82k rows/s), 7.1 s for 88,581 IEEE-CIS rows (~12.5k rows/s) and 1.1 s for
  955,744 PaySim rows (~846k rows/s). These are offline full-batch numbers, not per-request
  latency SLOs.
- **GPU inference** (`FINAL_GPU_BENCHMARK.md`): XGBoost BAF 2.34x and transformer 3.77x
  faster on CUDA vs CPU; GNN small graph 1.20x.

## Bottlenecks and recommendations

1. **SQLite single-writer + per-event commit** is the dominant producer bottleneck for
   single-event ingestion; use batch ingestion and PostgreSQL on staging for higher
   concurrency, then re-benchmark (no extrapolated claim).
2. **Outbox consumer batch size / poll interval** limits drain to ~100 outbox rows/s in this
   configuration; tune batch size and worker concurrency on staging.
3. Cold-start overhead (~5 s first import) and lazy model/service initialization must be
   excluded via warm-up or readiness checks in staging SLOs.
4. Synthetic single-host numbers are not a production capacity guarantee; staging must run
   target-concurrency load tests with PostgreSQL, Redis, ML service and optional stores enabled
   within approved hardware budgets.
