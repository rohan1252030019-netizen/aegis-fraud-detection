"""B6: one orchestrator, durable threat memory, and real feedback signatures."""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.api.v1 import cases as cases_api  # noqa: E402
from app.api.v1 import system_health  # noqa: E402
from app.services.pipeline_orchestrator import pipeline_orchestrator  # noqa: E402
from ml.behavioral.detector import BEHAVIORAL_FEATURES  # noqa: E402
from ml.threat_memory.store import (  # noqa: E402
    SEED_PATTERN_IDS,
    SYNTHETIC_SEED,
    ThreatMemoryStore,
    ThreatPatternRecord,
)


def _store(tmp_path: Path) -> ThreatMemoryStore:
    return ThreatMemoryStore(storage_dir=str(tmp_path))


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "transaction_id": "TX_1",
                "sender_account_id": "ACC_FEEDBACK_1",
                "receiver_account_id": "ACC_OTHER_1",
                "amount": 9000.0,
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "timestamp": "2026-01-01T10:00:00+00:00",
            },
            {
                "transaction_id": "TX_2",
                "sender_account_id": "ACC_FEEDBACK_1",
                "receiver_account_id": "ACC_OTHER_2",
                "amount": 4500.0,
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "timestamp": "2026-01-01T11:00:00+00:00",
            },
            {
                "transaction_id": "TX_3",
                "sender_account_id": "ACC_OTHER_3",
                "receiver_account_id": "ACC_FEEDBACK_1",
                "amount": 1200.0,
                "currency": "USD",
                "transaction_type": "TRANSFER",
                "timestamp": "2026-01-02T09:00:00+00:00",
            },
        ]
    )


class _Case:
    def __init__(self, case_number="CASE-20260101-0001", title="Mule account ACC_FEEDBACK_1"):
        self.case_number = case_number
        self.title = title
        self.description = ""


def test_seeded_records_are_explicitly_synthetic(tmp_path):
    store = _store(tmp_path)
    seeded = [r for r in store.records if r.pattern_id in SEED_PATTERN_IDS]
    assert len(seeded) == 3
    for record in seeded:
        assert record.origin == SYNTHETIC_SEED
        assert record.topology_description.startswith("SYNTHETIC SEED:")
        assert record.analyst_notes.startswith("SYNTHETIC SEED:")
    status = store.status()
    assert status["synthetic_seed_records"] == 3
    assert status["degraded"] is False


def test_legacy_seed_file_is_relabelled_on_load(tmp_path):
    legacy = [
        {
            "pattern_id": "TP_MULE_FANOUT_001",
            "pattern_type": "FAN_OUT_DISPERSAL",
            "account_id": "ACC_HIST_901",
            "risk_score": 94.0,
            "confirmed_status": "TRUE_POSITIVE",
            "feature_signature": [1.0] * 8,
            "topology_description": "old wording",
            "analyst_notes": "old notes",
        }
    ]
    (tmp_path / "threat_patterns.json").write_text(json.dumps(legacy), encoding="utf-8")
    store = _store(tmp_path)
    assert store.records[0].origin == SYNTHETIC_SEED
    assert store.records[0].topology_description.startswith("SYNTHETIC SEED:")
    assert store.records[0].analyst_notes.startswith("SYNTHETIC SEED:")


def test_writes_are_atomic_and_leave_no_temp_files(tmp_path):
    store = _store(tmp_path)
    store.add_threat_pattern(
        ThreatPatternRecord(
            pattern_id="TP_TEST_1",
            pattern_type="TEST",
            account_id="ACC_1",
            risk_score=50.0,
            confirmed_status="NEEDS_REVIEW",
            feature_signature=[0.1] * 8,
            topology_description="test",
        )
    )
    leftovers = list(tmp_path.glob("*.tmp"))
    assert leftovers == []
    payload = json.loads((tmp_path / "threat_patterns.json").read_text(encoding="utf-8"))
    assert any(row["pattern_id"] == "TP_TEST_1" for row in payload)


