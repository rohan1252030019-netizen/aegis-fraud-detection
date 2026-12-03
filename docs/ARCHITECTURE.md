# AEGIS Architecture & Engineering Blueprint

## 1. Runtime Topology & System Context

AEGIS is an enterprise fraud detection and anti-mule intelligence platform with dual-mode deployment:
1. **Lightweight Local Mode:** In-memory job execution with thread leases, SQLite database with unified types, and local audit verification.
2. **Distributed Production Mode:** Next.js UI, FastAPI API gateway, Celery distributed workers, Redis broker & rate-limiter, PostgreSQL 16 state store, and Ed25519 external audit anchoring.

```mermaid
flowchart TD
    subgraph Client Tier
        UI[Next.js 14 Web Console]
        DESK[Electron Desktop Shell]
        CLI[Admin & Audit CLI Tools]
    end

    subgraph Ingress & Gateway Tier
        NGINX[Reverse Proxy / Ingress]
        API[FastAPI Gateway :8000]
        RL[Redis Distributed Rate Limiter]
        SEC[Security Headers & Body Size Guard]
    end

    subgraph Background Execution Tier
        OUTBOX[(PostgreSQL job_outbox)]
        BROKER[(Redis Broker :6379)]
        CELERY[Celery Worker Fleet]
        BEAT[Celery Beat Scheduler]
        LOCAL_WORKER[In-Process Leased Worker]
    end

    subgraph Data & Persistence Tier
        PG[(PostgreSQL 16 Primary)]
        ALEMBIC[Alembic Migration Engine]
        ANCHOR[External WORM / S3 Audit Anchors]
    end

    subgraph Multi-Layer Analytics Engine
        LOADER[Bounded Subgraph Loader]
        PIPE[Pipeline Orchestrator]
        TEMPORAL[Temporal Rules Engine]
        BEHAVIORAL[Isolation Forest Anomaly Engine]
        GRAPH[NetworkX Graph Correlator]
        SHAP_ENG[SHAP TreeExplainer & Fidelity]
        VERIFY[Evidence Grounding Gate]
        MEMORY[Threat Memory Store]
        FUSION[Evidence Fusion Engine]
        CALIB[Platt / Isotonic Calibrators]
    end

    subgraph Observability & Operations
        PROM[Prometheus Scraper :9090]
        JSON_LOG[Structured JSON Logger]
        HEALTH[Liveness / Readiness / Startup Probes]
    end

    UI -->|JWT REST + Correlation ID| NGINX
    DESK --> UI
    CLI --> API
    NGINX --> API

    API --> SEC
    SEC --> RL
    RL --> BROKER
    API --> PG
    API --> OUTBOX
    API --> HEALTH
    API --> PROM
    API --> JSON_LOG

    OUTBOX -.->|Transactional Dispatch| BROKER
    BROKER --> CELERY
    CELERY --> LOADER
    LOCAL_WORKER --> LOADER
    LOADER --> PIPE

    PIPE --> TEMPORAL
    PIPE --> BEHAVIORAL
    PIPE --> GRAPH
    PIPE --> SHAP_ENG
    PIPE --> VERIFY
    PIPE --> MEMORY
    PIPE --> FUSION
    FUSION --> CALIB

    PIPE --> PG
    API --> ANCHOR
```

---

## 2. Distributed Investigation & Outbox Engine

To prevent silent job loss during API crashes, worker crashes, or broker downtime, AEGIS implements a **PostgreSQL-authoritative transactional outbox pattern** paired with atomic worker leases.

```mermaid
sequenceDiagram
    participant User as Investigator
    participant API as FastAPI Gateway
    participant DB as PostgreSQL 16
    participant Outbox as job_outbox
    participant Redis as Redis Broker
    participant Worker as Celery Worker
    participant Engine as Analytics Pipeline

    User->>API: POST /cases/{id}/investigate/{account}
    Note over API,DB: Single Atomic Transaction
    API->>DB: INSERT INTO investigations (status=PENDING)
    API->>DB: INSERT INTO investigation_jobs (status=PENDING)
    API->>Outbox: INSERT INTO job_outbox (event_type=INVESTIGATION_SUBMITTED)
    API->>DB: INSERT INTO audit_events (INVESTIGATION_STARTED)
    DB-->>API: Transaction Committed

    alt Celery Mode Active
        API->>Redis: Enqueue execute_investigation(job_id)
        Redis->>Worker: Dispatch task
    else Local Fallback Mode
        API->>Worker: Dispatch to threadpool with worker lease
    end

    Worker->>DB: UPDATE investigation_jobs SET status=RUNNING, worker_id=X, lease_expires_at=NOW()+30s WHERE status IN (PENDING,QUEUED) RETURNING id
    Note over Worker,DB: Atomic Lease Claim
    loop Heartbeat (Every 10s)
        Worker->>DB: UPDATE investigation_jobs SET lease_expires_at=NOW()+30s WHERE id=job_id AND worker_id=X
    end

    Worker->>Engine: run_account_investigation()
    Engine-->>Worker: Dossier & Evidence Bundle
    Worker->>DB: UPDATE investigations SET status=COMPLETED, dossier=...
    Worker->>DB: UPDATE investigation_jobs SET status=COMPLETED
    Worker->>DB: INSERT INTO audit_events (INVESTIGATION_COMPLETED)
    Worker->>Outbox: UPDATE job_outbox SET status=DELIVERED WHERE job_id=X
```

