# AEGIS v3 - Threat Model (Phase 8 event plane)

**Date:** 2026-12-18  
**Scope:** v3 event plane, service-to-service ingestion, optional projections/stores,
simulator and live monitoring.  
**Status:** Controls implemented and exercised with isolated SQLite/fake-backend
tests. Live multi-service runtime verification (Docker Compose with Neo4j,
ClickHouse, Kafka/Redpanda, live PostgreSQL/Redis) is **not performed** in this
environment and remains required before any "hardened"/"runtime verified" claim.
This document is a threat model, **not** a SOC 2, PCI DSS, ISO 27001 or other
compliance certification.

## 1. Assets and sensitive data

- Financial transaction payloads, account/counterparty/device identifiers and
  customer PII.
- Service-client credentials (`aegis_sk_...` secrets, HMAC hashes, salts).
- JWT access/refresh tokens, user credentials and RBAC roles.
- Tenant identity (`org_id`) and tenant-scoped events, features, graph,
  analytics, cases, evidence and monitoring state.
- Audit chain, checkpoints, dead-letter records and projection ledgers.
- Optional backend credentials and connection strings (Redis, Neo4j, ClickHouse,
  Kafka/Redpanda, PostgreSQL, S3/WORM anchor).

## 2. Trust boundaries

1. **User/browser to API:** JWT bearer auth; tenant derived from verified token,
   never from a request body. Live SSE uses an `Authorization` header, never a
   query-string token.
2. **Service producer/consumer to API:** service-client credentials in
   `X-AEGIS-Service-Id` / `X-AEGIS-Service-Secret` headers; tenant and scopes are
   bound to the client record.
3. **API/worker to external stores:** optional projections (Redis feature store,
   Neo4j graph, ClickHouse analytics, Kafka/Redpanda sink) are flag-gated and
   derived; SQL tables remain authoritative.
4. **API to simulator:** synthetic data is explicitly labelled and never treated
   as customer evidence; modes and pacing are bounded by settings.
5. **Operator/CLI to data:** admin/replay/rebuild/reconciliation commands are
   tenant-scoped, require explicit flags for destructive operations, and emit
   audit rows for administrative actions.

## 3. Threats and implemented controls

| Threat | Impact | Implemented control (v3) | Verification / residual risk |
| :--- | :--- | :--- | :--- |
| Cross-tenant event injection or read | Data breach / corrupt tenant state | Service clients are tenant-bound; unified ingestion ignores caller-supplied `org_id` mismatch, dead-letters mismatches, and binds envelopes to the authenticated client's `org_id`; read APIs derive tenant from JWT/service context. | Unit/API tests cover cross-tenant records and tenant isolation (`tests/test_service_ingestion_security.py`, `tests/test_live_monitoring.py`). Live multi-tenant DB verification pending. |
| Forged producer / ambient trust | Spoofed events | Service-to-service auth: random `aegis_sk_` secret shown once, salted HMAC-SHA256 digest keyed by `SECRET_KEY`, scopes `ingest:write`, `events:read`, `events:consume`, expiry/revocation/rotation; admin CRUD audited. Missing/invalid credentials get a uniform 401; insufficient scope gets 403. | `tests/test_service_ingestion_security.py` verifies secret hashing, wrong scope, expiry, uniform rejection and rate limit; fake-clocked limiter only. `SECRET_KEY` rotation invalidates existing digests (operational key management still required). |
| Secret leakage through logs, events, audit, errors | Full compromise | Secrets travel only in headers; list responses never include hashes/salts; audit payloads omit secret material; Kafka/ClickHouse/Neo4j/reconciliation errors are sanitized to exception types; dead letters store payload SHA-256 and bounded error text only. | Unit tests assert one-time reveal and absence of secret material in audit/captured responses; repository secret scan/release audit still required before release. |
| Replay / duplicate delivery | Double counting / double alerts | At-least-once outbox delivery plus `EventProcessed` idempotency ledger, deterministic producer event IDs, idempotent projections (Redis Lua marker, Neo4j MERGE, ClickHouse event-id pre-filter, monitoring unique evidence). | `tests/test_phase9_failure_drills.py` replay storm: 15 events replayed -> 15 duplicates, 0 published, ledger unchanged; rebuild replays once and is audited. |
| Poison / malformed / unknown-version event | Consumer outage | Schema registry validation; unknown/incompatible versions and malformed records go to dead letter with SHA-256 only; consumer continues other events; retries bounded with backoff. | `tests/test_service_ingestion_security.py` (mixed valid/invalid batch, secret payload not echoed), `tests/test_event_outbox*.py`. |
| Unbounded abusive ingestion | Resource exhaustion | Per-client sliding-window rate limit (`SERVICE_INGEST_RATE_LIMIT_PER_MINUTE`), bounded batch size (`UNIFIED_INGESTION_MAX_BATCH`), request body limit middleware. | API test covers 429 rate limit; production-scale load/DoS testing not performed. |
| Optional backend outage | Stuck pipeline or silent data loss | Outbox failure rolls back `event_processed` and retries; explicit `DISABLED`/`UNAVAILABLE`/`INCOMPLETE` states in health/reconciliation/UI; disabled stores are neutral; enabled-but-down stores degrade explicitly. | Failure drills cover Kafka broker, Redis, Neo4j, ClickHouse down + recovery; reconciliation reports mismatches/unavailable without raw error leakage. Live backend outage drills pending. |
| Stale or fabricated live view | Unsafe analyst decision | Live snapshot reads tenant SQL rows only; disabled/stale/empty/error states explicit; SSE bounded and sends only exception type on error; demo mode shows no synthetic live telemetry. | `tests/test_live_monitoring.py`, `apps/web/tests/unit/liveMonitoring*.test.*`, Playwright live-monitoring specs. |
| Simulator data mistaken for customer data | False evidence | Simulator runs/messages labelled synthetic; `synthetic: true`; modes bounded; durable cursor; failure stores exception class only; audit actions `SIMULATOR_*`. | `tests/test_simulator_stream.py`. |
| Autonomous financial action | Regulatory / customer harm | No payment initiation, account freeze or autonomous case closure. Continuous ML and mule monitoring produce analyst-review indicators/evidence only; transitions are explicit analyst/policy actions and reversible. | `tests/test_mule_monitoring.py`, `tests/test_continuous_ml.py`; product-level policy review still required. |
| Audit evasion / tampering | Loss of evidence | Append-only audit chain, Ed25519 signing when configured, local anchor checkpoints; admin actions (service client create/rotate/revoke, ingestion batch, replay/backfill, projection rebuild/correct) audit. | Existing audit tests + new audit assertions; reconciliation CLI is read-only (no mutation). External WORM/S3 Object Lock unavailable/unverified. |
| Supply chain / optional dependency exposure | Compromise / bloat | Kafka `aiokafka`, Neo4j driver, ClickHouse HTTP client, Redis client are lazy/optional; lightweight 16 GB profile does not require them; flags default false. | Dependency audit (`pip-audit`/`npm audit`) not run in this session; pinned dependencies should be checked in release gate. |
| PII in logs / monitoring payloads | Privacy breach | Live snapshot returns whitelisted summary fields only (no raw payload); tests assert raw payload/secrets absent; PII masking salt warning exists when unset. | Code/test level only; full log sampling and data-retention review pending. |

