# AEGIS v3 — Security Model

Status: **IMPLEMENTED in working tree (unit/API/fake-backend verified); live
multi-service runtime and release hardening unverified.** Controls marked
*(existing)* are in the v2 code; *(v3)* controls are implemented behind
default-off flags and listed with their threat-model evidence in
`docs/v3/THREAT_MODEL.md`. No compliance certification is claimed.

## 1. Assets

- Transaction and entity data (highly sensitive financial/PII).
- Case files, evidence, analyst notes.
- Audit chain and checkpoints.
- Model artifacts and thresholds.
- Event stream, feature state, and projections.

## 2. Threat model (abridged)

| Threat | Impact | Control |
| :--- | :--- | :--- |
| Cross-tenant read via API | Data breach | `org_id` from auth on every query *(existing)*; event `org_id` re-validation *(v3)* |
| Event spoofing / forged producer | Corrupt state | Producer authentication + schema validation *(v3)* |
| Replay / duplicate delivery | Double counting | Idempotency by `event_id` *(v3)* |
| Poison event | Consumer outage | Versioned schema + dead-letter, no silent drop *(v3)* |
| Stale features presented as live | Wrong decision | Freshness field + explicit stale UI *(v3)* |
| Audit tampering | Loss of evidence | Hash chain + optional Ed25519 + external anchor *(existing)* |
| Insider misuse | Unauthorized action | RBAC + audit on every mutation *(existing)*; replay/rebuild audited *(v3)* |
| LLM prompt injection via evidence | Misleading narrative | Evidence-as-data prompt + claim verification + advisory label *(existing)* |
| Secret leakage | Full compromise | Env/secret store only; no secrets in events/logs *(existing + v3)* |
| Dependency compromise | Supply chain | Pinned deps + `pip-audit`/`npm audit` in CI *(existing)* |

## 3. Identity and access

- JWT access/refresh with rotation and revocation *(existing)*.
- Roles: `SUPER_ADMIN`, `ADMIN`, `INVESTIGATOR`, `ANALYST`, `VIEWER` *(existing)*.
- Tenant is derived from the authenticated principal, never from a request body.
- v3 adds service identities for producers/consumers; no shared ambient trust.
- Break-glass/admin actions are explicit, audited, and time-bounded.

## 4. Event-plane controls (v3)

1. Every envelope carries `org_id`; consumers reject events whose `org_id` does not
   match the checkpoint/tenant they are processing. Unified ingestion binds the
   authenticated service client's tenant and dead-letters mismatched records
   (SHA-256 only, no raw payload).
2. Schemas are allow-listed per `(event_type, version)`; unknown versions are
   dead-lettered.
3. Payloads are size-bounded and scanned for secret/PII patterns before persistence.
4. Replay is an audited admin action; it never mutates the original event id.
5. Projection rebuilds are idempotent and tenant-scoped.
6. Service-to-service credentials use `X-AEGIS-Service-Id` /
   `X-AEGIS-Service-Secret` headers, one-time `aegis_sk_` secrets stored only as
   salted HMAC-SHA256 digests keyed by `SECRET_KEY`, scopes
   `ingest:write|events:read|events:consume`, expiry/rotation/revocation and a
   per-client rate limit; missing/invalid credentials get a uniform 401 and
   missing scope gets 403. Admin actions are audited.
7. Optional stores/transports are flag-gated and sanitize errors; they never
   expose raw backend exception text/credentials. See `docs/v3/THREAT_MODEL.md`.

## 5. Data protection

- TLS in transit for external deployments; localhost-only binds by default.
- At-rest protection depends on the deployment (Postgres/Timescale/ClickHouse
  encryption); the repo does not claim it is enabled.
- PII masking in logs uses `AEGIS_PII_MASK_SALT` *(existing)*; a per-process random
  salt is used with a warning when unset.
- Retention: time-series retention policies *(v3)*; audit retention is a policy
  decision, not hard-coded.

## 6. LLM-specific controls *(existing)*

- Endpoint allow-list and private-network guard (SSRF).
- Bounded response size and timeouts.
- Evidence is treated as data, never instructions.
- Claims are verified against the ledger; unverified output is labelled advisory.
- `LLM_PROVIDER=none` disables the client entirely; evaluation is offline.

## 7. What is explicitly not claimed

- No SOC 2, PCI DSS, ISO 27001, or regulatory approval.
- No guarantee that a compromised host cannot read local data.
- No guarantee of exactly-once delivery (at-least-once + idempotency is the model).
- No automatic account freeze or money movement.

## 8. Verification required before "hardened" is claimed

- [x] Cross-tenant tests for API/events and unit/fake-backend tests for Redis,
  ClickHouse and Neo4j (live multi-service runtime still blocked).
- [x] Forged/unknown event version lands in dead letter, consumer continues
  (`tests/test_service_ingestion_security.py`, `tests/test_event_outbox*.py`).
- [x] Replay twice produces identical projection state
  (`tests/test_phase9_failure_drills.py` replay storm + `rebuild_projection`).
- [x] Secret scan of event payloads/ingestion dead-letter path; **full repository
  secret scan + dependency audit output not yet run** (`[ ]`).
- [ ] Dependency audit output attached to release evidence.
- [x] Threat model reviewed against the implemented flags:
  `docs/v3/THREAT_MODEL.md`; exact-deployment live security review still pending.
