"""Detection thresholds must come from one YAML source and actually change behaviour."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import sys

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.features import config_loader  # noqa: E402
from ml.features.p0_signals import P0Config, compute_account_p0_signals  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402

CONFIG_PATH = ROOT / "config" / "detection_thresholds.yaml"


def _drain_frame(amount: float = 8700.0, balance: float = 10000.0) -> pd.DataFrame:
    t0 = datetime(2026, 6, 15, 9, 0, tzinfo=timezone.utc)
    frame = pd.DataFrame(
        [
            {
                "transaction_id": "DRAIN_0",
                "sender_account_id": "ACC_DRAIN",
                "receiver_account_id": "M0",
                "amount": 100.0,
                "account_balance": balance,
                "timestamp": t0.isoformat(),
                "device_id": "OLD_DEVICE",
                "channel": "NET_BANKING",
            },
            {
                "transaction_id": "DRAIN_1",
                "sender_account_id": "ACC_DRAIN",
                "receiver_account_id": "M1",
                "amount": amount,
                "account_balance": balance,
                "timestamp": (t0 + pd.Timedelta(hours=1)).isoformat(),
                "device_id": "NEW_DEVICE",
                "channel": "NET_BANKING",
            },
        ]
    )
    frame["ts"] = pd.to_datetime(frame["timestamp"], utc=True)
    return frame


def test_yaml_balance_drain_threshold_changes_high_count(tmp_path, monkeypatch):
    custom = tmp_path / "thresholds.yaml"
    custom.write_text("balance_drain_alert_ratio: 0.90\n", encoding="utf-8")
    monkeypatch.setenv("AEGIS_DETECTION_CONFIG", str(custom))
    config_loader.load_detection_thresholds.cache_clear()
    try:
        cfg = P0Config()
        assert cfg.balance_drain_alert_ratio == pytest.approx(0.90)
        out = compute_account_p0_signals(
            "ACC_DRAIN",
            _drain_frame(),
            _drain_frame(),
            pd.DataFrame(),
            cfg=cfg,
        )
        assert out["features"]["balance_drain_ratio_max"] == pytest.approx(0.87)
        assert out["features"]["balance_drain_high_count"] == 0.0
    finally:
        config_loader.load_detection_thresholds.cache_clear()

    monkeypatch.delenv("AEGIS_DETECTION_CONFIG", raising=False)
    config_loader.load_detection_thresholds.cache_clear()
    try:
        out_default = compute_account_p0_signals(
            "ACC_DRAIN",
            _drain_frame(),
            _drain_frame(),
            pd.DataFrame(),
            cfg=P0Config(),
        )
        assert out_default["features"]["balance_drain_high_count"] == 1.0
        assert out_default["new_device_with_drain"] is True
    finally:
        config_loader.load_detection_thresholds.cache_clear()


def test_drain_087_with_new_device_triggers_ato_at_yaml_threshold():
    frame = _drain_frame()
    result = TemporalAnalysisEngine().analyze_rules("ACC_DRAIN", frame)
    patterns = [p["pattern"] for p in result[1]]
    assert "ATO_BALANCE_DRAIN" in patterns


def test_yaml_keys_and_code_references_match():
    yaml_keys = set(yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")))
    source_files = [
        ROOT / "ml" / "features" / "p0_signals.py",
        ROOT / "ml" / "features" / "p1_p2_signals.py",
        ROOT / "ml" / "temporal" / "engine.py",
        ROOT / "ml" / "graph" / "intelligence_v2.py",
        ROOT / "ml" / "graph" / "engine.py",
        ROOT / "ml" / "threat_memory" / "store.py",
    ]
    sources = [path.read_text(encoding="utf-8") for path in source_files]
    all_text = "\n".join(sources)

    reference_re = re.compile(
        r'(?:_cfg_default|tcfg\.get|cfg\.get|thresholds\.get|load_detection_thresholds\(\)\.get)'
        r'\(\s*["\']([a-z0-9_]+)["\']'
    )
    code_keys: set[str] = set()
    for text in sources:
        code_keys.update(reference_re.findall(text))

    assert not (code_keys - yaml_keys), f"code reads keys absent from YAML: {sorted(code_keys - yaml_keys)}"
    assert not (yaml_keys - code_keys), f"YAML keys are dead (never read): {sorted(yaml_keys - code_keys)}"
    for key in yaml_keys:
        assert f'"{key}"' in all_text or f"'{key}'" in all_text