## 4. Security-relevant defaults and flags

- All optional v3 flags default to `false` in `apps/api/app/core/config.py` and
  `.env.example`: `UNIFIED_INGESTION_ENABLED`, `EVENT_OUTBOX_*` producers and
  consumer, `XRPL_CONTINUOUS_EVENTS_ENABLED`, `MULE_MONITORING_ENABLED`,
  `SIMULATOR_ENABLED`, `CONTINUOUS_ML_ENABLED`, `LIVE_MONITORING_ENABLED`,
  `NEO4J_*`, `CLICKHOUSE_*`, `KAFKA_ENABLED`, Redis feature flags.
- Docker Compose optional services are profile-gated (`analytics`, `streaming`);
  the default profile remains Postgres/Redis/ML/API/worker/beat/web/prometheus.
- Compose optional services require explicit `NEO4J_PASSWORD` /
  `CLICKHOUSE_PASSWORD` environment values when their profiles are enabled; no
  default credential is committed. The same required-secret pattern as the base
  `DB_PASSWORD`/`SECRET_KEY` is used. `.env.example` leaves these blank.
- TimescaleDB remains an opt-in shadow store; there is no automatic authoritative
  cutover.

## 5. Explicitly not claimed / residual risk

- No compliance certification or regulatory approval is claimed.
- No guarantee that a compromised host cannot read local data or memory.
- No exactly-once delivery claim (at-least-once + idempotent apply is the model).
- No live verification of Neo4j/ClickHouse/Redpanda/PostgreSQL/Redis security
  configuration (TLS, auth, network isolation) in this environment; Docker
  Desktop daemon was unavailable.
- No rate-limit/distributed-DoS test at production scale; limiter is in-process
  and not a global cluster quota.
- External WORM anchoring and GitHub-hosted CI checks remain unverified here.
- Threat model should be reviewed again against live deployment topology before
  any production/hardened claim.

## 6. Verification references

- `tests/test_service_ingestion_security.py` (8 tests): migration 0012,
  one-time secret hashing/audit, scope/expiry rejection, unified ingestion
  tenant binding/dedupe/dead-letter, secret payload no-leak, rebuild audit,
  HTTP auth/tenancy/rate limit, missing-header rejection.
- `tests/test_phase9_failure_drills.py` (5 tests): broker/Redis/Neo4j/ClickHouse
  down + recovery, replay storm and audited rebuild.
- `tests/test_reconciliation.py` (5 tests): explicit parity/mismatch/unavailable/
  truncated/disabled reporting and sanitized CLI errors.
- `tests/test_phase9_metrics.py` (2 tests): live metric wiring and disabled-store
  zeros.
- `docs/v3/UPGRADE_STATUS_AUDIT.md`: final evidence-based readiness re-audit.
