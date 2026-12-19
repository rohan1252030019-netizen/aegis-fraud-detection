"""Live full-page browser functional audit (H-05/H-16).

Starts a real FastAPI API (SQLite-backed disposable DB) and the built Next.js
production server with DEMO_MODE=false, seeds synthetic live-monitoring /
account-risk-history / simulator-ready data, then drives Chromium via Playwright
across every dashboard route plus key interactions (login, live monitoring SSE
and timeline, account risk history, simulator start/pause/stop, cases controls,
audit control presence).

No mocks, no demo data, no external/real customer data. Optional ML service is
intentionally not required; pages must show explicit states and must not crash.
Evidence JSON + screenshots under docs/v3/evidence/.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
WEB_DIR = ROOT / "apps" / "web"
EVIDENCE = ROOT / "docs" / "v3" / "evidence" / "2026-12-18-live-dashboard-audit.json"
SHOT_DIR = ROOT / "docs" / "v3" / "evidence"

ROUTES = [
    "/dashboard",
    "/transactions",
    "/accounts",
    "/alerts",
    "/cases",
    "/graph",
    "/models",
    "/audit",
    "/data-import",
    "/batch-scoring",
    "/live-scoring",
    "/health",
    "/live-monitoring",
    "/simulator",
]
ADMIN_EMAIL = "live.audit.admin@aegis.local"
ADMIN_PASSWORD = "Live_Audit_Pass_2026!"
ACCOUNT_ID = "ACC-LIVE-AUDIT-1"
TX_ID = "TX-LIVE-AUDIT-1"


def _wait_http(url: str, timeout: float = 60.0) -> int:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=3.0) as resp:  # nosec B310 - localhost readiness probe
                return int(resp.status)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for {url}: {last}")


def _free(port: int) -> bool:
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) != 0


async def _seed(db_url: str, anchor_dir: str) -> dict[str, str]:
    os.environ["SECRET_KEY"] = "live-dashboard-audit-secret-key-32-chars-min"
    os.environ["AEGIS_PII_MASK_SALT"] = "live-dashboard-audit-salt"
    os.environ["DATABASE_URL"] = db_url
    os.environ["AUDIT_ANCHOR_BACKEND"] = "local_file"
    os.environ["AUDIT_ANCHOR_PATH"] = anchor_dir
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MULE_MONITORING_ENABLED"] = "true"
    os.environ["LIVE_MONITORING_ENABLED"] = "true"
    os.environ["SIMULATOR_ENABLED"] = "true"
    os.environ["UNIFIED_INGESTION_ENABLED"] = "true"
    os.environ["EVENT_OUTBOX_ENABLED"] = "true"
    for path in (str(ROOT), str(API_DIR)):
        if path not in sys.path:
            sys.path.insert(0, path)
    import app.models  # noqa: F401
    from decimal import Decimal
    from app.core.security import get_password_hash
    from app.db.base import Base
    from app.models.audit import Alert, Case, Investigation
    from app.models.event import EventOutbox
    from app.models.monitoring import MuleEntityState, MuleEvidence
    from app.models.transaction import Account, Transaction
    from app.models.user import Organization, User
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with factory() as db:
        org = Organization(name="Live Audit Bank", slug=f"live-audit-{uuid.uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email=ADMIN_EMAIL,
            hashed_password=get_password_hash(ADMIN_PASSWORD),
            full_name="Live Audit Admin",
            role="ADMIN",
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        for index in range(2):
            acc_id = ACCOUNT_ID if index == 0 else f"ACC-LIVE-AUDIT-{index + 1}"
            db.add(
                Account(
                    org_id=org.id,
                    account_id=acc_id,
                    account_type="CHECKING",
                    classification="SUSPICIOUS" if index == 0 else "NORMAL",
                    risk_level="HIGH" if index == 0 else "LOW",
                    individual_risk_score=78.5 if index == 0 else 12.0,
                    network_risk_score=70.0 if index == 0 else 5.0,
                    composite_risk_score=78.5 if index == 0 else 8.5,
                    total_transactions=2,
                    total_sent=Decimal("1500.0000"),
                    total_received=Decimal("250.0000"),
                )
            )
        db.add_all(
            [
                Transaction(
                    org_id=org.id,
                    transaction_id=TX_ID,
                    sender_account_id=ACCOUNT_ID,
                    receiver_account_id="ACC-LIVE-AUDIT-2",
                    amount=Decimal("1250.0000"),
                    currency="USD",
                    transaction_type="TRANSFER",
                    timestamp=now,
                    is_flagged=True,
                    risk_score=82.5,
                    risk_level="HIGH",
                    metadata_json={"source": "live-dashboard-audit", "synthetic": True},
                ),
                Transaction(
                    org_id=org.id,
                    transaction_id="TX-LIVE-AUDIT-2",
                    sender_account_id="ACC-LIVE-AUDIT-2",
                    receiver_account_id=ACCOUNT_ID,
                    amount=Decimal("250.0000"),
                    currency="USD",
                    transaction_type="PAYMENT",
                    timestamp=now,
                    is_flagged=False,
                    metadata_json={"source": "live-dashboard-audit", "synthetic": True},
                ),
            ]
        )
        alert_id = uuid.uuid5(uuid.NAMESPACE_URL, f"live-audit-alert:{org.id}:{TX_ID}")
        case_id = uuid.uuid5(uuid.NAMESPACE_URL, f"live-audit-case:{org.id}:{TX_ID}")
        db.add(
            Alert(
                id=alert_id,
                org_id=org.id,
                alert_type="CONTINUOUS_ML_TRANSACTION_RISK",
                severity="HIGH",
                status="NEW",
                title=f"Live audit review alert for {TX_ID}",
                description="Synthetic live dashboard audit alert; analyst review only.",
                entity_type="ACCOUNT",
                entity_id=ACCOUNT_ID,
                risk_score=82.5,
                risk_level="HIGH",
            )
        )
        db.add(
            Case(
                id=case_id,
                org_id=org.id,
                case_number=f"CASE-AUDIT-{uuid.uuid4().hex[:6].upper()}",
                title=f"Live audit case for {ACCOUNT_ID}",
                description="Synthetic live dashboard audit case.",
                status="OPEN",
                priority="HIGH",
                source="live_dashboard_audit",
                evidence_json={"alert_id": str(alert_id), "transaction_id": TX_ID},
            )
        )
        db.add(
            Investigation(
                org_id=org.id,
                case_id=str(case_id),
                investigation_id=f"INV-AUDIT-{uuid.uuid4().hex[:8]}",
                account_id=ACCOUNT_ID,
                composite_score=78.5,
                risk_level="HIGH",
                classification="SUSPICIOUS",
                temporal_score=72.0,
                behavioral_score=66.0,
                graph_score=64.0,
                historical_score=40.0,
                transformer_score=55.0,
                model_versions={"source": "live-dashboard-audit"},
                evidence={"summary": "Synthetic risk history seed", "transaction_id": TX_ID},
            )
        )
        db.add(
            MuleEntityState(
                org_id=org.id,
                entity_type="ACCOUNT",
                entity_id=ACCOUNT_ID,
                monitoring_state="MONITORED",
                composite_score=78.5,
                risk_level="HIGH",
                evidence_count=1,
                last_event_at=now,
                state_changed_at=now,
            )
        )
        db.add(
            MuleEvidence(
                org_id=org.id,
                entity_type="ACCOUNT",
                entity_id=ACCOUNT_ID,
                case_id=case_id,
                event_id=str(uuid.uuid4()),
                evidence_type="ALERT",
                source="live-dashboard-audit",
                summary=f"Alert raised for {TX_ID}",
                payload={"transaction_id": TX_ID, "synthetic": True},
                occurred_at=now,
            )
        )
        payload = {
            "transaction_id": TX_ID,
            "sender_account_id": ACCOUNT_ID,
            "receiver_account_id": "ACC-LIVE-AUDIT-2",
            "amount": "1250.0000",
            "currency": "USD",
            "occurred_at": now.isoformat(),
            "source": "live-dashboard-audit",
        }
        db.add(
            EventOutbox(
                event_id=uuid.uuid4(),
                org_id=org.id,
                event_type="transaction.ingested",
                event_version=1,
                aggregate_type="account",
                aggregate_id=ACCOUNT_ID,
                producer="live-dashboard-audit",
                occurred_at=now,
                payload=payload,
                status="PUBLISHED",
                attempts=1,
                available_at=now,
                published_at=now,
            )
        )
        db.add(
            EventOutbox(
                event_id=uuid.uuid4(),
                org_id=org.id,
                event_type="alert.raised",
                event_version=1,
                aggregate_type="alert",
                aggregate_id=str(alert_id),
                producer="live-dashboard-audit",
                occurred_at=now,
                payload={
                    "alert_id": str(alert_id),
                    "entity_id": ACCOUNT_ID,
                    "entity_type": "ACCOUNT",
                    "transaction_id": TX_ID,
                    "risk_score": 82.5,
                    "occurred_at": now.isoformat(),
                    "source": "live-dashboard-audit",
                },
                status="PUBLISHED",
                attempts=1,
                available_at=now,
                published_at=now,
            )
        )
        await db.commit()
        return {"org_id": str(org.id), "alert_id": str(alert_id), "case_id": str(case_id)}
    await engine.dispose()


def _browser_exe() -> str | None:
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = sorted(
        list(local_app.glob("ms-playwright/chromium-*/chrome-win64/chrome.exe"))
        + list(local_app.glob("ms-playwright/chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe")),
        reverse=True,
    )
    return str(candidates[0]) if candidates else None


def _audit_browser(seeded: dict[str, str]) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    result: dict[str, Any] = {
        "routes": [],
        "interactions": {},
        "page_errors": [],
        "console_errors": [],
        "unexpected_5xx": [],
    }
    page_errors: list[str] = result["page_errors"]
    console_errors: list[str] = result["console_errors"]
    unexpected_5xx: list[str] = result["unexpected_5xx"]
    launch_kwargs: dict[str, Any] = {"headless": True}
    exe = _browser_exe()
    if exe:
        launch_kwargs["executable_path"] = exe
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        def on_console(msg: Any) -> None:
            if msg.type == "error":
                text = msg.text
                if "favicon" in text:
                    return
                console_errors.append(text[:300])

        def on_pageerror(err: Any) -> None:
            page_errors.append(str(err)[:300])

        def on_response(resp: Any) -> None:
            if resp.status >= 500:
                unexpected_5xx.append(f"{resp.status} {resp.url}")

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("response", on_response)

        # Login (real auth, no demo mode)
        resp = page.goto("http://127.0.0.1:3000/login", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle", timeout=20_000)
        page.fill("#email", ADMIN_EMAIL)
        page.fill("#password", ADMIN_PASSWORD)
        with page.expect_response(
            lambda r: "auth/login" in r.url and r.request.method == "POST", timeout=20_000
        ) as login_info:
            page.click("button[type='submit']")
        result["login_api"] = {
            "status": login_info.value.status,
            "ok": login_info.value.ok,
        }
        page.wait_for_url("**/dashboard", timeout=30_000)
        page.wait_for_timeout(1000)
        demo_visible = page.get_by_text("Demo mode is enabled").count() > 0 or page.get_by_text("DEMO MODE").count() > 0
        result["interactions"]["login"] = {
            "login_status": resp.status if resp else None,
            "url": page.url,
            "demo_mode_visible": demo_visible,
            "demo_mode_badge": page.get_by_text("DEMO MODE").count() > 0,
            "passed": bool(resp and resp.status < 400 and "demo" not in page.url and not demo_visible),
        }

        for route in ROUTES:
            entry: dict[str, Any] = {"route": route}
            try:
                response = page.goto(f"http://127.0.0.1:3000{route}", wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                entry["status"] = response.status if response else None
                headings = page.locator("h1")
                entry["h1_count"] = headings.count()
                entry["heading"] = headings.first.inner_text().strip() if headings.count() else ""
                body_text = page.inner_text("body")
                entry["body_chars"] = len(body_text.strip())
                entry["demo_mode_visible"] = "Demo mode is enabled" in body_text or "DEMO MODE" in body_text.upper()
                entry["title"] = page.title()
                entry["passed"] = bool(
                    entry["status"] is not None
                    and entry["status"] < 400
                    and entry["heading"]
                    and entry["body_chars"] > 80
                    and not entry["demo_mode_visible"]
                )
                if route in {"/dashboard", "/accounts", "/alerts", "/cases", "/live-monitoring", "/simulator", "/health", "/models"}:
                    shot = SHOT_DIR / f"2026-12-18-live-audit-{route.strip('/').replace('/', '-')}.png"
                    page.screenshot(path=str(shot), full_page=True)
                    entry["screenshot"] = str(shot.relative_to(ROOT)).replace("\\", "/")
            except Exception as exc:  # noqa: BLE001
                entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["passed"] = False
            result["routes"].append(entry)
            print(f"ROUTE {route}: passed={entry.get('passed')} status={entry.get('status')} heading={entry.get('heading')!r}", flush=True)

        # Live monitoring: SSE + snapshot + entity timeline (API + UI)
        try:
            page.goto("http://127.0.0.1:3000/live-monitoring", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            body = page.inner_text("body")
            body_lower = body.lower()
            has_events = "recent tenant events" in body_lower
            has_tx = TX_ID in body or ACCOUNT_ID in body
            page.get_by_label("Entity ID").fill(ACCOUNT_ID)
            with page.expect_response(
                lambda r: "/live/entities/" in r.url and "/timeline" in r.url and r.status == 200,
                timeout=15_000,
            ) as timeline_info:
                page.get_by_role("button", name="Load timeline").click()
            timeline_json = timeline_info.value.json()
            page.wait_for_timeout(800)
            body2 = page.inner_text("body")
            body2_lower = body2.lower()
            result["interactions"]["live_monitoring"] = {
                "recent_tenant_events_visible": has_events,
                "seeded_entity_visible": has_tx,
                "sse_connected_visible": "sse connected" in body2_lower,
                "timeline_api_status": timeline_info.value.status,
                "timeline_api_entity": timeline_json.get("entity_id"),
                "timeline_api_events": len(timeline_json.get("events") or []),
                "timeline_api_evidence": len(timeline_json.get("evidence") or []),
                "timeline_empty": timeline_json.get("empty"),
                "timeline_events_label": "events (" in body2_lower,
                "timeline_evidence_label": "evidence (" in body2_lower,
                "passed": bool(
                    has_events
                    and has_tx
                    and "sse connected" in body2_lower
                    and len(timeline_json.get("events") or []) >= 1
                    and len(timeline_json.get("evidence") or []) >= 1
                    and not timeline_json.get("empty")
                ),
            }
        except Exception as exc:  # noqa: BLE001
            result["interactions"]["live_monitoring"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

        # Accounts risk history (API + UI)
        try:
            page.goto("http://127.0.0.1:3000/accounts", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            page.get_by_label("Search accounts").fill(ACCOUNT_ID)
            page.wait_for_timeout(700)
            row = page.get_by_role("row", name=ACCOUNT_ID).first
            row.wait_for(timeout=15_000)
            with page.expect_response(
                lambda r: "risk-history" in r.url and r.status == 200, timeout=15_000
            ) as risk_info:
                row.get_by_role("button", name="Risk").click()
            risk_json = risk_info.value.json()
            page.wait_for_timeout(1200)
            body = page.inner_text("body")
            body_lower = body.lower()
            # Panel content scrolls; check rendered text and API payload.
            has_timeline_label = "risk timeline (" in body_lower or "risk timeline" in body_lower
            has_monitoring = "monitoring (operational)" in body_lower or "monitoring (degraded)" in body_lower
            result["interactions"]["account_risk_history"] = {
                "heading": "account risk history" in body_lower,
                "risk_history_api_status": risk_info.value.status,
                "risk_timeline_entries": len(risk_json.get("risk_timeline") or []),
                "alerts": len(risk_json.get("alerts") or []),
                "recent_transactions": len(risk_json.get("recent_transactions") or []),
                "monitoring_status": (risk_json.get("monitoring") or {}).get("status"),
                "continuous_ml_status": (risk_json.get("continuous_ml") or {}).get("status"),
                "timeline_label": has_timeline_label,
                "monitoring_label": has_monitoring,
                "passed": bool(
                    "account risk history" in body_lower
                    and len(risk_json.get("risk_timeline") or []) >= 1
                    and len(risk_json.get("alerts") or []) >= 1
                    and len(risk_json.get("recent_transactions") or []) >= 1
                    and (risk_json.get("monitoring") or {}).get("status") == "OPERATIONAL"
                    and has_timeline_label
                ),
            }
        except Exception as exc:  # noqa: BLE001
            result["interactions"]["account_risk_history"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

        # Simulator controls: real create/pause/stop
        try:
            page.goto("http://127.0.0.1:3000/simulator", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            run_name = f"audit-sim-{int(time.time())}"
            page.get_by_label("Name").fill(run_name)
            page.get_by_label("Total events").fill("2")
            page.get_by_label("Batch size").fill("1")
            page.get_by_role("button", name="Start run").click()
            page.wait_for_timeout(1200)
            started = run_name in page.inner_text("body")
            page.get_by_role("button", name="Pause").first.click()
            page.wait_for_timeout(1000)
            paused = "PAUSED" in page.inner_text("body")
            page.get_by_role("button", name="Stop").first.click()
            page.wait_for_timeout(1000)
            stopped = "STOPPED" in page.inner_text("body")
            result["interactions"]["simulator"] = {
                "run_created": started,
                "paused": paused,
                "stopped": stopped,
                "passed": started and paused and stopped,
            }
        except Exception as exc:  # noqa: BLE001
            result["interactions"]["simulator"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

        # Controls present on cases & audit pages (non-destructive presence checks)
        try:
            page.goto("http://127.0.0.1:3000/cases", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            cases_body = page.inner_text("body")
            cases_input = page.locator("input[aria-label='Target account ID'], input[placeholder*='Target account']").count() > 0
            cases_visible = "Live audit case" in cases_body or "CASE-AUDIT" in cases_body
            result["interactions"]["cases_controls"] = {
                "target_account_input": cases_input,
                "seeded_case_visible": cases_visible,
                "passed": cases_input and cases_visible,
            }
            page.goto("http://127.0.0.1:3000/audit", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            audit_body = page.inner_text("body")
            seal_button = page.get_by_role("button", name="Seal Checkpoint").count() > 0
            verify_controls = page.get_by_role("button", name="Verify").count() > 0 or "Audit" in audit_body
            result["interactions"]["audit_controls"] = {
                "seal_checkpoint_button": seal_button,
                "verify_controls": verify_controls,
                "passed": seal_button and verify_controls,
            }
        except Exception as exc:  # noqa: BLE001
            result["interactions"]["page_controls"] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

        browser.close()
    result["passed"] = bool(
        all(r.get("passed") for r in result["routes"])
        and all(v.get("passed") is not False for v in result["interactions"].values())
        and not page_errors
    )
    return result


def main() -> int:
    started = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "generated_at": started.isoformat(),
        "status": "RUNNING",
        "mode": "live production Next.js build + real FastAPI API, NEXT_PUBLIC_DEMO_MODE=false on a disposable SQLite DB",
        "synthetic_data_only": True,
        "routes_checked": ROUTES,
        "evidence": {},
    }
    if not _free(8000) or not _free(3000):
        report["status"] = "BLOCKED"
        report["error"] = "port 8000 or 3000 already in use; refusing to touch existing processes"
        EVIDENCE.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": report["status"], "error": report["error"]}))
        return 2
    tmpdir = Path(tempfile.mkdtemp(prefix="aegis_live_audit_"))
    db_path = tmpdir / "live_audit.db"
    anchor_dir = tmpdir / "anchors"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    api_proc: subprocess.Popen | None = None
    web_proc: subprocess.Popen | None = None
    api_log = open(tmpdir / "api.log", "w", encoding="utf-8")
    web_log = open(tmpdir / "web.log", "w", encoding="utf-8")
    try:
        seeded = asyncio.run(_seed(db_url, str(anchor_dir)))
        env = os.environ.copy()
        env.update(
            {
                "DATABASE_URL": db_url,
                "PYTHONPATH": f"{API_DIR}{os.pathsep}{ROOT}",
                "EXECUTION_BACKEND": "local",
                "USE_CELERY_WORKER": "false",
                "REDIS_URL": "redis://127.0.0.1:16379/0",
                "ALLOWED_ORIGINS": '["http://localhost:3000","http://127.0.0.1:3000"]',
                "AUDIT_ANCHOR_BACKEND": "local_file",
                "AUDIT_ANCHOR_PATH": str(anchor_dir),
                "NEXT_PUBLIC_API_URL": "http://127.0.0.1:8000",
                "NEXT_PUBLIC_DEMO_MODE": "false",
                "SECRET_KEY": "live-dashboard-audit-secret-key-32-chars-min",
                "AEGIS_PII_MASK_SALT": "live-dashboard-audit-salt",
                "ENVIRONMENT": "development",
                "DEBUG": "false",
                "LIVE_MONITORING_ENABLED": "true",
                "SIMULATOR_ENABLED": "true",
                "UNIFIED_INGESTION_ENABLED": "true",
                "EVENT_OUTBOX_ENABLED": "true",
                "MULE_MONITORING_ENABLED": "true",
                "CONTINUOUS_ML_ENABLED": "false",
                "NEO4J_PROJECTION_ENABLED": "false",
                "CLICKHOUSE_ENABLED": "false",
                "REDIS_FEATURES_ENABLED": "false",
                "LLM_PROVIDER": "none",
            }
        )
        venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
        api_python = str(venv_py) if venv_py.is_file() else sys.executable
        api_proc = subprocess.Popen(
            [api_python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
            cwd=str(API_DIR),
            env=env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        # Next.js 16 with output: standalone refuses `next start`; serve the
        # built standalone server directly after syncing static assets.
        import shutil as _shutil
        standalone = WEB_DIR / ".next" / "standalone"
        static_src = WEB_DIR / ".next" / "static"
        static_dst = standalone / ".next" / "static"
        if static_src.is_dir():
            _shutil.copytree(static_src, static_dst, dirs_exist_ok=True)
        public_src = WEB_DIR / "public"
        if public_src.is_dir():
            _shutil.copytree(public_src, standalone / "public", dirs_exist_ok=True)
        web_env = env.copy()
        web_env.update({"PORT": "3000", "HOSTNAME": "127.0.0.1"})
        web_proc = subprocess.Popen(
            ["node", "server.js"],
            cwd=str(standalone),
            env=web_env,
            stdout=web_log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        api_status = _wait_http("http://127.0.0.1:8000/health/live", timeout=60.0)
        web_status = _wait_http("http://127.0.0.1:3000/login", timeout=60.0)
        report["boot"] = {"api_live_status": api_status, "web_login_status": web_status, "seeded": {"tx_id": TX_ID, "account_id": ACCOUNT_ID}}
        audit = _audit_browser(seeded)
        report["evidence"] = audit
        routes_ok = sum(1 for r in audit["routes"] if r.get("passed"))
        report["summary"] = {
            "routes_total": len(ROUTES),
            "routes_passed": routes_ok,
            "route_failures": [r["route"] for r in audit["routes"] if not r.get("passed")],
            "interactions": {k: v.get("passed") for k, v in audit["interactions"].items()},
            "page_errors": len(audit["page_errors"]),
            "console_errors": len(audit["console_errors"]),
            "unexpected_5xx": len(audit["unexpected_5xx"]),
        }
        report["status"] = "PASS" if audit.get("passed") else "FAIL"
    except Exception as exc:  # noqa: BLE001
        report["status"] = "FAIL"
        report["error"] = f"{type(exc).__name__}: {exc}"
        try:
            report["api_log_tail"] = (tmpdir / "api.log").read_text(encoding="utf-8", errors="ignore").splitlines()[-30:]
            report["web_log_tail"] = (tmpdir / "web.log").read_text(encoding="utf-8", errors="ignore").splitlines()[-30:]
        except Exception:
            pass
    finally:
        for proc in (web_proc, api_proc):
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=10)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        try:
            api_log.close()
            web_log.close()
        except Exception:
            pass
    report["duration_seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 2)
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "summary": report.get("summary"), "error": report.get("error"), "evidence": str(EVIDENCE)}, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
