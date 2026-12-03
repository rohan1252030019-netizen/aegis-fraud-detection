# AEGIS — Final Security Audit, Scanner Triage & Hardening Report (`v2.0.0`)

**Release Version:** `2.0.0`  
**Audit Date:** December 3, 2026  
**Scope:** Python runtime dependencies, JavaScript/Node production dependencies, SAST (`bandit`, `semgrep`), secret history (`gitleaks`), lockfile CVE & secret scan (`trivy fs`), container image status (`trivy image`), authorized HTTP DAST baseline probe, JWT hardening, LLM SSRF protection, API Content-Security-Policy, and cryptographic audit key revocation boundary policy.

---

## 1. Executive Scanner Matrix

| Scanner / Audit Control | Target Scope | Result | Summary & Disposition |
|---|---|---|---|
| `pip-audit -r apps/api/requirements.txt` | Python dependencies (`PyJWT==2.15.1`) | **`PASS`** | **0 known vulnerabilities** (`ecdsa` & `python-jose` removed) |
| `npm audit --omit=dev` | Production frontend (`next@16.5.0`, `react@19.3.1`) | **`PASS`** | **0 vulnerabilities** (`found 0 vulnerabilities` across prod tree) |
| `npm audit` | Full JS + `devDependencies` (Electron packaging) | **`MITIGATED` (`9` dev-only)** | `6 moderate, 3 high, 0 critical` — **100% dev-only** (`electron`, `electron-builder`, `tar` for optional desktop build; excluded from Docker web image & web runtime) |
| `bandit -r apps/api/app ml -ll` | Python AST SAST (`18,588 LOC`, `0` skipped/`#nosec`) | **`PASS`** | **`0` High, `0` Medium** (`22` Low only) |
| `semgrep --config auto` | Python/TS/JSON SAST (`455` rules, `212` files) | **`PASS` (2 False Positives)** | `2` findings triaged below (`weights_only=True` already present; DataLoader pin_memory perf hint) |
| `gitleaks detect --source .` | Full Git commit history (`42` commits, `12.48 MB`) | **`PASS`** | **`0` secrets / leaks found** |
| `trivy fs .` | Dependency manifests & lockfiles (`requirements.txt`, `package-lock.json`) | **`PASS`** | **`0` vulnerabilities, `0` secrets** |
| `trivy image` (`aegis-web:latest`, `node:22-alpine`) | Hardened web container (APK upgraded + `--omit=dev`) | **`MITIGATED` (`30` npm-CLI)** | **`0` Alpine OS CVEs** (down from 7); **`0` `/app/node_modules` CVEs**; `30` HIGH/CRIT strictly in base image `/usr/local/lib/node_modules/npm/...` CLI (never invoked during Next.js HTTP serving) |
| `trivy image` (`aegis-api:latest`, `python:3.13-slim`) | Hardened API container (`apt upgrade` + wheel upgrades) | **`MITIGATED` (`0` CRIT)** | **`0` Critical**; `62` HIGH in Debian `13.8` (`fixable=0` upstream) + `5` HIGH in container Python site-packages (`msgpack 1.1.2`, `setuptools 70.3.0`, `urllib3 2.7.0`); `0` CVEs in FastAPI/PyJWT/cryptography/ML libraries |
| HTTP DAST Baseline Probe ([run_dast_baseline.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/scripts/run_dast_baseline.py)) | Live Compose API (`http://127.0.0.1:8000`) | **`PASS` (`7/7`)** | Security headers, API CSP, untrusted CORS non-reflection, `TRACE` `405`, JWT `alg=none` `401`, SQLi/traversal safety, `422` & `413` with CORS headers verified |
| CycloneDX SBOMs | Supply chain manifests | **`PASS`** | [sbom_python.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_python.cdx.json) & [sbom_web.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_web.cdx.json) |

---

## 2. Remediated Critical & High Security Controls (`v2.0.0`)