def test_corrupt_store_is_quarantined_not_overwritten(tmp_path):
    (tmp_path / "threat_patterns.json").write_text("{not json", encoding="utf-8")
    store = _store(tmp_path)
    assert store.degraded is True
    assert store.records == []
    assert store.quarantine_path is not None
    assert Path(store.quarantine_path).exists()
    assert store.status()["degraded"] is True
    assert (tmp_path / "threat_patterns.json").exists() is False


def test_concurrent_writes_are_serialised(tmp_path):
    store = _store(tmp_path)
    before = len(store.records)

    def add(i: int):
        store.add_threat_pattern(
            ThreatPatternRecord(
                pattern_id=f"TP_CONCURRENT_{i}",
                pattern_type="TEST",
                account_id=f"ACC_{i}",
                risk_score=10.0,
                confirmed_status="NEEDS_REVIEW",
                feature_signature=[0.0] * 8,
                topology_description="concurrent",
            )
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add, range(40)))

    payload = json.loads((tmp_path / "threat_patterns.json").read_text(encoding="utf-8"))
    assert len(payload) == before + 40


def test_feedback_signature_is_real_not_a_constant():
    df = _frame()
    expected = pipeline_orchestrator.behavioral_detector.extract_features(
        "ACC_FEEDBACK_1", df
    )
    record = cases_api.build_feedback_record(
        case=_Case(),
        account_id="ACC_FEEDBACK_1",
        df=df,
        decision="TRUE_POSITIVE",
        notes="confirmed mule",
        analyst_name="Analyst A",
    )
    assert record.feature_signature == [expected[name] for name in BEHAVIORAL_FEATURES]
    assert record.feature_signature != [20.0, 5000.0, 1000.0, 1.0, 5.0, 10.0, 2.0, 0.3]
    assert record.origin == "INVESTIGATOR_FEEDBACK"
    assert record.source_case == "CASE-20260101-0001"
    assert "Analyst A" in record.analyst_notes


def test_feedback_signature_changes_with_the_account_behaviour():
    other = _frame().copy()
    other["amount"] = other["amount"] * 3.0
    base = cases_api.build_feedback_record(
        _Case(), "ACC_FEEDBACK_1", _frame(), "TRUE_POSITIVE", "", "A"
    )
    scaled = cases_api.build_feedback_record(
        _Case(), "ACC_FEEDBACK_1", other, "TRUE_POSITIVE", "", "A"
    )
    assert base.feature_signature != scaled.feature_signature


def test_case_account_resolution_never_invents_an_id():
    assert cases_api._resolve_case_account(_Case(), None) == "ACC_FEEDBACK_1"
    assert cases_api._resolve_case_account(_Case(title="no account here"), None) is None
    assert (
        cases_api._resolve_case_account(_Case(title="no account here"), "ACC_EXPLICIT")
        == "ACC_EXPLICIT"
    )


def test_api_and_health_use_the_single_orchestrator():
    assert cases_api.orchestrator is pipeline_orchestrator
    assert cases_api.threat_store is pipeline_orchestrator.threat_memory
    assert system_health.threat_store is pipeline_orchestrator.threat_memory
    assert system_health.behavioral_detector is pipeline_orchestrator.behavioral_detector
    assert (
        system_health.transformer_engine
        is pipeline_orchestrator.temporal_engine.transformer_engine
    )
    assert system_health.ollama_client is pipeline_orchestrator.ollama_client


def test_no_runtime_llm_monkeypatch_remains():
    offenders = []
    for path in list((ROOT / "apps" / "api" / "app").rglob("*.py")) + list(
        (ROOT / "scripts").rglob("*.py")
    ):
        text = path.read_text(encoding="utf-8")
        if "is_available = lambda" in text or "_cached_available = False" in text:
            offenders.append(path)
    assert offenders == []


def test_upload_and_cases_import_one_orchestrator_module():
    upload_text = (ROOT / "apps" / "api" / "app" / "api" / "v1" / "accounts_transactions.py").read_text(
        encoding="utf-8"
    )
    assert "from app.services.pipeline_orchestrator import pipeline_orchestrator" in upload_text
    assert "AegisPipelineOrchestrator()" not in upload_text
