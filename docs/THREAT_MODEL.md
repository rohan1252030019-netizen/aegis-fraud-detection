# AEGIS Threat Model & Security Architecture (STRIDE)

## 1. Scope, Assets & Trust Boundaries

### High-Value Assets
1. **Financial Ledgers & Graph Data:** Ingested accounts, counterparty relationships, transaction volumes.
2. **Investigative Dossiers:** Confidential fraud narratives, suspicion scoring, and compliance notes.
3. **Cryptographic Audit Logs:** Immutable records of investigator actions, access events, and case dispositions.
4. **Machine Learning Artifacts:** Model weights (`isolation_forest.joblib`), manifests, and baseline statistics.
5. **Authentication Credentials:** User passwords (bcrypt-hashed), signing keys, and JWT secrets.

### Trust Boundaries
- **Boundary 1 (External / Internet to Gateway):** Untrusted web browsers, malicious bots, and API clients.
- **Boundary 2 (API Gateway to Database & Broker):** Authenticated, tenant-scoped application traffic.
- **Boundary 3 (Internal Execution):** Celery background workers executing bounded subgraphs.
- **Boundary 4 (Audit Anchoring):** Internal DB hash chains anchored to external WORM / S3 Object Lock storage.

---

## 2. STRIDE Threat Analysis & Implemented Controls

| STRIDE Category | Threat Description | Attack Vector | Implemented Engineering Control | Verification Status |
|---|---|---|---|---|
| **Spoofing** | Credential stuffing or token theft to impersonate an investigator | Brute-force `/auth/login` or replaying stolen JWTs | Distributed rate limiting (Redis-backed, 5/min), bcrypt password hashing, short-lived access tokens (15m), and immediate refresh token revocation table. | ✅ **VERIFIED** (`test_auth_security.py`) |
| **Tampering** | Modifying audit events or case decisions directly in database | SQL updates or unauthorized insider edits | Per-tenant sequential SHA-256 hash chains (canonical schema v2) signed with external Ed25519 keys; signed periodic checkpoints anchored externally; offline manifest verification. | ✅ **VERIFIED** (`test_signed_audit_trail.py`) |
| **Repudiation** | Analyst denies performing an unauthorized dossier query or case closure | Malicious action without attribution | Mandatory audit event generation for logins, logouts, token refresh, case updates, and investigations with IP address and correlation ID logging. | ✅ **VERIFIED** (`test_signed_audit_trail.py`) |
| **Information Disclosure** | Cross-tenant data breach or path traversal in file uploads | Manipulating `org_id` parameters or uploading `../../etc/passwd` | Strict tenant filtering on all queries (`WHERE org_id = :org_id`); filename sanitization in `validate_upload_filename`; sensitive data redaction in audit payloads. | ✅ **VERIFIED** (`test_security_and_observability.py`) |
| **Denial of Service** | Exhausting memory via giant CSV uploads or multi-hop graph explosion | Uploading 10 GB file or running unbounded recursive 10-hop graph queries | 270 MB gateway body limit; `INVESTIGATION_MAX_TX_ROWS=25000` bounded transaction loader; Celery worker concurrency limits. | ✅ **VERIFIED** (`test_distributed_jobs.py`) |
| **Elevation of Privilege** | Read-only viewer accessing audit trails or creating administrative users | Direct requests to `/api/v1/audit/*` or `/api/v1/auth/users` | Explicit Role-Based Access Control (`DossierAuth`, `AdminAuth`); unauthorized attempts trigger global 403 `AUTHZ_DENIED` audit events. | ✅ **VERIFIED** (`test_security_and_observability.py`) |

---

## 3. Web & Client Vulnerability Defenses

1. **Cross-Site Scripting (XSS) & Content Security:**
   - Strict HTTP response headers: `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Strict-Transport-Security`.
   - HTML entity encoding via DOMPurify/sanitization library before rendering dynamic dossier evidence.
2. **CSV / Formula Injection (CSV-CWE-1236):**
   - In `apps/web/src/lib/sanitize.ts`, all exported CSV cells are checked for dangerous spreadsheet calculation prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`). Any cell starting with these characters is escaped with a prepended single quote (`'`).
3. **Path Traversal (CWE-22):**
   - Upload endpoints enforce `validate_upload_filename()` which strips path separators (`/`, `\`), null bytes, and parent directory sequences (`..`).

---

## 4. Residual Security Risks & Scope Boundaries

1. **Independent Penetration Testing:** While automated static analysis, security unit tests, and fuzzing have been executed, a formal third-party black-box penetration test has not yet been conducted.
2. **Hardware Security Modules (HSM):** Ed25519 signing keys are currently managed via environment variables and external secrets injection rather than a dedicated PKCS#11 hardware module.
3. **Database-at-Rest Encryption:** Encryption at rest is delegated to underlying host volume storage (e.g., LUKS, AWS EBS KMS encryption).
