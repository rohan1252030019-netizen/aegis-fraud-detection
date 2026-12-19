# AEGIS v3 - Architecture

Status: implemented working tree (uncommitted) with live-stack verification on disposable
services; production deployment still requires environment-specific hardening. See
`ARCHITECTURE_V3.md` for the longer design history and `FINAL_COMPLETION_REPORT.md` for the
latest independent re-audit.

## System context

```mermaid
flowchart LR
  U[Analyst browser<br/>Next.js 16] -->|JWT HTTPS/SSE| A[FastAPI API]
  S[Service producers] -->|X-AEGIS-Service-Id/Secret| A
  A -->|authoritative SQL| P[(PostgreSQL 16)]
  A -->|durable jobs| R[(Redis 7)]
  W[Celery worker / local worker] --> P
  W --> R
  A -->|optional shadow| T[(TimescaleDB)]
  W -->|outbox projections| F[(Redis feature store)]
  W -->|outbox projections| N[(Neo4j 5)]
  W -->|outbox projections / backfill| C[(ClickHouse 24.8)]
  W -->|optional sink| K[(Redpanda / Kafka)]
  A --> ML[ML inference service]
  W --> ML
  A --> O[Prometheus metrics]
  W --> O
```

## Event and projection data flow

```mermaid
sequenceDiagram
  participant Producer as Service/UI producer
  participant API as FastAPI
  participant PG as PostgreSQL
  participant Outbox as Outbox consumer
  participant Redis as Redis features
  participant Neo as Neo4j graph
  participant CH as ClickHouse
  participant ML as ML service
  participant Live as Live monitoring
  Producer->>API: transaction / event batch (tenant-bound)
  API->>PG: validate + Transaction/Account rows + EventOutbox (one tx)
  Outbox->>PG: claim PENDING with lease
  Outbox->>Redis: atomic Lua idempotent feature update
  Outbox->>Neo: MERGE projection / checkpoint
  Outbox->>CH: append event/score (optional)
  Outbox->>ML: score_transaction (fast path)
  ML-->>Outbox: score / threshold / risk band
  Outbox->>PG: decision + alert (+ optional deep job)
  Outbox->>PG: mark PUBLISHED + idempotency ledger
  Live->>PG: tenant-scoped snapshot / timeline / SSE
```

## Deployment profiles

```mermaid
flowchart TB
  subgraph Core[Default profile - 16 GB laptop]
    PG2[postgres pgvector] --- API2[api]
    RD2[redis] --- WK2[worker + beat]
    ML2[ml-service] --- API2
    WEB2[web]
  end
  subgraph Analytics[Optional profile: analytics]
    TS[TimescaleDB override] 
    N4[Neo4j 5]
    CH2[ClickHouse 24.8]
  end
  subgraph Streaming[Optional profile: streaming]
    RP[Redpanda]
  end
  subgraph Observability[Optional profile: observability]
    PR[Prometheus]
  end
```

Optional services are never required by the default profile. TimescaleDB stays a shadow
store with no automatic authoritative cutover. All v3 feature flags default `false`.
