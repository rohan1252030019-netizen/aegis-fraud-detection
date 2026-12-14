# Event outbox benchmark (Phase 1b)

Generated: 2026-12-14T15:07:16.949404+00:00  
Commit: `e2ea88b866428c420bbfb4f670adfccde5da2697`  
Platform: Windows-11-10.0.26300-SP0 · Python 3.13.14 · SQLite 3.50.4

Real `persist_transactions` path on a throw-away SQLite database, 20,000 rows per run, batch size 1,000, 5 repeats per mode, CPU only.

| Metric | Events off | Events on |
| :--- | ---: | ---: |
| Rows written + commit, median | 6,131 ms | 7,983 ms |
| — row/batch persistence only | 5,939 ms | 7,913 ms |
| — final commit | 104 ms | 83 ms |
| Rows written + commit, p95 | 8,270 ms | 8,209 ms |
| Rows / second (median) | 3,262 | 2,505 |
| Event rows written | 0 | 21 |
| Event types | – | ingestion.batch.persisted, ingestion.job.completed |
| Database size | 13.10 MB | 13.13 MB |
| Consumer drain (all events) | n/a | 589 ms |
| Consumer throughput | n/a | 36 events/s |
| Consumer apply latency, avg / max | n/a | 26.726 / 46.549 ms |

Paired median delta (on − off, same repeat): **+1,399 ms** (**+22.8%** of write time). The individual paired deltas were +1,399, -154, +1,990, -61, +2,017 ms, which is the same order as the run-to-run spread of this host — so the whole-path delta is dominated by write noise, not by the events.

The signal is the isolated measurement instead: writing the same 21 events into an otherwise empty transaction costs **181.92 ms** (median of 5 runs), i.e. **8.663 ms/event** and **585 bytes/event** on disk.

> Runs are interleaved (off, on, off, on, …) so disk warm-up and machine
> drift affect both modes; the paired deltas are reported in the JSON.

## Policy projection for the 1.36M-row ledger

- Batches at this batch size: 1,361
- Events with the 100-event cap: **101**
- Events if one per row: 1,360,747
- Amplification vs per-row: 0.00007422 (about 1 event per 13,473 rows)
- Estimated event-write time at 8.66 ms/event: **0.9 s** for the capped policy vs **3.3 h** if one event were written per row

> Timings are for this Windows host and SQLite (the laptop profile), not a
> Postgres/Timescale cluster. They show the relative cost of the outbox on
> the same machine and dataset, which is what the phase needed to decide the
> batch policy; absolute numbers will differ on other hardware.

## Lifecycle producers and consumer drain

Alert, case and investigation transitions at 50 transitions per kind, each committed in its own transaction with its audit entry:

| Transition | Cost per transition |
| :--- | ---: |
| Alert ack / resolve | 34.482 ms |
| Case status change (with reopen) | 52.353 ms |
| Investigation requested + started + completed | 160.468 ms |

The run produced **377 outbox rows** (100 audit events plus domain events) and the consumer drained them at **25 events/s** with **39.403 ms** average and **207.304 ms** worst-case idempotent apply. Dead-lettered during the drain: 0.
