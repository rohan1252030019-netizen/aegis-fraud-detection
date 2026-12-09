"""Tests for Task B: Trusted-proxy JA3 TLS fingerprint extraction, spoofing defense,
PII masking, configurable P0 JA3 signals, Alembic 0006 upgrade/downgrade, and org isolation."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.ja3 import extract_trusted_ja3_hash, is_valid_ja3_hash  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from ml.features.p0_signals import P0Config, build_shared_ja3_context  # noqa: E402
from ml.features.privacy import mask_ja3_for_log, sanitize_log_telemetry  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402


def _mock_request(ja3_header: str, *, client_ip: str = "10.0.1.5", proxy_secret: str = ""):
    headers = {}
    if ja3_header is not None:
        headers["X-JA3-Hash"] = ja3_header
    if proxy_secret:
        headers["X-Proxy-Secret"] = proxy_secret
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=client_ip))


def test_ja3_header_validation_trust_policy_and_pii_masking():
    valid_hex = "b32309a26951912be7dba376398abc3b"
    assert is_valid_ja3_hash(valid_hex) is True
    assert is_valid_ja3_hash(valid_hex.upper()) is False
    assert is_valid_ja3_hash("shorthex") is False
    assert is_valid_ja3_hash("b32309a26951912be7dba376398abc3z") is False

    # Flag OFF -> always ignored
    cfg_off = SimpleNamespace(ENABLE_JA3_SIGNAL=False, JA3_PROXY_SHARED_SECRET="sec", JA3_TRUSTED_PROXIES=["10.0.0.0/8"])
    assert extract_trusted_ja3_hash(_mock_request(valid_hex, proxy_secret="sec"), cfg_off) is None

    # No proxy policy -> fail closed
    cfg_none = SimpleNamespace(ENABLE_JA3_SIGNAL=True, JA3_PROXY_SHARED_SECRET="", JA3_TRUSTED_PROXIES=[])
    assert extract_trusted_ja3_hash(_mock_request(valid_hex), cfg_none) is None

    # Untrusted IP / wrong secret -> ignored (anti-spoofing)
    cfg_both = SimpleNamespace(ENABLE_JA3_SIGNAL=True, JA3_PROXY_SHARED_SECRET="top-secret", JA3_TRUSTED_PROXIES=["10.0.0.0/8"])
    assert extract_trusted_ja3_hash(_mock_request(valid_hex, client_ip="203.0.113.9", proxy_secret="top-secret"), cfg_both) is None
    assert extract_trusted_ja3_hash(_mock_request(valid_hex, client_ip="10.0.1.5", proxy_secret="wrong"), cfg_both) is None
    assert extract_trusted_ja3_hash(_mock_request("INVALID_HEX", client_ip="10.0.1.5", proxy_secret="top-secret"), cfg_both) is None

    # Trusted proxy + secret + valid lowercase 32-hex -> accepted
    assert extract_trusted_ja3_hash(_mock_request(valid_hex, client_ip="10.0.1.5", proxy_secret="top-secret"), cfg_both) == valid_hex

    # PII masking never leaks raw JA3 string in sanitized logs
    masked = mask_ja3_for_log(valid_hex)
    assert masked.startswith("ja3_") and valid_hex not in masked
    san = sanitize_log_telemetry({"ja3_hash": valid_hex, "nested": {"ip_address": "1.2.3.4"}})
    assert valid_hex not in str(san)
    assert "1.2.3.4" not in str(san)


def test_ja3_p0_signals_thresholds_allowlist_and_cap():
    t0 = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    bot_ja3 = "b32309a26951912be7dba376398abc3b"  # known_automation_ja3 in config/ja3_fingerprints.json
    chrome_ja3 = "773906b0efdefa24a7f2b8eb6985bf37"  # popular_browser_allowlist in config/ja3_fingerprints.json
    custom_ja3 = "11112222333344445555666677778888"

    rows = [
        # 3 distinct accounts share custom_ja3 within 10 minutes
        {"transaction_id": "J1", "sender_account_id": "ACC_1", "receiver_account_id": "ACC_R1", "amount": 100.0, "timestamp": t0.isoformat(), "ja3_hash": custom_ja3},
        {"transaction_id": "J2", "sender_account_id": "ACC_2", "receiver_account_id": "ACC_R2", "amount": 110.0, "timestamp": (t0 + timedelta(minutes=2)).isoformat(), "ja3_hash": custom_ja3},
        {"transaction_id": "J3", "sender_account_id": "ACC_3", "receiver_account_id": "ACC_R3", "amount": 120.0, "timestamp": (t0 + timedelta(minutes=4)).isoformat(), "ja3_hash": custom_ja3},
        # 3 distinct accounts share Chrome browser JA3 -> MUST NOT trigger allowlisted browser
        {"transaction_id": "B1", "sender_account_id": "ACC_CHR1", "receiver_account_id": "ACC_R4", "amount": 100.0, "timestamp": t0.isoformat(), "ja3_hash": chrome_ja3},
        {"transaction_id": "B2", "sender_account_id": "ACC_CHR2", "receiver_account_id": "ACC_R5", "amount": 105.0, "timestamp": (t0 + timedelta(minutes=2)).isoformat(), "ja3_hash": chrome_ja3},
        {"transaction_id": "B3", "sender_account_id": "ACC_CHR3", "receiver_account_id": "ACC_R6", "amount": 115.0, "timestamp": (t0 + timedelta(minutes=4)).isoformat(), "ja3_hash": chrome_ja3},
        # ACC_ROT uses bot JA3 + rotates across 4 distinct JA3 hashes -> capped weak-to-moderate boost
        {"transaction_id": "R1", "sender_account_id": "ACC_ROT", "receiver_account_id": "ACC_RR1", "amount": 50.0, "timestamp": (t0 + timedelta(hours=3)).isoformat(), "ja3_hash": bot_ja3},
        {"transaction_id": "R2", "sender_account_id": "ACC_ROT", "receiver_account_id": "ACC_RR2", "amount": 55.0, "timestamp": (t0 + timedelta(hours=3, minutes=5)).isoformat(), "ja3_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
        {"transaction_id": "R3", "sender_account_id": "ACC_ROT", "receiver_account_id": "ACC_RR3", "amount": 60.0, "timestamp": (t0 + timedelta(hours=3, minutes=10)).isoformat(), "ja3_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
        {"transaction_id": "R4", "sender_account_id": "ACC_ROT", "receiver_account_id": "ACC_RR4", "amount": 65.0, "timestamp": (t0 + timedelta(hours=3, minutes=15)).isoformat(), "ja3_hash": "cccccccccccccccccccccccccccccccc"},
    ]
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)

    engine = TemporalAnalysisEngine()

    # Flag OFF -> zero JA3 contribution or pattern
    cfg_off = P0Config(enable_ja3_signal=False)
    score_off, pats_off, _ = engine.analyze_rules("ACC_ROT", df, p0_config=cfg_off)
    assert not any("JA3" in p["pattern"] for p in pats_off)

    # Flag ON -> weak-to-moderate signal capped at <= 25.0 pts without other risk drivers
    cfg_on = P0Config(enable_ja3_signal=True)
    ctx = build_shared_ja3_context(df, cfg=cfg_on)
    assert ctx["ACC_1"][0] == 3
    assert "ACC_CHR1" not in ctx  # Popular Chrome allowlisted

    s_shared, p_shared, _ = engine.analyze_rules("ACC_1", df, p0_config=cfg_on, shared_ja3_stats=ctx.get("ACC_1"))
    assert any(p["pattern"] == "SHARED_JA3_ACCOUNTS" for p in p_shared)
    assert s_shared <= 25.0

    s_chr, p_chr, _ = engine.analyze_rules("ACC_CHR1", df, p0_config=cfg_on, shared_ja3_stats=ctx.get("ACC_CHR1"))
    assert not any("JA3" in p["pattern"] for p in p_chr)
    assert s_chr == 0.0

    s_rot, p_rot, _ = engine.analyze_rules("ACC_ROT", df, p0_config=cfg_on, shared_ja3_stats=ctx.get("ACC_ROT"))
    rot_names = {p["pattern"] for p in p_rot}
    assert {"JA3_KNOWN_AUTOMATION", "JA3_ROTATION"}.issubset(rot_names)
    # JA3 alone is never high-confidence (> 25 pts)
    assert s_rot - score_off <= 25.0


def test_alembic_0006_reversible_and_org_scoped_upload_ja3(tmp_path: Path, monkeypatch):
    db_file = tmp_path / f"ja3_{uuid.uuid4().hex[:8]}.db"
    alembic_cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT / "apps" / "api" / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")

    # Upgrade to head (0006) then downgrade to 0005 cleanly, then upgrade back to head
    command.upgrade(alembic_cfg, "head")
    con = sqlite3.connect(db_file)
    cols_up = {r[1] for r in con.execute("PRAGMA table_info('transactions')").fetchall()}
    assert "ja3_hash" in cols_up
    con.close()

    command.downgrade(alembic_cfg, "0005_tenant_unique_accounts_transactions")
    con = sqlite3.connect(db_file)
    cols_down = {r[1] for r in con.execute("PRAGMA table_info('transactions')").fetchall()}
    assert "ja3_hash" not in cols_down
    con.close()

    command.upgrade(alembic_cfg, "head")

    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", factory)
    monkeypatch.setattr("app.db.database.engine", eng)
    monkeypatch.setattr("app.db.database.AsyncSessionLocal", factory)
    monkeypatch.setattr(settings, "ENABLE_JA3_SIGNAL", True)
    monkeypatch.setattr(settings, "JA3_PROXY_SHARED_SECRET", "proxy-sec-123")
    monkeypatch.setattr(settings, "JA3_TRUSTED_PROXIES", [])

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)

    try:
        async def _seed():
            async with factory() as db:
                o1 = Organization(name="OrgJA3A", slug=f"ja-{uuid.uuid4().hex[:6]}")
                o2 = Organization(name="OrgJA3B", slug=f"jb-{uuid.uuid4().hex[:6]}")
                db.add_all([o1, o2])
                await db.flush()
                u1 = User(org_id=o1.id, email="a@ja3.test", hashed_password=get_password_hash("AdminPass!123"), full_name="A", role=UserRole.ADMIN.value)
                u2 = User(org_id=o2.id, email="b@ja3.test", hashed_password=get_password_hash("AdminPass!123"), full_name="B", role=UserRole.ADMIN.value)
                db.add_all([u1, u2])
                await db.commit()
                return (o1.id, u1.id), (o2.id, u2.id)

        (o1, u1), (o2, u2) = asyncio.run(_seed())
        tok1 = create_access_token({"sub": str(u1), "org_id": str(o1), "role": UserRole.ADMIN.value})
        tok2 = create_access_token({"sub": str(u2), "org_id": str(o2), "role": UserRole.ADMIN.value})

        bot_ja3 = "b32309a26951912be7dba376398abc3b"
        csv_bytes = (
            b"transaction_id,sender_account_id,receiver_account_id,amount,currency,timestamp\n"
            b"TX_J_1,ACC_JX1,ACC_JX2,150.0,INR,2026-09-01T10:00:00Z\n"
        )
        with client:
            # Spoofed (wrong secret) -> ja3_hash MUST NOT be stored
            r_spoof = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok2}", "X-JA3-Hash": bot_ja3, "X-Proxy-Secret": "evil"},
                files={"file": ("spoof.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert r_spoof.status_code == 200

            # Trusted proxy -> ja3_hash stored for Org1 only
            r_ok = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok1}", "X-JA3-Hash": bot_ja3, "X-Proxy-Secret": "proxy-sec-123"},
                files={"file": ("trusted.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert r_ok.status_code == 200

        async def _verify_db():
            async with factory() as db:
                t1 = (await db.execute(select(Transaction).where(Transaction.org_id == o1))).scalar_one()
                t2 = (await db.execute(select(Transaction).where(Transaction.org_id == o2))).scalar_one()
                assert t1.ja3_hash == bot_ja3
                assert (t1.metadata_json or {}).get("ja3_hash") == bot_ja3
                assert t2.ja3_hash is None

        asyncio.run(_verify_db())
    finally:
        asyncio.run(eng.dispose())
