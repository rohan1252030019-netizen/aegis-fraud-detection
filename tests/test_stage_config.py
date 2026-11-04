"""The documented pipeline must match the code and the UI."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.pipeline_stages import (  # noqa: E402
    ORCHESTRATOR_STAGES,
    PIPELINE_STAGES,
    STAGE_NAMES,
    validate_stage_order,
)
from generate_stage_config import OUTPUT, render_ts  # noqa: E402


def test_canonical_stage_list_is_unique_and_ordered():
    assert len(STAGE_NAMES) == 12
    assert len(set(STAGE_NAMES)) == 12
    assert STAGE_NAMES[0] == "DATA_INGESTION"
    assert STAGE_NAMES[-1] == "FINAL_DOSSIER"
    validate_stage_order(STAGE_NAMES)
    validate_stage_order(ORCHESTRATOR_STAGES)


def test_orchestrator_stages_are_the_canonical_middle():
    assert ORCHESTRATOR_STAGES == [name for name in STAGE_NAMES if name not in {"DATA_INGESTION", "FINAL_DOSSIER"}]


def test_investigation_manager_uses_canonical_definition():
    from app.services.investigation_manager import STAGE_DEFINITIONS

    assert STAGE_DEFINITIONS == PIPELINE_STAGES


def test_generated_typescript_is_in_sync():
    assert OUTPUT.read_text(encoding="utf-8") == render_ts()


def test_readme_documents_every_canonical_stage():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for stage in PIPELINE_STAGES:
        assert stage["stage"] in readme, f"README is missing stage {stage['stage']}"
        assert stage["label"] in readme, f"README is missing label {stage['label']}"


def test_config_json_is_valid_and_versioned():
    payload = json.loads((ROOT / "config" / "pipeline_stages.json").read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert len(payload["stages"]) == len(PIPELINE_STAGES)