### 2.1 JWT Library Migration (`python-jose` -> `PyJWT==2.15.1`)
- Removed `python-jose[cryptography]==3.5.0` and transitive `ecdsa==0.19.2` completely from [requirements.txt](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/api/requirements.txt) & [pyproject.toml](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/api/pyproject.toml).
- Implemented strict token encoding & decoding in [security.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/api/app/core/security.py):
  - Rejects `alg == "none"` or mismatched header algorithms before signature verification.
  - Enforces explicit `algorithms=[settings.ALGORITHM]` (`HS256`), `issuer=settings.JWT_ISSUER`, `audience=settings.JWT_AUDIENCE`, and `require=["exp", "iat", "sub", "iss", "aud"]`.
  - Preserves access/refresh token semantics and `RevokedToken` database JTI revocation checks ([dependencies.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/api/app/core/dependencies.py)).

### 2.2 Frontend Production Dependency Remediation (`Next.js 16.5.0` + `React 19.3.1`)
- Verified `zod`, `react-hook-form`, and `@hookform/resolvers` had zero references across `apps/web/src` and removed them cleanly.
- Upgraded `next` `14.2.35 -> ^16.5.0`, `react` / `react-dom` `-> 19.3.1`, and `recharts` `-> ^2.15.4` in [package.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/web/package.json); updated `docker/web/Dockerfile` to `node:22-alpine`.
- Reduced production frontend vulnerabilities (`npm audit --omit=dev`) from **3 Critical/High** to **0**.

### 2.3 LLM Integration SSRF Controls ([ml/llm/client.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/llm/client.py))
- Added `validate_llm_endpoint` enforcing `http://`/`https://` schemes, rejecting embedded URL credentials and query/fragment strings, matching host against `settings.LLM_ALLOWED_HOSTS` (defaulting to local loopback), blocking link-local / cloud metadata (`169.254.169.254`, `fd00:ec2::254`, `100.100.100.200`), multicast, reserved, and untrusted private networks unless `LLM_ALLOW_PRIVATE_NETWORKS=True`.
- Pre-resolves DNS before connecting, pins connection target IPs against DNS rebinding, disables redirects (`follow_redirects=False`), disables ambient proxy env pickup (`trust_env=False`), bounds connect/read timeouts, and enforces streaming byte limit `LLM_MAX_RESPONSE_BYTES=65536`.

### 2.4 API CSP Header, CORS Ordering & Key Revocation Boundary Policy
- Added `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'` to `/api/*` responses and ordered `CORSMiddleware` outermost in [main.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/api/app/main.py).
- Enhanced `parse_revocation_spec` and `check_key_revocation` in [audit_crypto.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/apps/api/app/services/audit_crypto.py) & [verify_audit_manifest.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/scripts/verify_audit_manifest.py) to support both blanket compromise revocation (`<key_id>`) and timestamp-bounded retirement (`<key_id>@<ISO8601>`).

---

## 3. Semgrep Findings Triage (`2` / `455` rules)

| Finding | Location | Classification | Verification |
|---|---|---|---|
| `trailofbits.python.pickles-in-pytorch.pickles-in-pytorch` | [transformer.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/temporal/transformer.py#L327) | **False Positive** | Line `327` already calls `torch.load(self.model_path, map_location="cpu", weights_only=True)` gated behind SHA-256 manifest verification (`verify_artifact`). |
| `trailofbits.python.automatic-memory-pinning.automatic-memory-pinning` | [models_v2.py](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/temporal/models_v2.py#L319) | **Informational (Non-Security)** | `DataLoader` training hint for CUDA `pin_memory`; benchmark uses small synthetic sequence tensors cleanly on CPU/GPU without security impact. |

---

## 4. Machine-Readable Security Artifacts

- DAST HTTP Baseline Report: [dast_baseline_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/dast_baseline_report.json)
- Python CycloneDX SBOM: [sbom_python.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_python.cdx.json)
- Web CycloneDX SBOM: [sbom_web.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_web.cdx.json)
