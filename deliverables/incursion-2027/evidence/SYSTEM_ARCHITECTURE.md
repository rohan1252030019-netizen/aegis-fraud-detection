# AEGIS (`v2.0.0`) — System Architecture

---

## 1. Deployment & Container Topology (7 Services)

```mermaid
flowchart LR
    U["Operator Browser (:3000)"] --> W["aegis_web (Next.js 16.5.0 / Node 22)"]
    W --> A["aegis_api (FastAPI / Uvicorn :8000)"]
    A --> P[("aegis_postgres (PostgreSQL 16 + pgvector)")]
    A --> R[("aegis_redis (Redis 7 Broker & Rate Limit)")]
    A -. "Transactional Outbox Dispatch" .-> WK["aegis_worker (Celery concurrency=2)"]
    B["aegis_beat (Lease Reclaim & Dispatch)"] --> P
    B --> R
    WK --> P
    WK --> R
    M["aegis_migrate (Alembic head, Exit 0)"] --> P
    A --> AN[("audit_anchors Volume")]
    WK --> AN
```

- **Local Standalone Mode:** FastAPI serves `127.0.0.1:8000` with leased in-process asyncio investigation execution (`EXECUTION_BACKEND=local`) backed by PostgreSQL 16 or SQLite (`sqlite+aiosqlite`).
- **Distributed Compose Mode:** `docker-compose.yml` orchestrates `postgres`, `redis`, `migrate`, `api`, `worker`, `beat`, and `web` across persistent named volumes (`postgres_data`, `redis_data`, `audit_anchors`, `uploads_data`).

---

## 2. 12-Stage Investigation Execution Pipeline (`ml/pipeline_stages.py`)

Each investigation executes inside `AegisPipelineOrchestrator.run_account_investigation` (`apps/api/app/services/pipeline_orchestrator.py`):

1. `DATA_INGESTION` — Bounded 1-hop / 2-hop subgraph loading (`transaction_loader.py`) capping row explosion per account.
2. `PREPROCESSING` — Canonical column normalization, timestamp parsing (`UTC`), deduplication (`ml/preprocessing/`).
3. `TEMPORAL_ANALYSIS` — Velocity burst, structuring near thresholds, rapid pass-through (`0.85 <= ratio <= 1.15`), dormancy bursts (`ml/temporal/engine.py`).
4. `TRANSFORMER_INFERENCE` — Experimental `TemporalTransformerEngine`; **explicitly excluded from composite fusion** unless promoted (`NOT_PROMOTED` when test `PR-AUC < 0.50`).
5. `BEHAVIORAL_ANALYSIS` — 8-feature Isolation Forest anomaly detector (`ml/behavioral/detector.py`) with SHA-256 verification.
6. `GRAPH_CORRELATION` — Directed `NetworkX` conduit bridge, circular ring, fan-in/fan-out, and `GraphIntelligenceV2` correlation (`ml/graph/`).
7. `SHAP_EXPLANATION` — `TreeExplainer` per-feature attributions + strict additivity check (`additivity_error == 0.0`).
8. `FORMAL_VERIFICATION` — Deterministic rule checks grounding claims against observed transaction ledger fields.
9. `THREAT_MEMORY` — Cosine vector similarity against tenant-scoped & clearly tagged `SYNTHETIC_SEED` historical patterns (`ml/threat_memory/store.py`).
10. `EVIDENCE_FUSION` — Dual reporting: V1 breakdown (`UNVALIDATED_RISK_INDEX`) alongside V2 `EvidenceFusionV2` weighting `ChampionDetector` (`52` V2 causal features + validation calibration + OOD feature-envelope gate) and dynamic missing-layer redistribution / `ABSTAIN_HUMAN_REVIEW` escalation.
11. `OLLAMA_INVESTIGATION` — Advisory narrative synthesis via SSRF-protected local HTTP client (`ml/llm/client.py`) or deterministic fallback (`UNVERIFIED`).
12. `FINAL_DOSSIER` — Persisted `Investigation`, `Account` risk update, `AuditEvent`, and multi-format report export.

---

## 3. Core Database Schema (`apps/api/app/models/` + Alembic `0003_threat_memory_table`)

- **Identity & Auth:** `organizations`, `users`, `revoked_tokens`
- **Operational Telemetry:** `accounts`, `transactions`, `alerts`, `cases`, `investigations`, `ingestion_jobs`
- **Distributed Reliability:** `investigation_jobs` (lease owner/expiry, attempt count, cancel state), `job_outbox` (transactional outbox dispatch ledger)
- **Cryptographic Audit:** `audit_events` (per-org monotonic `sequence_num`, `prev_hash`, `event_hash`, Ed25519 `signature`, `key_id`, `signed_at`), `audit_checkpoints` (signed sequence tail anchors)
- **MLOps & Memory:** `model_lifecycle_records`, `threat_memory_patterns`
