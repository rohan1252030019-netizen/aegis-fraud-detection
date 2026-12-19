# Phase 9 v3 event-plane benchmark (SQLite laptop profile)

Generated: 2026-12-18T12:43:44.400488+00:00  
Commit: `296ef8decba6ce2388cc9786d1930ea541b30800`  
Command: `python scripts/benchmark_v3_event_plane.py --repeat 7 --events 200 --batch-size 25 --single-samples 40`

## Environment and dataset

- Platform: Windows-11-10.0.26300-SP0 (AMD64), processor: Intel64 Family 6 Model 154 Stepping 3, GenuineIntel
- CPU logical/physical: 12 / 8
- RAM total/available at start: 15.71 / 5.10 GiB
- Python 3.12.14, SQLite 3.53.1
- Dataset: deterministic synthetic transaction dictionaries generated in-script (**synthetic, not customer or licensed data**).
- Profile: throw-away SQLite database; Kafka/Neo4j/ClickHouse/Redis/continuous ML flags off.
- Percentile method: nearest-rank index over the collected samples (small sample; p95 is a host-specific smoke indicator, not a statistically robust tail claim)

## Unified ingestion (`ingest_records`, includes audit + commit)

Batch size: **25** events; repeats: **7**.

| Phase | median | p50 | p95 | max |
| :--- | ---: | ---: | ---: | ---: |
| Cold first batch (ms) | 274.8 | 274.8 | 395.0 | 395.0 |
| Warm second batch (ms) | 141.7 | 141.7 | 243.9 | 243.9 |

Cold outcome schema: `{"accepted": 25, "dead_lettered": 0, "duplicates": 0, "outcome": "SUCCESS"}`  
Warm outcome schema: `{"accepted": 25, "dead_lettered": 0, "duplicates": 0, "outcome": "SUCCESS"}`

## Simulator ticks and outbox consumer drain

Simulator run: mode `continuous`, requested **200** events, emitted **200** in **8** ticks; outbox rows created (including audit events): **217**.

| Operation | n | median | p50 | p95 | max |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Simulator tick (ms) | 8 | 257.99 | 264.20 | 392.00 | 392.00 |
| Consumer single-event (`limit=1`, ms) | 40 | 85.14 | 85.29 | 122.34 | 241.90 |
| Consumer batch drain (`limit=25`, ms) | 8 | 950.34 | 990.49 | 1293.57 | 1293.57 |

Consumer totals across single-event + batch phases: published **217**, duplicates **0**, failed **0**, dead-lettered **0**; combined apply latency avg/max **39.539 / 234.000 ms**; batch-phase throughput **25.2 events/s**; final statuses `{"PUBLISHED": 217}`.

Single-event phase: `{"apply_ms_avg": 48.025, "apply_ms_max": 93.0, "dead_lettered": 0, "duplicates": 0, "failed": 0, "published": 40}`  
Batch phase: `{"apply_ms_avg": 37.621, "apply_ms_max": 234.0, "dead_lettered": 0, "duplicates": 0, "failed": 0, "published": 177}`

> These are single-host Windows/SQLite laptop-profile measurements on synthetic data.
> They are not PostgreSQL/Timescale/Kafka/Neo4j/ClickHouse capacity claims and not customer evidence.
