"""Live ML-service outage/recovery drill.

Stops the locally-running ML inference service (only the uvicorn process
serving ``src.api.app:app`` on port 8080), ingests a transaction, verifies the
continuous ML decision is recorded as UNAVAILABLE without dead-lettering the
event, restarts the real ML service, and verifies the next event is SCORED.
Writes structured evidence JSON (no secrets).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import psutil
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import app.models  # noqa: F401,E402
from app.db.database import AsyncSessionLocal  # noqa: E402
from app.events.outbox import consume_outbox  # noqa: E402
from app.models.continuous_ml import ContinuousMlDecision  # noqa: E402
from app.models.event import EventDeadLetter, EventOutbox  # noqa: E402


def _ml_pids() -> list[int]:
    pids: list[int] = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
        except Exception:
            continue
        if "uvicorn" in cmd and "src.api.app:app" in cmd:
            pids.append(int(proc.info["pid"]))
    return pids


def _stop_ml() -> list[int]:
    pids = _ml_pids()
    for pid in pids:
        try:
            psutil.Process(pid).terminate()
        except psutil.Error:
            pass
    deadline = time.time() + 10
    while time.time() < deadline and _ml_pids():
        time.sleep(0.3)
    for pid in _ml_pids():
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass
    return pids


def _start_ml() -> int | None:
    log_dir = Path(os.environ.get("TEMP", str(ROOT))) / "opencode"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = open(log_dir / "aegis_v3_ml_restart.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.api.app:app", "--host", "127.0.0.1", "--port", "8080"],
        cwd=str(ROOT),
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    for _ in range(60):
        time.sleep(2)
        try:
            resp = httpx.get("http://127.0.0.1:8080/health", timeout=3.0)
            if resp.status_code == 200:
                return int(proc.pid)
        except Exception:
            pass
    return None


def _record(tx_id: str, sender: str, receiver: str) -> dict[str, Any]:
    occurred = datetime.now(timezone.utc)
    return {
        "transaction_id": tx_id,
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": 185000.0,
        "currency": "USD",
        "occurred_at": occurred.isoformat(),
        "source": "ml-outage-drill",
        "transaction_type": "TRANSFER",
        "type": "TRANSFER",
        "step": 320,
        "nameOrig": sender,
        "nameDest": receiver,
        "oldbalanceOrg": 185000.0,
        "newbalanceOrig": 0.0,
        "oldbalanceDest": 0.0,
        "newbalanceDest": 185000.0,
        "channel": "mobile",
        "country": "US",
        "location": "New York",
        "device_id": "DEV-ML-DRILL",
        "ip_address": "10.99.0.1",
    }


async def _drain(org_id: str) -> list[dict[str, Any]]:
    rounds: list[dict[str, Any]] = []
    for _ in range(8):
        result = await consume_outbox(
            AsyncSessionLocal,
            limit=100,
            org_id=org_id,
            max_attempts=2,
            retry_base_seconds=0.1,
            retry_max_seconds=1.0,
        )
        rounds.append(result.as_dict())
        if result.claimed == 0:
            break
        if result.failed and result.published == 0 and result.duplicates == 0:
            break
    return rounds


async def _state(org_id: str, sender: str, tx_id: str, since: datetime) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        decision = (
            await db.execute(
                select(ContinuousMlDecision).where(
                    ContinuousMlDecision.org_id == org_id,
                    ContinuousMlDecision.transaction_id == tx_id,
                )
            )
        ).scalar_one_or_none()
        rows = (
            await db.execute(
                select(EventOutbox).where(
                    EventOutbox.org_id == org_id,
                    EventOutbox.event_type == "transaction.ingested",
                    EventOutbox.aggregate_id == sender,
                )
            )
        ).scalars().all()
        row = rows[-1] if rows else None
        dead = (
            await db.execute(
                select(EventDeadLetter).where(
                    EventDeadLetter.org_id == org_id,
                    EventDeadLetter.event_type == "transaction.ingested",
                    EventDeadLetter.created_at >= since,
                )
            )
        ).scalars().all()
    return {
        "decision_status": decision.status if decision else None,
        "decision_error": decision.error if decision else None,
        "decision_score": decision.score if decision else None,
        "decision_flagged": bool(decision.flagged) if decision else None,
        "decision_alert_id": str(decision.alert_id) if decision and decision.alert_id else None,
        "outbox_status": row.status if row else None,
        "outbox_attempts": int(row.attempts) if row else None,
        "dead_letter_rows_for_org": len(dead),
    }


async def main() -> int:
    base_url = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    admin_email = os.environ.get("AEGIS_VERIFY_ADMIN_EMAIL", "live.admin@aegis.local")
    admin_password = os.environ.get(
        "AEGIS_VERIFY_ADMIN_PASSWORD", "Live_Admin_Pass_2026!"
    )
    evidence_path = Path(
        os.environ.get(
            "AEGIS_ML_OUTAGE_EVIDENCE",
            str(
                ROOT
                / "docs"
                / "v3"
                / "evidence"
                / "2026-12-18-live-ml-outage.json"
            ),
        )
    )
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checks": {},
        "status": "RUNNING",
    }
    checks = report["checks"]
    suffix = uuid.uuid4().hex[:8]
    drill_started = datetime.now(timezone.utc) - timedelta(seconds=1)

    async with httpx.AsyncClient(base_url=base_url, timeout=90.0) as client:
        login = await client.post(
            "/api/v1/auth/login",
            data={"username": admin_email, "password": admin_password},
        )
        login.raise_for_status()
        admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        org_id = str((await client.get("/api/v1/auth/me", headers=admin_headers)).json()["org_id"])
        created = await client.post(
            "/api/v1/service-clients",
            headers=admin_headers,
            json={
                "name": f"ml-outage-{suffix}",
                "scopes": ["ingest:write"],
                "ttl_days": 1,
            },
        )
        created.raise_for_status()
        service_headers = {
            "X-AEGIS-Service-Id": created.json()["client"]["id"],
            "X-AEGIS-Service-Secret": created.json()["secret"],
        }

        stopped = _stop_ml()
        down_health = None
        try:
            resp = await client.get("http://127.0.0.1:8080/health", timeout=2.0)
            down_health = resp.status_code
        except Exception as exc:  # noqa: BLE001
            down_health = type(exc).__name__
        checks["ml_stopped"] = {"pids": stopped, "health_probe": down_health}

        tx_down = f"TX-MLOUT-{suffix}"
        sender_down = f"ACC_MLOUT_{suffix}"
        receiver_down = f"ACC_MLOUT_R_{suffix}"
        ingest_down = await client.post(
            "/api/v1/stream/transactions",
            headers=service_headers,
            json={
                "transactions": [_record(tx_down, sender_down, receiver_down)],
                "source": "ml-outage-drill",
            },
        )
        ingest_down.raise_for_status()
        rounds_down = await _drain(org_id)
        state_down = await _state(org_id, sender_down, tx_down, drill_started)
        checks["ml_outage"] = {
            "ingest": ingest_down.json(),
            "outbox_rounds": rounds_down,
            **state_down,
        }
        assert state_down["decision_status"] == "UNAVAILABLE", checks["ml_outage"]
        assert state_down["outbox_status"] == "PUBLISHED", checks["ml_outage"]

        restart_pid = _start_ml()
        checks["ml_restarted_pid"] = restart_pid
        assert restart_pid is not None, "ML service failed to restart"

        tx_up = f"TX-MLREC-{suffix}"
        sender_up = f"ACC_MLREC_{suffix}"
        receiver_up = f"ACC_MLREC_R_{suffix}"
        ingest_up = await client.post(
            "/api/v1/stream/transactions",
            headers=service_headers,
            json={
                "transactions": [_record(tx_up, sender_up, receiver_up)],
                "source": "ml-outage-drill",
            },
        )
        ingest_up.raise_for_status()
        rounds_up = await _drain(org_id)
        state_up = await _state(org_id, sender_up, tx_up, drill_started)
        checks["ml_recovery"] = {
            "ingest": ingest_up.json(),
            "outbox_rounds": rounds_up,
            **state_up,
        }
        assert state_up["decision_status"] == "SCORED", checks["ml_recovery"]
        assert state_up["decision_flagged"] is True, checks["ml_recovery"]
        assert state_up["outbox_status"] == "PUBLISHED", checks["ml_recovery"]

    report["status"] = "PASS"
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "evidence": str(evidence_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
