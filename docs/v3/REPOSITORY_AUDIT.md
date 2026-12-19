# AEGIS v3 — Repository Audit (Phase 0)

Status: **VERIFIED baseline inventory**
Date: 2026-12-13
Auditor: implementation agent (evidence collected from the working tree, not from prior docs)
Base commit: `cc7ccee` + audit-fix branch commits (see `IMPLEMENTATION_TRACKER.md`)

This document answers one question: *what actually exists today, and what must change
before AEGIS can honestly claim the v3 event-driven, continuous-intelligence
architecture.* It does not repeat marketing claims from the README.

---

## 1. Method

- Read the tree, configuration, migrations, routers, services, ML entrypoints, and UI routes.
- Booted the gateway on system Python 3.13 and the ML service on `.venv` Python 3.12.
- Measured live endpoints against the local 1.3M-row SQLite ledger.
- Ran the web checks and the audit-fix regression tests.
- Searched for every v3 dependency (`kafka`, `neo4j`, `clickhouse`, `timescale`,
  `redpanda`, `debezium`, `faust`, `confluent`) and recorded absences as facts.

Nothing in this document is inferred from a roadmap or a filename alone.

---

## 2. Repository shape

| Path | Role | Evidence |
| :--- | :--- | :--- |
| `apps/api` | FastAPI gateway, SQLAlchemy async, Alembic, Celery worker, audit chain | `app/main.py`, 53 `@router` endpoints across `app/api/v1/*.py` |
| `apps/web` | Next.js 16 console, 13 routes | `src/app/**/page.tsx` |
| `src` | ML training/serving package and `src/api` FastAPI on :8080 | `src/api/app.py` exposes `/health`, `/score`, `/score-batch`, `/schema`, `/replay-samples`, `/clusters` |
| `ml` | Preprocessing, pipeline stages, threat memory, LLM client | `ml/pipeline_stages.py`, `ml/threat_memory/store.py` |
| `config` | Canonical 12-stage pipeline definition | `config/pipeline_stages.json` |
| `models` | Trained artifacts per dataset (joblib/pt) | `models/{baf,ibm_aml,ieee_cis,paysim}/…` |
| `tests` | 65 backend test modules | `tests/test_*.py` |
| `docs` | Prior audit/limitation material | `docs/audit/FULL_SYSTEM_AUDIT.md`, `docs/final/KNOWN_LIMITATIONS.md` |
| `scripts` | Dev/ops launchers and verification utilities | `scripts/dev.ps1`, `scripts/run_local.ps1` |

Version string: `VERSION` = `2.0.0`. The tree is therefore v2-era code, not a partial v3.

---

## 3. Runtime matrix (verified)

| Component | Interpreter / image | Notes |
| :--- | :--- | :--- |
| Gateway + Celery | system Python **3.13**, `apps/api/requirements.txt` | FastAPI 0.166, SQLAlchemy 2.1, asyncpg, redis, celery |
| ML pipeline + `src/api` | `.venv` Python **3.12**, root `requirements.txt` | FastAPI 0.139, SQLAlchemy 2.0, pandas/numpy/torch pins |
| Web | Node.js 20+, Next.js 16 | `apps/web/package.json` |
| Local DB | SQLite `apps/api/aegis.db` | 1.36M transactions, 1.17 GB at audit time |
| Compose DB | `pgvector/pgvector:pg16` | Postgres 16 + pgvector, **not** TimescaleDB |
| Queue | Redis 7 + Celery | `docker-compose.yml`: redis, worker, beat |
| Local Docker | **not running** (`dockerDesktopLinuxEngine` pipe absent) | Compose stack was not exercised in this audit |

The two Python environments are intentional and incompatible. Installing
`apps/api/requirements.txt` into `.venv` downgrades the ML stack. The README now says so.

---

## 4. What exists and works today

### 4.1 Ingestion and investigation
- CSV/JSON upload, client-side size guard, server-side 250 MB limit, filename and
  parse validation (`apps/api/app/api/v1/accounts_transactions.py`).
- `/upload/validate` returns a schema report (`valid: false` plus
  `missing_required_columns`, mappings, inferred types, preview) — not a 422.
- Large uploads become background `IngestionJob`s with real progress; small uploads
  run synchronously.
- One shared pipeline: `ingestion_jobs.run_ingestion_pipeline is
  ingestion_pipeline.run_ingestion_pipeline`, and the orchestrator instance is shared
  with cases (enforced by `tests/test_threat_memory_b6.py`).
- 12 canonical stages: ingestion, preprocessing, temporal rules, Transformer,
  Isolation Forest, graph correlation, SHAP, formal verification, threat memory,
  fusion, case creation, reporting (`config/pipeline_stages.json`).

### 4.2 Intelligence components (present, with honest limits)
- **Transformer**: `src/models/transformer.py`, wired as `TRANSFORMER_INFERENCE`;
  the pipeline definition itself labels it experimental and *not used in the fused score*.
- **Isolation Forest**: behavioral outlier stage with SHAP attribution.
- **Graph correlation**: fan-in/fan-out, pass-through and cycle checks; marked
  experimental/unproven for performance claims in the stage definition.
- **Threat memory**: persisted patterns and tenant isolation.
- **Ollama**: optional LLM provider; `LLM_PROVIDER=none` is the default.
- **Models**: tabular artifacts for BAF, IBM AML, IEEE-CIS, PaySim, plus a GNN
  checkpoint for IBM AML. Model artifacts are not committed as “metrics”.

