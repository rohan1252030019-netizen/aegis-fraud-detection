# AEGIS Security Audit

**Scope:** local repository and runtime. No external penetration testing was performed.  
**Date:** 2026-11-30

---

## 1. Implemented Controls

| Control | Status | Evidence |
|---|---|---|
| No anonymous access | ✅ | Every route requires a bearer token; no dev bypass. |
| Password hashing | ✅ | Native bcrypt; 12–72 byte policy. |
| JWT expiration | ✅ | `exp`, `iat`, `type`, `jti` on every token. |
| Refresh token rotation | ✅ | Old `jti` persisted as revoked on every refresh. |
| Session revocation | ✅ | `revoked_tokens` table; checked on every authenticated request. |
| Logout | ✅ | Revokes access and optional refresh token. |
| RBAC | ✅ | Explicit `require_roles` per endpoint. |
| Tenant isolation | ✅ | `tenant_scope` / `require_org`; UUID org scoping. |
| Brute-force protection | ✅ | Per client+email limiter, 5 attempts / 60 s (configurable). |
| Input validation | ✅ | Pydantic models, schema adapter, filename validation. |
| SQL injection | ✅ | SQLAlchemy parameterised queries. |
| Upload traversal | ✅ | Filename rejects separators, `..`, null bytes. |
| Upload size limit | ✅ | 250 MB streaming guard. |
| Credential leakage in logs | ✅ | Database URL redaction. |
| Sensitive data in LLM | ✅ | LLM disabled by default; local Ollama only. |
| Fail-closed verification | ✅ | Ungrounded dossiers withheld. |
| Tamper-evident audit trail | ✅ | Per-tenant SHA-256 hash chain; `/audit/verify` recomputes every link. |

---

## 2. Fixed Vulnerabilities

### SEC-01 — Broken password hashing (Critical)

`passlib` + `bcrypt` incompatibility caused every hash/verify to raise. Fixed by
using `bcrypt` directly and enforcing the 72-byte limit explicitly.

### SEC-02 — Refresh token replay (High)

Refresh tokens were not invalidated after rotation. Fixed with `jti` +
`revoked_tokens` + rotation.

### SEC-03 — No login throttling (High)

Unlimited password attempts. Fixed with an in-process limiter.

### SEC-04 — Static “immutable ledger” claim (Medium)

Health endpoint claimed immutability that did not exist. Fixed to
`RuleBasedLedgerGrounded` / `immutable_ledger: false`.

### SEC-05 — Database URL could leak credentials (Medium)

Health output could expose the full URL. Fixed with userinfo redaction.

### SEC-06 — No audit trail for security and investigation actions (High)

Login attempts, token rotation, ingestion, investigation lifecycle and case
decisions had no durable, verifiable record. Fixed with a per-tenant SHA-256
hash chain (`audit_events`) and `/audit/events` + `/audit/verify`. This is
tamper-evident, not immutable: the chain is not signed or externally anchored,
and full database write access can rewrite it. Recorded as a residual risk.

### SEC-07 — Investigation jobs vanished on restart (Medium)

A restarted API returned 404 for in-flight jobs and left no record of the
failure. Fixed by persisting job snapshots to `investigation_jobs` and marking
orphaned PENDING/RUNNING jobs `INTERRUPTED` at startup. Execution remains an
in-process task, so a job must still be re-run after interruption.

---

## 3. Residual Risks

| Risk | Severity | Mitigation / Next step |
|---|---|---|
| In-process rate limiter | Medium | Use Redis when running multiple workers. |
| JWT revocation lookup per request | Low | Cache revoked JTIs; short access-token TTL. |
| SQLite file permissions | Medium | Restrict ACLs; use PostgreSQL in production. |
| No CSRF tokens | Low | API is bearer-token based; browser console uses `Authorization` header. |
| No dependency CVE scan in CI | Medium | Add `pip-audit` / Dependabot. |
| Secrets in `.env` | Medium | Use a secret manager; `.env` is git-ignored. |
| LLM prompt injection | Medium | Ledger verification + fail-closed gate; no external provider by default. |
| Electron shell unsigned | Medium | Code-sign before distribution. |
| Audit chain can be forged with full DB write access | Medium | Restrict DB ACLs; ship the chain head to append-only/WORM storage or sign entries with a key outside the database. Not implemented. |
| Single-process job recovery | Medium | Run one API worker, or add an external queue with per-worker leases before scaling out. |

---

## 4. Threat Model Summary

See `docs/THREAT_MODEL.md`.

---

## 5. Security Test Evidence

- `tests/test_security_b5.py` — no anonymous access, RBAC, tenant scoping.
- `tests/test_auth_security.py` — bcrypt, rotation, revocation, brute-force limit.
- `tests/test_database_config.py` — credential redaction, pool configuration.
- `tests/test_ingestion_and_history.py` — filename traversal rejection.
- `tests/test_audit_and_jobs.py` — hash-chain verification, tamper/deletion detection, tenant isolation, durable job state, restart recovery and cancel/worker race.
