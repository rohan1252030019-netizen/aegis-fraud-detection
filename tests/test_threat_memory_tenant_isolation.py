"""AEGIS - Test Suite for Threat Memory Tenant Isolation & Vector Validation."""
import shutil
import tempfile
import pytest

from ml.threat_memory.store import (
    ThreatMemoryStore,
    ThreatPatternRecord,
    validate_signature,
)
from app.models.threat_memory import ThreatPatternRecordModel


def test_vector_dimension_validation():
    # Valid 8-dim float vector
    valid_sig = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    res = validate_signature(valid_sig, expected_dim=8)
    assert len(res) == 8
    assert res == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]

    # Invalid dimension (<8 or >8)
    with pytest.raises(ValueError, match="dimension mismatch"):
        validate_signature([1.0, 2.0], expected_dim=8)

    with pytest.raises(ValueError, match="dimension mismatch"):
        validate_signature([1.0] * 9, expected_dim=8)

    # Non-finite floats (NaN, Inf)
    with pytest.raises(ValueError, match="not finite"):
        validate_signature([1.0, 2.0, float("nan"), 4.0, 5.0, 6.0, 7.0, 8.0])

    with pytest.raises(ValueError, match="not finite"):
        validate_signature([1.0, 2.0, float("inf"), 4.0, 5.0, 6.0, 7.0, 8.0])

    # Non-numeric
    with pytest.raises(ValueError, match="not numeric"):
        validate_signature([1.0, "bad_val", 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])


def test_tenant_isolation_and_quarantine():
    temp_dir = tempfile.mkdtemp()
    try:
        store = ThreatMemoryStore(storage_dir=temp_dir)
        # Seeds should exist
        assert store.status()["synthetic_seed_records"] == 3

        org_a = "00000000-0000-0000-0000-00000000000a"
        org_b = "00000000-0000-0000-0000-00000000000b"

        # Add confirmed pattern to Org A
        sig_a = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0]
        rec_a = ThreatPatternRecord(
            pattern_id="TP_ORG_A_001",
            pattern_type="FAN_OUT_DISPERSAL",
            account_id="ACC_ORG_A",
            risk_score=95.0,
            confirmed_status="TRUE_POSITIVE",
            feature_signature=sig_a,
            topology_description="Org A specific syndicate",
            origin="INVESTIGATOR_CONFIRMED",
            org_id=org_a,
            verification_status="VERIFIED",
        )
        store.add_threat_pattern(rec_a)

        # Add unverified pattern to Org B (should be auto-quarantined)
        sig_b = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0]
        rec_b = ThreatPatternRecord(
            pattern_id="TP_ORG_B_001",
            pattern_type="RAPID_PASSTHROUGH",
            account_id="ACC_ORG_B",
            risk_score=85.0,
            confirmed_status="UNDER_REVIEW",
            feature_signature=sig_b,
            topology_description="Org B suspicious pattern",
            origin="AUTOMATED_INGESTION",
            org_id=org_b,
        )
        store.add_threat_pattern(rec_b, quarantine_unverified=True)

        assert rec_b.verification_status == "UNVERIFIED_QUARANTINE"

        # Search from Org A:
        # Org A should see rec_a and global seeds, but NOT rec_b
        matches_a = store.search_similar_patterns(sig_a, top_k=10, org_id=org_a)
        matched_ids_a = {m["pattern_id"] for m in matches_a}
        assert "TP_ORG_A_001" in matched_ids_a
        assert "TP_ORG_B_001" not in matched_ids_a

        # Search from Org B:
        # rec_b is quarantined, so it should not appear unless include_unverified=True
        matches_b_normal = store.search_similar_patterns(sig_b, top_k=10, org_id=org_b)
        matched_ids_b_normal = {m["pattern_id"] for m in matches_b_normal}
        assert "TP_ORG_A_001" not in matched_ids_b_normal  # Tenant isolation
        assert "TP_ORG_B_001" not in matched_ids_b_normal  # Quarantined

        matches_b_unverified = store.search_similar_patterns(
            sig_b, top_k=10, org_id=org_b, include_unverified=True
        )
        matched_ids_b_unverified = {m["pattern_id"] for m in matches_b_unverified}
        assert "TP_ORG_B_001" in matched_ids_b_unverified
        assert "TP_ORG_A_001" not in matched_ids_b_unverified  # Tenant isolation still holds!

        # Promote Org B pattern
        promoted = store.verify_pattern("TP_ORG_B_001", org_id=org_b)
        assert promoted is True
        matches_b_promoted = store.search_similar_patterns(sig_b, top_k=10, org_id=org_b)
        assert "TP_ORG_B_001" in {m["pattern_id"] for m in matches_b_promoted}

        # Duplicate pattern rejection in same org
        with pytest.raises(ValueError, match="already exists"):
            store.add_threat_pattern(rec_a)

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_threat_pattern_record_model_schema():
    model = ThreatPatternRecordModel(
        pattern_id="TP_TEST_001",
        pattern_type="TEST_TYPE",
        account_id="ACC_001",
        risk_score=90.0,
        confirmed_status="TRUE_POSITIVE",
        feature_signature=[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
        embedding_dim=8,
        topology_description="Test pattern",
    )
    d = model.to_dict()
    assert d["pattern_id"] == "TP_TEST_001"
    assert d["embedding_dim"] == 8
    assert len(d["feature_signature"]) == 8