### 4.3 Security and governance (present)
- JWT auth, refresh rotation/revocation, roles `SUPER_ADMIN/ADMIN/INVESTIGATOR/ANALYST/VIEWER`.
- Redis-backed sliding-window login/refresh limiting with in-process fallback.
- Hash-linked audit chain, optional Ed25519 signatures, local-file anchoring,
  admin-only checkpoint/export, chain verification endpoint.
- PII masking salt setting; per-process random salt with a warning when unset.
- No code path auto-freezes an account or moves money. Actions are analyst-driven.

### 4.4 Web console
13 routes: dashboard, alerts, accounts, transactions, cases, graph, models, audit,
health, data-import, batch-scoring, live-scoring, login. Vitest unit suite and
Playwright smoke/RBAC suites exist. The 422 array-detail crash is fixed and covered
by `tests/e2e/validation-errors.spec.ts`.

---

## 5. Data model and migrations

Eight Alembic revisions (`0001`–`0008`): baseline, production hardening, threat
memory, XRPL cursors, tenant uniqueness, JA3, ML scored events, case ML evidence.
Core tables include organizations/users, accounts/transactions, cases/alerts,
ingestion jobs, audit events, ML scored events, threat memory, investigation jobs
and outbox.

There is **no** hypertable, continuous aggregate, retention policy, compression
policy, Kafka topic/consumer table, Neo4j projection state, or ClickHouse schema.

---

## 6. Gaps against the v3.0 mandate

| v3 requirement | Current state | Gap severity |
| :--- | :--- | :--- |
| Event-driven backbone (Kafka or equivalent) | Celery + Redis task queue only; no Kafka/Redpanda client, topic, or consumer | **Blocker** |
| TimescaleDB time-series store | Postgres 16 + pgvector; plain `transactions` table | **Blocker** |
| Redis online feature store / stateful profiles | Redis used for rate limiting and Celery; no feature keys, TTL profiles, or streaming aggregates | High |
| Neo4j graph projection | In-process graph analytics only; Neo4j appears only in research docs | High |
| ClickHouse analytics | None | High |
| Continuous simulator / live stream | Replay samples and CSV batches only; no continuous generator or clock | **Blocker** |
| Stateful investigations across events | Per-request/per-job analysis; no long-lived entity state machine | High |
| Live monitoring UI | Batch/replay UI; no stream health, lag, or live entity timeline | High |
| Security hardening for event plane | Auth/RBAC/audit exist for HTTP; no service-to-service auth, schema registry, or event-level tenancy enforcement | High |
| Observability for streaming | Structured logs and health endpoints; no lag/consumer/feature-freshness SLOs | Medium |
| Benchmarks with reproducible evidence | Prior reports exist; no v3 streaming latency/throughput benchmark | **Blocker for claims** |
| Windows / RTX 4050 6 GB / 16 GB RAM runnable | Current stack runs; Kafka+Neo4j+ClickHouse+Timescale together would exceed a 16 GB laptop unless profiled/optional | **Constraint** |

Absence evidence: repository-wide search found **zero** references to Kafka,
ClickHouse, Timescale, Redpanda, Debezium, Faust, or Confluent outside research prose.

---

## 7. Constraints and risks

1. **Docker was unavailable at audit time (2026-12-13).** Any v3 service that
   requires a container could not then be verified end-to-end without starting
   Docker Desktop. It was later started and the Phase 1b 9-service Compose stack
   was verified on 2026-12-16 (`evidence/2026-12-16-phase1b-compose-closure.md`).
   The implementation still keeps an explicit "single-node / laptop" profile and
   a degraded-but-honest mode.
2. **Two Python environments.** Event/streaming code added to the gateway must not
   pull ML pins into 3.13, and vice versa.
3. **Model artifacts and datasets are immutable** for this work; no retraining or
   metric rewriting is allowed to make a benchmark look better.
4. **The local SQLite ledger is 1.17 GB.** Drift computation already takes ~22 s;
   any new per-request scan must be bounded or cached.
5. **GPU:** 6 GB RTX 4050, shared with other desktop processes. CUDA matmul failed
   during the audit when memory was contended (`cudaErrorUnknown`). Tests must be
   able to run CPU-only; GPU is an optimization, not a correctness requirement.
6. **Compliance:** the repository must not claim SOC 2, PCI, or regulatory approval.
   The audit chain and RBAC are controls, not certifications.

---

## 8. Verification baseline

| Check | Result |
| :--- | :--- |
| Gateway boot (Python 3.13, :8000/:8011) | 200 `/health` |
| ML service boot (`.venv` 3.12, :8080) | healthy; `/score` exercised in prior tests |
| Drift first call vs cached | 22,271 ms → 7 ms (same tenant, 10-min TTL) |
| Offline ML reads | one attempt each, ~2.0–2.5 s, HTTP 503 (no retry storm) |
| Web `tsc --noEmit` | pass |
| Web `eslint` | 0 errors (warnings only) |
| Web `vitest` | pass |
| Web `next build` | pass |
| Playwright (demo) | smoke/RBAC pass; new 422 tests pass |
| Backend `pytest` | see tracker; full suite is the remaining gate |
| Audit fixes 1–9 | implemented and committed on `fix/audit-findings-v1` |

---

## 9. Readiness verdict

**NOT READY for any v3.0 claim.** The repository is a solid v2 batch/replay
financial-crime console with real ML, RBAC, and an audit chain. It has no event
backbone, no time-series store, no graph database, no columnar analytics store, and
no continuous simulator. v3 must be built as additive, feature-flagged slices that
leave the working v2 paths intact.

The first safe slice is **contracts + outbox**, not a database swap: define the
event envelope, persist an outbox row in the existing database, and prove that a
consumer can replay events without changing any existing route. Timescale, Kafka,
Neo4j and ClickHouse then attach to that contract behind flags.
