# AEGIS v3 — Benchmark and Evidence Protocol

Status: **ACTIVE**. Event-plane evidence exists for Phase 1/1b (see
`evidence/event_outbox_benchmark.*`); the other benchmark scripts are still
design-stage and have not produced v3 evidence. Any number in a README, deck, or
post must be traceable to a file under `docs/v3/evidence/` produced by one of the
scripts named here, on the hardware named here.

## 1. Why this document exists

The repository has examples of impressive-looking numbers that were produced
under different conditions (different dataset, different hardware, different
split). v3 forbids that: a metric is published only with its dataset, split,
hardware, commit and raw output.

## 2. Reference hardware (the constraint we must design for)

| Component | Target |
| :--- | :--- |
| OS | Windows 11 (also Linux CI) |
| CPU | 8-core laptop class |
| RAM | 16 GB |
| GPU | NVIDIA RTX 4050 Laptop, 6 GB VRAM |
| Disk | NVMe SSD |

Design rule: the **core** profile and the default test suite must run on this
machine with no GPU requirement. GPU-only work (Transformer training, large GNN
epochs) must degrade to CPU or a documented "not run" — never a crash.

## 3. Datasets and splits

| Dataset | Role | Rule |
| :--- | :--- | :--- |
| Synthetic generator (v3/v5) | dev + unit tests | never used for headline metrics |
| BAF | fraud benchmark | fixed seed, documented split |
| PaySim | fraud benchmark | fixed seed, documented split |
| IEEE-CIS | fraud benchmark | time split, no leakage |
| IBM AML (HI-Small) | AML benchmark | account-level split |
| Public real-world set | external validity | disclosed provenance |

Frozen rules:
1. Train/test split is **time-based** where timestamps exist, and **disjoint by
   account** otherwise. A split that shares accounts across train and test is
   leakage and is rejected.
2. Thresholds are selected on validation only.
3. Evaluation never retrains the deployed artifact; any refit is labelled
   `train-window refit` (enforced by `tests/test_evaluation_protocol.py`).
4. Evaluation narration is offline (`use_llm=False`), so a local LLM cannot make
   a benchmark nondeterministic.

## 4. Metrics

- Ranking: PR-AUC, ROC-AUC, precision@k, recall@k for investigator capacity.
- Operating point: precision, recall, F1 at the deployed threshold, plus the
  confusion matrix.
- Calibration: Brier score and reliability curve.
- Stability: bootstrap 95% confidence intervals.
- Latency: p50/p95/p99 for realtime scoring and batch throughput (rows/s).
- Cost proxy: investigations per analyst-hour is **not** measured by this system
  and must not be claimed.

`reports/model_comparison.csv` and `models/` are frozen inputs for v3 work; v3
docs cite them, they are never rewritten to make a new claim.

## 5. Procedures

### 5.1 Pipeline evaluation (offline)
```
python scripts/evaluate_pipeline.py
```
Produces metrics + bootstrap CIs + generated report. Must run with
`LLM_PROVIDER=none` or the offline path; the harness already forces
`use_llm=False`.

### 5.2 Latency and load
```
python scripts/benchmark_latency.py
python scripts/load_test.py
```
Report p50/p95/p99, error rate, and the concurrency used. A latency number
without concurrency is not a result.

### 5.3 Endurance / reliability
```
python scripts/verify_endurance_reliability.py
```
Must show recovery after a forced component restart and no unbounded memory
growth over the run window.

### 5.4 Event-plane benchmarks (v3, Phase 1/1b)
```
python scripts/benchmark_event_outbox.py --rows 20000 --batch-size 1000 --repeat 5 --transitions 50
```
Measures, on a throw-away SQLite database:
- ingestion `persist_transactions` with events on/off (interleaved repeats,
  median/p95, paired deltas kept even when noise-dominated),
- isolated outbox-write cost and bytes per event,
- alert / case / investigation lifecycle transition cost including the audit
  entry and the event, committed per transition,
- a full consumer drain: throughput, per-event apply latency and dead letters.

Backlog/lag recovery and replay behaviour are covered by
`tests/test_event_outbox_recovery.py` and `tests/test_event_outbox_lifecycle.py`
(stale claim reclaim, retry exhaustion, dead letter, redelivery idempotency,
graceful-shutdown release). A live broker run was completed on 2026-12-15 with
Redis 7.0.15 in WSL2 and Celery 5.6.3: 14/14 scenarios, 40.5 events/s for a
500-event burst, P50/P95/P99 7,722.9 / 12,083.0 / 12,312.3 ms, a mid-batch crash
recovered in 1.51 s, graceful restart in 7.631 s, 0 dead letters in normal drains;
see `evidence/2026-12-15-live-broker.md`. Those SQLite numbers are not Postgres
results.

PostgreSQL was verified separately on real PostgreSQL 16.16 in WSL2 (isolated
verification database, direct VM IP, `ssl=disable`). Migration/schema, rollback,
`FOR UPDATE SKIP LOCKED` claiming, stale-lease recovery, tenant scope, retry
backoff/dead letters, connection termination recovery, 4-worker projection
correctness, and 500/1,000/5,000/10,000-event decompositions (producer
persistence, queue wait, consumer execution, end-to-end latency, RSS/CPU, queue
depth) are recorded in `evidence/2026-12-15-postgresql-verification.md` with raw
JSON. A separate live PostgreSQL + Redis/Celery suite is recorded in
`evidence/2026-12-15-live-pg-redis-celery.md`. SQLite baselines are kept in a
separate file (`evidence/2026-12-15-sqlite-bench.json`) and are not compared as a
Postgres result. Event-plane throughput is not financial scoring throughput.

The **Docker Compose topology was verified on 2026-12-16** on Docker Desktop
(server 29.9.3, Compose 5.7.0) in an isolated project: 9 services started,
migrations reached `0009_event_outbox`, API/ML/Web/Prometheus/Redis health checks
passed, a real producer event drained through beat + worker via Redis in 1.867 s
with 0 dead letters, and PostgreSQL/Redis/outbox state survived restart and
`down`/`up`; see `evidence/2026-12-16-phase1b-compose-closure.md`. WSL2 evidence
from 2026-12-15 remains separate (not Compose). The scenario harness sources are
copied under `evidence/harness/` and the raw JSON results are in `evidence/`.


## 6. Evidence file format

Every run writes `docs/v3/evidence/<date>-<name>.md` plus raw logs/JSON:

```yaml
commit: <sha>
date: <ISO-8601>
hardware: <cpu/ram/gpu/os>
dataset: <name, version, split>
command: <exact command>
environment: <profile, flags>
results:
  pr_auc: <value>
  p95_ms: <value>
notes: <caveats, failures, skipped work>
```

No evidence file, no number.

## 7. Known invalid claims (do not repeat)

- Copying metrics from a paper or another repo.
- Reporting the best seed only, without the distribution.
- Reporting latency measured with an empty database.
- Presenting synthetic-data results as production performance.
- Claiming exactly-once delivery.
- Claiming regulatory compliance of any kind.

## 8. Acceptance for VERIFIED

- [ ] `evaluate_pipeline.py` runs offline and writes a report with CIs.
- [ ] `benchmark_latency.py` and `load_test.py` produce p95 and error rate on the
      reference hardware.
- [x] Event-plane backlog/lag/replay evidence exists for Phase 1/1b:
      `evidence/event_outbox_benchmark.md` (producer/consumer cost) plus the
      recovery and lifecycle tests (backlog recovery, replay idempotency).
- [x] Every published number links to an evidence file: the tracker's Phase 1b
      numbers cite `evidence/event_outbox_benchmark.{md,json}`.

