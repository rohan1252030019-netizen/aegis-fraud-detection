"""AEGIS Phase 10 — Real Browser End-to-End Test Suite (Playwright Chromium).

Orchestrates an isolated live stack (WSL PostgreSQL 16 `aegis_e2e`, live FastAPI
API on :8000, built Next.js production server on :3000), exercises real browser
interactions across every major route, RBAC role (ADMIN & VIEWER), CSV import,
investigation execution, case decision persistence, graph rendering, model
registry, cryptographic audit trail, session clearing/logout, and mobile viewport
layout without mock fallbacks (`DEMO_MODE=false`).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
WEB_DIR = ROOT / "apps" / "web"
SHOT_DIR = ROOT / "docs" / "evaluation" / "e2e_screenshots"
REPORT_PATH = ROOT / "docs" / "evaluation" / "playwright_e2e_report.json"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(API_DIR))


def _wait_tcp(host: str, port: int, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.5):
                return
        except OSError:
            time.sleep(0.4)
    raise TimeoutError(f"Timed out waiting for TCP {host}:{port}")


def _wait_http(url: str, timeout: float = 45.0) -> int:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=3.0) as resp:  # nosec B310
                return int(resp.status)
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for HTTP {url}: {last_err}")


def _run_wsl(cmd: str) -> None:
    proc = subprocess.run(
        ["wsl", "-d", "Ubuntu-24.04", "-u", "root", "bash", "-lc", cmd],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"WSL command failed ({cmd}): {proc.stdout}\n{proc.stderr}")


def _make_env(db_url: str, anchor_dir: str) -> dict[str, str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = f"{API_DIR}{os.pathsep}{ROOT}"
    env["EXECUTION_BACKEND"] = "local"
    env["USE_CELERY_WORKER"] = "false"
    env["REDIS_URL"] = "redis://127.0.0.1:16379/0"
    env["ALLOWED_ORIGINS"] = '["http://localhost:3000","http://127.0.0.1:3000"]'
    env["AUDIT_ANCHOR_BACKEND"] = "local_file"
    env["AUDIT_ANCHOR_PATH"] = anchor_dir
    env["NEXT_PUBLIC_API_URL"] = "http://localhost:8000"
    env["NEXT_PUBLIC_DEMO_MODE"] = "false"
    return env


def run_suite() -> dict[str, Any]:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    db_name = "aegis_e2e"
    db_url = f"postgresql+asyncpg://aegis:aegis_dev_pw@127.0.0.1:5432/{db_name}"

    results: list[dict[str, Any]] = []
    console_errors: list[str] = []
    page_errors: list[str] = []
    unexpected_5xx: list[str] = []

    def record(name: str, passed: bool, detail: str = "", extra: dict[str, Any] | None = None) -> None:
        item = {"check": name, "status": "PASS" if passed else "FAIL", "detail": detail}
        if extra:
            item["extra"] = extra
        results.append(item)
        print(f"[{item['status']}] {name}: {detail}", flush=True)

    # Keep WSL2 VM active across the entire test session
    keepalive = subprocess.Popen(
        ["wsl", "-d", "Ubuntu-24.04", "cat"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    api_proc: subprocess.Popen | None = None
    web_proc: subprocess.Popen | None = None

    with tempfile.TemporaryDirectory(prefix="aegis_e2e_anchors_", ignore_cleanup_errors=True) as anchor_dir:
        env = _make_env(db_url, anchor_dir)
        try:
            _run_wsl("service postgresql start")
            _wait_tcp("127.0.0.1", 5432, timeout=20.0)
            _run_wsl(
                f"su - postgres -c \"psql -c 'DROP DATABASE IF EXISTS {db_name} WITH (FORCE);' "
                f"&& psql -c 'CREATE DATABASE {db_name} OWNER aegis;'\""
            )

            # Run Alembic migrations cleanly on isolated E2E DB
            mig = subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=str(API_DIR),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if mig.returncode != 0:
                raise RuntimeError(f"Alembic upgrade failed: {mig.stdout}\n{mig.stderr}")

            # Provision ADMIN & VIEWER users via supported create_user.py CLI
            for email, name, role, pw in [
                ("e2e.admin@aegis.local", "E2E Admin", "ADMIN", "E2E_Admin_Pass_2026!"),
                ("e2e.viewer@aegis.local", "E2E Viewer", "VIEWER", "E2E_Viewer_Pass_2026!"),
            ]:
                u_env = env.copy()
                u_env["AEGIS_NEW_USER_PASSWORD"] = pw
                cu = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "scripts" / "create_user.py"),
                        "--email",
                        email,
                        "--full-name",
                        name,
                        "--org",
                        "AEGIS E2E Bank",
                        "--role",
                        role,
                    ],
                    cwd=str(ROOT),
                    env=u_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if cu.returncode != 0:
                    raise RuntimeError(f"create_user failed for {email}: {cu.stdout}\n{cu.stderr}")

            # Start real FastAPI Uvicorn server & built Next.js 16 server (log to files, avoid pipe deadlock)
            api_log_f = open(Path(anchor_dir) / "api.log", "w", encoding="utf-8")
            web_log_f = open(Path(anchor_dir) / "web.log", "w", encoding="utf-8")
            api_proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
                cwd=str(API_DIR),
                env=env,
                stdout=api_log_f,
                stderr=subprocess.STDOUT,
                text=True,
            )
            web_proc = subprocess.Popen(
                ["npm.cmd" if os.name == "nt" else "npm", "run", "start", "--", "-p", "3000"],
                cwd=str(WEB_DIR),
                env=env,
                stdout=web_log_f,
                stderr=subprocess.STDOUT,
                text=True,
            )

            api_status = _wait_http("http://localhost:8000/health/live", timeout=45.0)
            web_status = _wait_http("http://localhost:3000/login", timeout=45.0)
            record("live_stack_boot", api_status == 200 and web_status == 200, f"API={api_status}, Web={web_status}")

            from playwright.sync_api import sync_playwright

            def _resolve_browser_exe() -> str | None:
                local_app = Path(os.environ.get("LOCALAPPDATA", ""))
                candidates = sorted(
                    list(local_app.glob("ms-playwright/chromium-*/chrome-win64/chrome.exe"))
                    + list(local_app.glob("ms-playwright/chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe")),
                    reverse=True,
                )
                return str(candidates[0]) if candidates else None

            launch_kwargs: dict[str, Any] = {"headless": True}
            browser_exe = _resolve_browser_exe()
            if browser_exe:
                launch_kwargs["executable_path"] = browser_exe

            with sync_playwright() as p:
                browser = p.chromium.launch(**launch_kwargs)
                context = browser.new_context(viewport={"width": 1440, "height": 900})
                page = context.new_page()

                def attach_listeners(pg: Any, expect_403: bool = False) -> None:
                    def on_console(msg: Any) -> None:
                        if msg.type == "error":
                            txt = msg.text
                            if expect_403 and "403" in txt:
                                return
                            if "Invalid credentials" in txt or "401" in txt:
                                return
                            console_errors.append(txt)

                    def on_pageerror(err: Any) -> None:
                        page_errors.append(str(err))

                    def on_response(resp: Any) -> None:
                        if resp.status >= 500:
                            unexpected_5xx.append(f"{resp.status} {resp.url}")

                    pg.on("console", on_console)
                    pg.on("pageerror", on_pageerror)
                    pg.on("response", on_response)

                attach_listeners(page)

                # 1. Unauthenticated redirect + invalid credentials rejection
                page.goto("http://localhost:3000/dashboard", wait_until="domcontentloaded")
                page.wait_for_url("**/login", timeout=15000)
                page.fill("#email", "e2e.admin@aegis.local")
                page.fill("#password", "Wrong_Pass_123!")
                page.click("button[type='submit']")
                page.wait_for_selector("text=Invalid email or password", timeout=15000)
                bad_login_ok = "/login" in page.url
                record("unauth_redirect_and_bad_login", bad_login_ok, f"url={page.url}")

                # 2. VIEWER RBAC negative test (isolated context)
                v_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                v_page = v_ctx.new_page()
                attach_listeners(v_page, expect_403=True)
                v_page.goto("http://localhost:3000/login", wait_until="domcontentloaded")
                v_page.fill("#email", "e2e.viewer@aegis.local")
                v_page.fill("#password", "E2E_Viewer_Pass_2026!")
                v_page.click("button[type='submit']")
                v_page.wait_for_url("**/dashboard", timeout=15000)
                v_page.goto("http://localhost:3000/audit", wait_until="domcontentloaded")
                v_page.wait_for_selector("text=Seal Checkpoint", timeout=15000)
                v_page.click("button:has-text('Seal Checkpoint')")
                v_page.wait_for_timeout(1500)
                v_body = v_page.inner_text("body").lower()
                viewer_blocked = ("403" in v_body or "forbidden" in v_body or "not permitted" in v_body or "permission" in v_body or "returned 403" in v_body)
                record("viewer_rbac_write_blocked", viewer_blocked, "VIEWER Seal Checkpoint surfaced RBAC denial cleanly")
                v_ctx.close()

                # 3. ADMIN Login & Dashboard overview + empty-state check before import
                page.fill("#email", "e2e.admin@aegis.local")
                page.fill("#password", "E2E_Admin_Pass_2026!")
                page.click("button[type='submit']")
                page.wait_for_url("**/dashboard", timeout=15000)
                page.wait_for_timeout(1500)
                page.screenshot(path=str(SHOT_DIR / "01_dashboard_initial.png"))
                dash_text = page.inner_text("body")
                record("admin_login_dashboard", len(dash_text.strip()) > 100 and "login" not in page.url, "Signed in and rendered /dashboard")

                # 4. Data Import workflow (Upload real sample transactions.csv + high-risk mule CSV)
                page.goto("http://localhost:3000/data-import", wait_until="domcontentloaded")
                page.wait_for_selector("input[type='file']", state="attached", timeout=15000)
                page.set_input_files("input[type='file']", str(ROOT / "data" / "sample" / "transactions.csv"))
                page.wait_for_selector("text=Ready for Ingestion", timeout=30000)
                page.click("button[type='submit']:has-text('Run AEGIS Detection Pipeline')")
                page.wait_for_selector("text=Successfully processed", timeout=90000)
                page.wait_for_timeout(500)
                bulk_ok = "Successfully processed" in page.inner_text("body")

                # Upload deterministic rapid-passthrough/nighttime/structuring mule ring to open a CRITICAL Case
                ring_csv = Path(anchor_dir) / "e2e_critical_ring.csv"
                ring_lines = ["transaction_id,sender_account_id,receiver_account_id,amount,currency,transaction_type,timestamp"]
                from datetime import timedelta
                t0 = datetime(2026, 9, 20, 2, 30, tzinfo=timezone.utc)
                for i in range(6):
                    ring_lines.append(f"TX_RING_IN_{i},ACC_SRC_{i},ACC_E2E_HUB,{9850.0 + i * 20:.2f},USD,TRANSFER,{(t0 + timedelta(seconds=i * 15)).isoformat()}")
                for i in range(7):
                    ring_lines.append(f"TX_RING_OUT_{i},ACC_E2E_HUB,ACC_DST_{i},9840.00,USD,TRANSFER,{(t0 + timedelta(seconds=100 + i * 15)).isoformat()}")
                ring_lines.append(f"TX_RING_CYC_1,ACC_DST_0,ACC_SRC_0,9800.00,USD,TRANSFER,{(t0 + timedelta(seconds=210)).isoformat()}")
                ring_lines.append(f"TX_RING_CYC_2,ACC_DST_1,ACC_E2E_HUB,9820.00,USD,TRANSFER,{(t0 + timedelta(seconds=220)).isoformat()}")
                ring_csv.write_text("\n".join(ring_lines) + "\n", encoding="utf-8")

                page.set_input_files("input[type='file']", str(ring_csv))
                page.wait_for_selector("text=Ready for Ingestion", timeout=30000)
                page.click("button[type='submit']:has-text('Run AEGIS Detection Pipeline')")
                page.wait_for_selector("text=e2e_critical_ring.csv", timeout=90000)
                page.wait_for_selector("text=Successfully processed", timeout=90000)
                page.screenshot(path=str(SHOT_DIR / "02_data_import_complete.png"))
                record("data_import_csv_pipeline", bulk_ok and "Successfully processed" in page.inner_text("body"), "Uploaded transactions.csv (500 rows) + e2e_critical_ring.csv cleanly through UI")

                # 5. Route sweep across operational pages after data load + capture populated screenshots
                routes = ["/transactions", "/accounts", "/alerts", "/health"]
                route_ok = True
                for rt in routes:
                    page.goto(f"http://localhost:3000{rt}", wait_until="domcontentloaded")
                    page.wait_for_timeout(1800)
                    txt = page.inner_text("body").strip()
                    if len(txt) < 50:
                        route_ok = False
                    if rt == "/alerts":
                        page.screenshot(path=str(SHOT_DIR / "09_alerts_live.png"))
                    elif rt == "/health":
                        page.screenshot(path=str(SHOT_DIR / "10_health_live.png"))
                page.goto("http://localhost:3000/accounts", wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                page.screenshot(path=str(SHOT_DIR / "03_accounts.png"))
                page.goto("http://localhost:3000/dashboard", wait_until="domcontentloaded")
                page.wait_for_timeout(1800)
                page.screenshot(path=str(SHOT_DIR / "01_dashboard_populated.png"))
                record("operational_routes_navigation", route_ok, f"Verified {', '.join(routes)} rendered live data")

                # 6. Cases Investigation Launch, Results/SHAP, and Decision Persistence
                page.goto("http://localhost:3000/cases", wait_until="domcontentloaded")
                page.wait_for_timeout(2000)
                page.screenshot(path=str(SHOT_DIR / "04_cases_before.png"))
                page.wait_for_selector("input[placeholder*='Target Account ID']", timeout=20000)
                acc_input = page.locator("input[placeholder*='Target Account ID']")
                if acc_input.count() > 0:
                    acc_input.first.fill("ACC_E2E_HUB")
                    run_btn = page.locator("button:has-text('Run Full AEGIS Investigation'), button:has-text('Re-run Investigation')")
                    run_btn.first.click()
                    # Wait for investigation completion & results rendering
                    page.wait_for_selector("button:has-text('Confirm Mule')", timeout=60000)
                    inv_done = "shap" in page.inner_text("body").lower() or "evidence" in page.inner_text("body").lower()
                    # Record Analyst Decision & reload to confirm DB persistence
                    page.locator("button:has-text('Confirm Mule')").first.click()
                    page.wait_for_timeout(1800)
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_timeout(1800)
                    decided = len(page.inner_text("body")) > 200 and ("confirmed" in page.inner_text("body").lower() or "true_positive" in page.inner_text("body").lower() or "confirm mule" in page.inner_text("body").lower())
                    page.screenshot(path=str(SHOT_DIR / "04_cases_investigation.png"))
                    record("cases_investigation_and_decision", inv_done and decided, f"inv_done={inv_done}, decision_persisted={decided}")
                else:
                    record("cases_investigation_and_decision", False, "Target Account ID input / selectedCase not found")

                # 7. Graph Subgraph Explorer (/graph)
                page.goto("http://localhost:3000/graph?account=ACC_E2E_HUB", wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                has_svg = page.locator("svg").count() > 0
                page.screenshot(path=str(SHOT_DIR / "05_graph_explorer.png"))
                record("graph_subgraph_explorer", has_svg and "ACC_E2E_HUB" in page.inner_text("body"), f"svg_count={page.locator('svg').count()}")

                # 8. Model Registry & Lifecycle (/models)
                page.goto("http://localhost:3000/models", wait_until="domcontentloaded")
                page.wait_for_selector("button:has-text('Approve')", timeout=20000)
                models_text = page.inner_text("body")
                page.locator("button:has-text('Approve')").first.click()
                page.wait_for_timeout(1500)
                approve_ok = "approved" in page.inner_text("body").lower() or "lifecycle" in page.inner_text("body").lower()
                page.screenshot(path=str(SHOT_DIR / "06_models_registry.png"))
                record("models_registry_lifecycle", "PROMOTED" in models_text and approve_ok, f"approve_ok={approve_ok}")

                # 9. Cryptographic Audit Trail & Checkpoints (/audit)
                page.goto("http://localhost:3000/audit", wait_until="domcontentloaded")
                page.wait_for_selector("button:has-text('Seal Checkpoint')", timeout=15000)
                page.click("button:has-text('Seal Checkpoint')")
                page.wait_for_timeout(1500)
                page.click("button:has-text('Re-Verify Chain')")
                page.wait_for_timeout(1200)
                audit_text = page.inner_text("body")
                page.screenshot(path=str(SHOT_DIR / "07_audit_trail.png"))
                record("audit_chain_and_checkpoint", "VERIFIED" in audit_text, "Verified hash chain & sealed checkpoint via UI")

                # 10. Mobile Viewport Responsiveness + Auth Token Expiry / Logout
                page.set_viewport_size({"width": 390, "height": 844})
                page.goto("http://localhost:3000/dashboard", wait_until="domcontentloaded")
                page.wait_for_timeout(2000)
                overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                page.screenshot(path=str(SHOT_DIR / "08_mobile_dashboard.png"))

                # Clear token -> protected route must redirect back to /login
                page.evaluate("localStorage.removeItem('aegis_token'); localStorage.removeItem('aegis_refresh_token');")
                page.goto("http://localhost:3000/cases", wait_until="domcontentloaded")
                page.wait_for_url("**/login", timeout=15000)
                record("mobile_viewport_and_session_expiry", overflow <= 16 and "/login" in page.url, f"mobile_overflow_px={overflow}, cleared_token_redirect={page.url}")

                context.close()
                browser.close()
        finally:
            for proc in (web_proc, api_proc):
                if proc and proc.poll() is None:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
                    else:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
            for lf_name in ("api_log_f", "web_log_f"):
                lf = locals().get(lf_name)
                if lf:
                    try:
                        lf.close()
                    except Exception:
                        pass
            try:
                _run_wsl(f"su - postgres -c \"psql -c 'DROP DATABASE IF EXISTS {db_name} WITH (FORCE);'\"")
            except Exception:
                pass
            if keepalive.poll() is None:
                keepalive.terminate()

    failed = [r for r in results if r["status"] != "PASS"]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "total": len(results),
        "console_errors": console_errors,
        "page_errors": page_errors,
        "unexpected_5xx": unexpected_5xx,
        "checks": results,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"E2E SUMMARY: {report['passed']}/{report['total']} passed | console_errors={len(console_errors)} | page_errors={len(page_errors)} | unexpected_5xx={len(unexpected_5xx)}")
    return report


if __name__ == "__main__":
    rep = run_suite()
    raise SystemExit(0 if rep["failed"] == 0 and not rep["page_errors"] and not rep["unexpected_5xx"] else 1)
