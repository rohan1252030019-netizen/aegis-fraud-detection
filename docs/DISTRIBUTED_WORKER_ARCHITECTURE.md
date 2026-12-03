# AEGIS Distributed Worker & Investigation Engine Architecture

**Implementation Files:** `apps/api/app/models/job.py`, `apps/api/app/services/job_store.py`, `apps/api/app/services/transaction_loader.py`, `apps/api/app/services/investigation_manager.py`, `apps/api/app/worker/celery_app.py`, `apps/api/app/worker/tasks.py`.

---

## 1. Architectural Choice: Celery + Redis with PostgreSQL Authoritative State

AEGIS uses **Celery + Redis** as the volatile task transport with **PostgreSQL (`investigation_jobs` + `job_outbox`)** as the sole authoritative state store:
- Jobs are persisted to `investigation_jobs` (`PENDING`) and `job_outbox` (`PENDING`) **inside the same database transaction** before Celery dispatch.
- If Redis is unreachable at submission, the job stays durably queued in `job_outbox` for automatic retry by `aegis.sweep_outbox_and_leases`.
- In single-node local development where `EXECUTION_BACKEND=auto` and Redis is absent, `InvestigationJobManager` falls back cleanly to an explicitly labeled `"local"` async leased runner sharing the exact same `claim_job_lease` / `finalize_job_with_lease` state machine.

```mermaid
sequenceDiagram
    participant API as FastAPI API
    participant PG as PostgreSQL (jobs + outbox)
    participant Redis as Redis Broker
    participant Worker as Celery Worker

    API->>PG: INSERT investigation_jobs(PENDING) + job_outbox(PENDING)
    API->>Redis: dispatch_pending_outbox() -> send_task
    API-->>PG: UPDATE status=QUEUED, job_outbox=DISPATCHED
    Redis->>Worker: Deliver task (acks_late=True)
    Worker->>PG: claim_job_lease() [atomic WHERE]
    loop Heartbeat every 15s
        Worker->>PG: renew_job_lease(lease_token)
        PG-->>Worker: ok=False if cancelled or expired
    end
    Worker->>PG: Persist Investigation + AuditEvent
    Worker->>PG: finalize_job_with_lease(COMPLETED)
```

---

## 2. Lifecycle State Machine

Valid statuses (`apps/api/app/services/job_store.py`):
`PENDING -> QUEUED -> RUNNING -> COMPLETED`  
Recoverable / failure paths: `RETRYING`, `CANCEL_REQUESTED`, `CANCELLED`, `FAILED`, `INTERRUPTED`.

- **Atomic Leases & Duplicate-Delivery Guard:** `claim_job_lease()` uses an atomic conditional `UPDATE` checking `status IN ('PENDING','QUEUED','RETRYING')` or expired `lease_expires_at < now`, issuing a unique `lease_token`. Competing workers never double-execute.
- **Cancelled-Job Resurrection Protection:** `finalize_job_with_lease()` inspects `cancel_requested` and `lease_token`; a worker completing concurrently after cancellation transitions cleanly to `CANCELLED`, never `COMPLETED`.
- **Transient vs Permanent Retries:** `TransientJobError` / `TimeoutError` / `ConnectionError` retry with exponential backoff up to `max_retries`; `PermanentJobError` / `ValueError` or exhausted retries move immediately to `FAILED` (`dead_lettered=True`).
- **Bounded Subgraph Loading:** `load_account_subgraph_transactions()` loads only the target account's 1-hop/2-hop neighborhood up to `INVESTIGATION_MAX_TX_ROWS` (default `25,000`), preventing full-org DataFrame OOMs.
