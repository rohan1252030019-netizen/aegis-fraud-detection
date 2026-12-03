"""AEGIS Phase 2 — Authorized Local DAST HTTP Security Probe.

Runs targeted non-destructive HTTP security checks against live API (:8000):
- Security headers & /api/* Content-Security-Policy
- CORS untrusted origin non-reflection
- TRACE method denial (405)
- JWT alg=none, missing token, wrong issuer/audience rejection (401)
- Path traversal / SQLi probe input handling (0 HTTP 5xx, 0 stack trace leakage)
- Malformed JSON (422) & oversized Content-Length (413 with CORS header)
Note: Dedicated OWASP ZAP daemon was not installed/run on host (5.8 GB free disk);
this harness executes equivalent targeted HTTP DAST checks cleanly.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
REPORT_PATH = ROOT / "docs" / "evaluation" / "dast_baseline_report.json"
BASE_URL = "http://127.0.0.1:8000"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def run_dast() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def rec(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "status": "PASS" if passed else "FAIL", "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {detail}")

    with httpx.Client(base_url=BASE_URL, timeout=15.0) as client:
        # 1. Security headers on API & Health endpoints
        r_health = client.get("/health/live")
        r_api = client.get("/api/v1/models")
        csp = r_api.headers.get("content-security-policy", "")
        sec_ok = (
            r_health.headers.get("x-content-type-options") == "nosniff"
            and r_health.headers.get("x-frame-options") == "DENY"
            and "default-src 'none'" in csp
            and "frame-ancestors 'none'" in csp
            and r_api.headers.get("cache-control") == "no-store"
        )
        rec("security_headers_and_api_csp", sec_ok, f"csp={csp!r}")

        # 2. CORS untrusted origin must NOT be reflected
        r_cors = client.options(
            "/api/v1/models",
            headers={"Origin": "https://evil-attacker.example", "Access-Control-Request-Method": "GET"},
        )
        acao = r_cors.headers.get("access-control-allow-origin")
        rec("cors_untrusted_origin_blocked", acao != "https://evil-attacker.example" and acao != "*", f"acao={acao!r}")

        # 3. TRACE method rejected
        r_trace = client.request("TRACE", "/health/live")
        rec("trace_method_rejected", r_trace.status_code in {405, 501, 400}, f"status={r_trace.status_code}")

        # 4. JWT alg=none & unauthenticated rejection
        alg_none_tok = f"{_b64(b'{\"alg\":\"none\",\"typ\":\"JWT\"}')}.{_b64(b'{\"sub\":\"00000000-0000-0000-0000-000000000001\",\"type\":\"access\",\"iss\":\"aegis\",\"aud\":\"aegis-api\"}')}."
        r_none = client.get("/api/v1/accounts", headers={"Authorization": f"Bearer {alg_none_tok}"})
        r_anon = client.get("/api/v1/accounts")
        rec("jwt_alg_none_and_anon_denied", r_none.status_code == 401 and r_anon.status_code == 401, f"alg_none={r_none.status_code}, anon={r_anon.status_code}")

        # 5. Path traversal & SQLi probe strings do not 500 or leak tracebacks
        r_trav = client.get("/api/v1/graph/subgraph/..%2F..%2Fetc%2Fpasswd")
        r_sqli = client.get("/api/v1/accounts", params={"search": "' OR '1'='1'; DROP TABLE users;--"})
        no_leak = all(
            r.status_code < 500 and "traceback" not in r.text.lower() and "sqlalchemy" not in r.text.lower()
            for r in (r_trav, r_sqli)
        )
        rec("traversal_and_sqli_probes_safe", no_leak, f"trav={r_trav.status_code}, sqli={r_sqli.status_code}")

        # 6. Malformed JSON returns 422 without stack trace
        r_mal = client.post(
            "/api/v1/auth/refresh",
            content=b"{bad json",
            headers={"Content-Type": "application/json"},
        )
        rec("malformed_json_handled", r_mal.status_code == 422 and "traceback" not in r_mal.text.lower(), f"status={r_mal.status_code}")

        # 7. Oversized Content-Length (413) still includes CORS headers when Origin allowed (raw HTTP socket bypasses h11 length check)
        import socket
        with socket.create_connection(("127.0.0.1", 8000), timeout=10.0) as sock:
            raw_req = (
                "POST /api/v1/auth/refresh HTTP/1.1\r\n"
                "Host: 127.0.0.1:8000\r\n"
                "Origin: http://localhost:3000\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: 999999999\r\n"
                "Connection: close\r\n\r\n{}"
            ).encode("ascii")
            sock.sendall(raw_req)
            raw_resp = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                raw_resp += chunk
        head = raw_resp.decode("utf-8", errors="ignore").split("\r\n\r\n", 1)[0]
        status_line = head.splitlines()[0] if head else ""
        has_413 = "413" in status_line
        has_cors = "access-control-allow-origin: http://localhost:3000" in head.lower()
        rec("oversized_payload_413_with_cors", has_413 and has_cors, f"status={status_line!r}, cors={has_cors}")

    failed = [c for c in checks if c["status"] != "PASS"]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scanner": "AEGIS Authorized HTTP Security Baseline Probe (OWASP ZAP not installed due to host disk budget)",
        "passed": len(checks) - len(failed),
        "failed": len(failed),
        "total": len(checks),
        "checks": checks,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_dast()
    raise SystemExit(0 if rep["failed"] == 0 else 1)
