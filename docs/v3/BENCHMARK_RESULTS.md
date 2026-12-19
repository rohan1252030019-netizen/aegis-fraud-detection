# AEGIS v3 - Benchmark Results

All numbers come from dated raw evidence files in `docs/v3/evidence/`; none are copied from
prior reports. Hardware/dataset caveats are in each raw JSON.

## 1. SQLite laptop profile event plane (`2026-12-18-v3-event-plane-benchmark.json`)

Host: Windows 11, 12 logical / 8 physical CPU, 15.71 GiB RAM (5.07 GiB available), Python
3.12.14, SQLite 3.53.1; deterministic synthetic transactions only; Kafka/Neo4j/ClickHouse/
Redis/ML flags off.

| Operation | n | median | p50 | p95 | max |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Unified ingestion cold first batch (25 events, ms) | 7 | 185-214 | 185-214 | 244-391 | 244-391 |
| Unified ingestion warm second batch (25 events, ms) | 7 | 142-185 | 142-185 | 244-370 | 244-370 |
| Simulator tick (ms) | 8 | 258-268 | 264-279 | 392-801 | 392-801 |
| Consumer single-event limit=1 (ms) | 40 | 85-87 | 85-87 | 122-127 | 182-242 |
| Consumer batch drain limit=25 (ms) | 8 | 950-1518 | 990-1558 | 1294-2000 | 1294-2000 |

Latest run: 200 continuous simulator events in 8 ticks, 217 outbox rows (incl. audit),
217 published, 0 duplicates/failed/dead-letter; combined apply avg/max 39.5/234 ms; batch
throughput 25.2 events/s. (Values vary run-to-run; exact samples are in the JSON.)

## 2. Live stack benchmark (`2026-12-18-live-stack-benchmark.json`)

Host: 16 GB Windows laptop; disposable PostgreSQL 16.14, Redis 7.4.9, Neo4j 5-community
(heap 512m) containers + real ML inference service (`uvicorn src.api.app:app`), API on
:8000; synthetic non-fraud transactions; 100 transactions total (20 warm-up + 4x20 measured;
200 accounts, 306 outbox events including scoring/audit events; 100 SCORED decisions, 0
dead letters; feature store/Neo4j OPERATIONAL).

- HTTP unified ingestion: batch latency median 725 ms / p50 758 ms / p95 836 ms (4 events
  batches of 20); measured throughput 31.0 events/s accepted (excluding warm-up).
- Outbox drain with Redis+Neo4j+real ML: 306 claimed/published, 16 rounds; round latency
  median 1,365 ms / p50 1,507 ms / p95 8,201 ms / max 8,623 ms; apply avg 157.2 ms / max
  2,140 ms; aggregate throughput 6.27 outbox events/s (includes scoring + audit events).

## Caveats

Single-host laptop + disposable containers; not production capacity, not a 1,000 TPS claim.
Nearest-rank percentiles over small samples. No licensed/customer datasets or GPU benchmark.
Earlier baseline evidence (`event_outbox_benchmark.*`, PG/Redis/Timescale evidence) remains
in this directory.