### Finite State Machine
- `PENDING` -> `QUEUED` -> `RUNNING` -> `COMPLETED`
- `RUNNING` -> `RETRYING` (Transient error, exponential backoff)
- `RUNNING` -> `FAILED` (Permanent error or max retries exceeded)
- `RUNNING` -> `CANCEL_REQUESTED` -> `CANCELLED` (Cooperative cancellation)
- `PENDING` / `RUNNING` -> `INTERRUPTED` (Worker lease expired or dead worker detected)

---

## 3. Cryptographically Verifiable Audit Trail Architecture

AEGIS employs a per-tenant, sequentially ordered SHA-256 hash chain upgraded with:
1. **Canonical JSON Serialization (Schema v2):** Strict key sorting, UTF-8 normalization, microsecond ISO-8601 timestamps, and recursive sensitive-data redaction.
2. **PostgreSQL Concurrency Guard:** Synchronized appends via `pg_advisory_xact_lock(hashtext(org_id))` preventing sequence collisions and race conditions.
3. **Ed25519 Asymmetric Signatures:** High-speed asymmetric signing of every audit event and periodic checkpoint using keys loaded securely via environment variables (`AUDIT_SIGNING_PRIVATE_KEY`).
4. **Periodic Checkpoint Sealing:** Accumulative chain summaries anchored locally (`apps/api/audit_anchors/`) and optionally pushed to external WORM storage / S3 Object Lock.
5. **Offline Manifest Verification:** Standalone Python script `scripts/verify_audit_manifest.py` verifying full chain integrity, gap absence, and signature validity without database connectivity.

```mermaid
flowchart LR
    subgraph Event Generation
        EVT[Audit Event Created] --> REDACT[Recursive Redaction: PII/Keys]
        REDACT --> CANON[Canonical JSON Serialization v2]
    end

    subgraph Concurrency & Hashing
        LOCK[pg_advisory_xact_lock org_id] --> SEQ[Allocate Sequence N+1]
        CANON --> HASH["Hash(Sequence + PrevHash + EventBytes)"]
        SEQ --> HASH
    end

    subgraph Asymmetric Signing
        HASH --> ED25519[Ed25519 Sign with Private Key]
        ED25519 --> DB[(audit_events Table)]
    end

    subgraph Checkpointing & Anchoring
        DB --> CHK[Signed Periodic Checkpoint]
        CHK --> MANIFEST[Exportable Verification Manifest]
        MANIFEST --> WORM[External WORM / S3 Anchor]
    end
```

---

## 4. Multi-Layer Detection & Calibrated Fusion Architecture

AEGIS enforces strict scientific rigor across its detection layers:
- **Temporal Rules:** Sliding-window burst, rapid movement, structuring, and turnover detection.
- **Behavioral Isolation Forest:** 8-feature unsupervised anomaly detection trained on non-circular behavioral features.
- **Graph Correlator:** Bounded 1-hop/2-hop subgraph ingestion avoiding OOM, computing fan-in, fan-out, conduit, cycle, and shared-device patterns.
- **Threat Memory:** Pattern similarity against verified prior typologies.
- **Temporal Transformer:** Refused in serving (`MISSING_METADATA`) until explicitly promoted with validated checkpoint.
- **Evidence Fusion Engine:** Computes an evidence-weighted composite score explicitly labeled `score_type="UNVALIDATED_RISK_INDEX"`. Uncalibrated raw scores are never misrepresented as probabilities in production serving.

```mermaid
flowchart TD
    TX[Bounded Account Transactions] --> T_ENG[Temporal Rules]
    TX --> B_ENG[Isolation Forest]
    TX --> G_ENG[Graph Correlator]
    TX --> M_ENG[Threat Memory]

    T_ENG -->|Temporal Evidence| FUSION[Evidence Fusion Engine]
    B_ENG -->|Behavioral Evidence| FUSION
    G_ENG -->|Graph Evidence| FUSION
    M_ENG -->|Memory Matches| FUSION

    subgraph Explainability & Validation
        B_ENG --> SHAP[SHAP TreeExplainer]
        SHAP --> FIDELITY[Fidelity Suite: Additivity / Insertion / Deletion]
    end

    subgraph Fusion Outputs
        FUSION --> RISK[Composite Risk Index 0-100]
        FUSION --> COV[Coverage Ratio]
        FUSION --> DIS[Layer Disagreement std]
        FUSION --> MISS[Missing Layers Report]
        FUSION --> STAT[Calibration Status: UNAVAILABLE]
    end
```

---

## 5. Security & Isolation Architecture

- **Tenant Isolation:** Every table features `org_id` with foreign key cascade to `organizations`. Every query, mutation, and audit chain is strictly scoped to the authenticated caller's tenant.
- **Authentication & Rotation:** Access tokens (15m TTL) signed with HS256/RS256; Refresh tokens (7d TTL) tracked in database and revoked immediately upon rotation.
- **Role-Based Access Control (RBAC):** Hierarchical roles (`VIEWER`, `ANALYST`, `INVESTIGATOR`, `ADMIN`). Audit trails and user administration are restricted from `VIEWER` roles.
- **Security Ingress:**
  - Strict HTTP security headers (`Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Strict-Transport-Security`).
  - Request body size limiter (capped at 270 MB to permit legitimate 250 MB bulk CSV ingestion while blocking memory exhaustion).
  - Rate limiting on `/auth/login` (5/min per IP/email) and `/auth/refresh` (30/min) with Redis backend.
  - Path traversal validation rejecting directory separators and relative navigation in upload filenames.
  - Global 403 `AUTHZ_DENIED` security auditing.
