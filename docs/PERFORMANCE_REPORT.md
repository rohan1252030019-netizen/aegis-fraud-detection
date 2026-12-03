# AEGIS Performance & Concurrency Load Report

**Benchmark Script:** `scripts/load_test.py`  
**Raw Measured Artifact:** `ml/models/load_test_report.json`  
**Test Hardware:** Local Windows host (12 logical CPUs, 16 GB RAM), async ASGI load against live FastAPI + SQLite (`12` concurrent workers × `60` requests per endpoint = `420` requests total).

---

## 1. Measured Endpoint Latency & Throughput (PostgreSQL 16 & SQLite)

### PostgreSQL 16 Benchmark (WSL2 `127.0.0.1:5432`)
Executed via `python scripts/load_test.py --pg-url postgresql+asyncpg://aegis:aegis_test_password@127.0.0.1:5432/aegis_test --concurrency 8 --requests 20`:

| Endpoint | Concurrency | Requests | Errors | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Max (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `GET /health/live` | 8 | 20 | 0 | **295.19** | 6.53 | 48.59 | 53.39 | 54.59 |
| `GET /health/ready` | 8 | 20 | 0 | **104.61** | 61.04 | 77.46 | 98.21 | 103.40 |
| `GET /api/v1/analytics/overview` | 8 | 20 | 0 | **44.35** | 77.77 | 354.25 | 354.29 | 354.29 |
| `GET /api/v1/accounts?page=1&page_size=25` | 8 | 20 | 0 | **132.77** | 52.21 | 72.19 | 72.82 | 72.98 |
| `GET /api/v1/cases?page=1&page_size=25` | 8 | 20 | 0 | **122.86** | 62.36 | 72.41 | 72.53 | 72.57 |
| `GET /api/v1/graph/subgraph/L_ACC_0` | 8 | 20 | 0 | **135.43** | 54.22 | 61.82 | 68.61 | 70.31 |
| `GET /metrics` | 8 | 20 | 0 | **51.68** | 133.87 | 157.36 | 160.02 | 160.69 |

### Full Investigation Pipeline Latency (`scripts/benchmark_latency.py`)
5-run repeated scoring across 100 accounts (`docs/evaluation/latency_5run.json`):

| Metric | Median (ms) | Min (ms) | Max (ms) |
|---|---:|---:|---:|
| **Mean per-account latency** | **59.29** | 58.17 | 64.17 |
| **p50 latency** | **57.60** | 57.38 | 58.12 |
| **p95 latency** | **72.01** | 67.47 | 75.42 |
| **p99 latency** | **85.72** | 79.32 | 107.08 |

---

## 2. Bounded Graph Loader & Truncation Warnings

- **Bounded Query Limit:** `GET /api/v1/graph/subgraph/{account_id}` enforces a strict `limit` query parameter (default 100, max 500).
- **Truncation Signaling:** The route fetches `limit + 1` transactions. When the result set exceeds the limit, the response explicitly sets:
  - `"truncated": true`
  - `"warning": "Subgraph display truncated to 100 transactions to prevent memory/UI exhaustion."`
  - `"total_returned_txs": 100`
- **Memory Bounding:** In-memory graph builder `FinancialGraphEngine._build_graph` enforces `DEFAULT_MAX_EDGE_TRANSACTIONS = 50` per edge, preventing denial-of-service from high-frequency accumulator edges.

---

## 3. Bottleneck Found & Fixed During Benchmarking

- **Observed Bottleneck:** Initial load run recorded `/health/ready` at `p95 = 148,632.14 ms` (`0.2 RPS`) because synchronous Redis TCP timeouts (`1.5s`) and synchronous artifact hashing executed directly inside the async event loop.
- **Applied Fix:** Skipped blocking network Redis probes when `EXECUTION_BACKEND != "celery"`, shortened socket timeout to `0.35s`, and offloaded Redis/registry checks to `asyncio.to_thread()`.
- **Measured Result:** `/health/ready` improved from `148,632.14 ms` to `95.19 ms` p95 (`160.32 RPS`, `0%` errors).

**Scope Limitation:** This benchmark exercised in-process ASGI HTTP + SQLite; distributed multi-node PostgreSQL/Redis cluster throughput under external `k6`/`locust` load was not executed due to host Docker/Redis unavailability.
