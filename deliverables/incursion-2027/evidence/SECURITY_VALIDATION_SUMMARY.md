# AEGIS (`v2.0.0`) — Security Validation Summary (INCURSION 2027)

*Note: Automated security scans reduce known-pattern exposure; they do not establish absolute or complete security.*

---

## 1. Security Control Verification Matrix

| Control Category | Implementation Files | Verification Evidence & Observed Result |
|---|---|---|
| **Strict JWT Auth (`PyJWT==2.15.1`)** | `apps/api/app/core/security.py`, `apps/api/app/core/config.py`, `apps/api/app/core/dependencies.py` | Rejects `alg="none"`, enforces `algorithms=["HS256"]`, `issuer="aegis"`, `audience="aegis-api"`, `require=["exp","iat","sub","iss","aud"]`, refresh-token rotation + `RevokedToken` DB revocation (`test_auth_security.py`, `dast_baseline_report.json`). |
| **RBAC & Tenant Isolation** | `apps/api/app/core/dependencies.py`, `apps/api/app/api/v1/*.py` | 4-role RBAC (`VIEWER` denied `403` on writes, audited as `AUTHZ_DENIED`); every DB query filters by `org_id` (cross-tenant access returns `404`; verified in `test_security_b5.py`, `playwright_e2e_report.json`, and `dr_recovery_report.json`). |
| **LLM SSRF, DNS Rebinding & Redirect Defense** | `ml/llm/client.py`, `apps/api/app/core/config.py` | `validate_llm_endpoint` enforces `http`/`https`, rejects credentials/query/fragments, enforces `LLM_ALLOWED_HOSTS` allowlist, blocks link-local/metadata (`169.254.169.254`, `fd00:ec2::254`, `100.100.100.200`), pre-resolves & pins IP to block DNS rebinding, disables redirects & proxy env (`trust_env=False`), caps response at 64 KB (`test_verification_b1.py`). |
| **Cryptographic Audit Chain & Key Revocation** | `apps/api/app/services/audit_crypto.py`, `audit_log.py`, `scripts/verify_audit_manifest.py` | Per-tenant SHA-256 hash chain + `pg_advisory_xact_lock` + Ed25519 signatures + checkpoint anchoring (`local_file`); supports blanket compromise revocation (`kid`) and boundary rotation (`kid@ISO8601`) (`test_signed_audit_trail.py`). |
| **HTTP Headers, CSP & CORS** | `apps/api/app/main.py` | `/api/*` `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store`; `CORSMiddleware` registered outermost so `413` responses preserve origin policy (`dast_baseline_report.json` `7/7` PASS). |

---

## 2. Automated Scanner Results (`v2.0.0`)

| Tool | Scope | Exit Code | Findings Summary |
|---|---|---|---|
| `pip-audit -r apps/api/requirements.txt` | Python API dependencies | `0` | **`0` vulnerabilities** (`python-jose` & `ecdsa` eliminated) |
| `npm audit --omit=dev` | Production JS (`next@16.5.0`, `react@19.3.1`) | `0` | **`0` vulnerabilities** |
| `npm audit` | Full JS + Electron `devDependencies` | `1` (dev) | `9` dev-only (`6` moderate, `3` high, `0` critical) in `@electron/universal`, `electron`, `electron-builder`, `extract-zip`, `minimatch`, `tar` (not present in production container) |
| `bandit -r apps/api/app ml -ll` | Python AST (`18,588 LOC`) | `0` | **`0` High / `0` Medium** (`22` Low, `0` `#nosec`) |
| `semgrep --config auto` | `455` rules on `212` Python/TS/JSON files | `0` | `2` findings — **both verified non-exploit**: `weights_only=True` at `ml/temporal/transformer.py:327` (False Positive) and `DataLoader` `pin_memory` perf hint at `ml/temporal/models_v2.py:319` |
| `gitleaks detect --source .` | Full Git history (`42` commits, `12.48 MB`) | `0` | **`0` leaks** |
| `trivy fs .` | `requirements.txt`, `package-lock.json` | `0` | **`0` vulnerabilities, `0` secrets** |
| `trivy image` (`aegis-web:latest`) | Hardened web container (`node:22-alpine`) | `0` | **`0` Alpine OS CVEs**; **`0` `/app/node_modules` CVEs**; `30` HIGH/CRIT inside base image global `/usr/local/lib/node_modules/npm/...` CLI (`npm` CLI not executed during HTTP serving) |
| `trivy image` (`aegis-api:latest`) | Hardened API container (`python:3.13-slim`) | `0` | **`0` Critical**; `62` HIGH in Debian `13.8` (`fixable=0` upstream) + `5` HIGH in container site-packages (`msgpack 1.1.2`, `setuptools 70.3.0`, `urllib3 2.7.0`) |
| HTTP DAST Baseline Probe | Live API (`http://127.0.0.1:8000`) | `0` | **`7/7` PASS** (`headers`, `CSP`, untrusted `CORS`, `TRACE 405`, `alg=none 401`, traversal/SQLi, `422`, `413`+CORS) |
