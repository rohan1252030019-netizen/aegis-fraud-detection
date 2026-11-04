"""
Canonical AEGIS pipeline stage definitions.

`config/pipeline_stages.json` is the single source of truth. The API, the
orchestrator trace, the investigation job state and the generated web constant
all read from this module so the documented stage list cannot drift again.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable


def config_path() -> Path:
    override = os.getenv("AEGIS_CONFIG_DIR")
    base = Path(override) if override else Path(__file__).resolve().parents[1] / "config"
    return base / "pipeline_stages.json"


def load_pipeline_stages(path: Path | None = None) -> list[dict[str, str]]:
    source = path or config_path()
    with source.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    stages = payload.get("stages", [])
    if not stages:
        raise ValueError(f"No pipeline stages defined in {source}")
    seen: set[str] = set()
    for item in stages:
        for key in ("stage", "label", "desc"):
            if not item.get(key):
                raise ValueError(f"Pipeline stage missing '{key}' in {source}: {item!r}")
        if item["stage"] in seen:
            raise ValueError(f"Duplicate pipeline stage '{item['stage']}' in {source}")
        seen.add(item["stage"])
    return stages


PIPELINE_STAGES: list[dict[str, str]] = load_pipeline_stages()
STAGE_NAMES: list[str] = [stage["stage"] for stage in PIPELINE_STAGES]
STAGE_BY_NAME: dict[str, dict[str, str]] = {stage["stage"]: stage for stage in PIPELINE_STAGES}

# Stages executed inside AegisPipelineOrchestrator. Ingestion and dossier
# packaging are owned by InvestigationJob.
ORCHESTRATOR_STAGES: list[str] = [
    stage["stage"] for stage in PIPELINE_STAGES if stage.get("executed_by") == "orchestrator"
]


def validate_stage_order(names: Iterable[str], expected: list[str] | None = None) -> None:
    """Raise if a trace is not an ordered subsequence of the canonical stages."""
    expected = expected or STAGE_NAMES
    position = 0
    for name in names:
        if name not in STAGE_BY_NAME:
            raise ValueError(f"Unknown pipeline stage '{name}'")
        try:
            position = expected.index(name, position) + 1
        except ValueError as exc:
            raise ValueError(f"Pipeline stage '{name}' is out of canonical order") from exc


def stage_metadata(name: str) -> dict[str, Any]:
    try:
        return dict(STAGE_BY_NAME[name])
    except KeyError as exc:
        raise KeyError(f"Unknown pipeline stage '{name}'") from exc
