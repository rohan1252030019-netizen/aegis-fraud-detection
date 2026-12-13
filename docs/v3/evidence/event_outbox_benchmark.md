# Event outbox benchmark (Phase 1b)

Generated: 2026-12-13T05:49:49.822520+00:00  
Commit: `1bbfecb561a26bc5c1cab2d463ff9580c4663237`  
Platform: Windows-11-10.0.26300-SP0 · Python 3.13.14 · SQLite 3.50.4

Real `persist_transactions` path on a throw-away SQLite database, 20,000 rows per run, batch size 1,000, 7 repeats per mode, CPU only.

| Metric | Events off | Events on |
| :--- | ---: | ---: |
| Rows written + commit, median | 4,079 ms | 4,356 ms |
| — row/batch persistence only | 4,017 ms | 4,289 ms |
| — final commit | 72 ms | 76 ms |
| Rows written + commit, p95 | 5,240 ms | 4,725 ms |
| Rows / second (median) | 4,903 | 4,591 |
| Event rows written | 0 | 21 |
| Event types | – | ingestion.batch.persisted, ingestion.job.completed |
| Database size | 13.13 MB | 13.12 MB |
| Consumer drain (all events) | n/a | 858 ms |

Paired median delta (on − off, same repeat): **+341 ms** (**+8.3%** of write time). The individual paired deltas were +22, +418, -895, +341, +362, +219, +515 ms, which is the same order as the run-to-run spread of this host — so the whole-path delta is dominated by write noise, not by the events.

The signal is the isolated measurement instead: writing the same 21 events into an otherwise empty transaction costs **134.95 ms** (median of 7 runs), i.e. **6.426 ms/event** and **585 bytes/event** on disk.

> Runs are interleaved (off, on, off, on, …) so disk warm-up and machine
> drift affect both modes; the paired deltas are reported in the JSON.

## Policy projection for the 1.36M-row ledger

- Batches at this batch size: 1,361
- Events with the 100-event cap: **101**
- Events if one per row: 1,360,747
- Amplification vs per-row: 0.00007422 (about 1 event per 13,473 rows)
- Estimated event-write time at 6.43 ms/event: **0.6 s** for the capped policy vs **2.4 h** if one event were written per row

> Timings are for this Windows host and SQLite (the laptop profile), not a
> Postgres/Timescale cluster. They show the relative cost of the outbox on
> the same machine and dataset, which is what the phase needed to decide the
> batch policy; absolute numbers will differ on other hardware.
