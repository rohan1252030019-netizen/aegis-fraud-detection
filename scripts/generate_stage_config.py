#!/usr/bin/env python
"""Generate the web stage constant from config/pipeline_stages.json.

Usage:
    python scripts/generate_stage_config.py           # write the TypeScript file
    python scripts/generate_stage_config.py --check   # fail if it is out of date
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.pipeline_stages import PIPELINE_STAGES  # noqa: E402

OUTPUT = ROOT / "apps" / "web" / "src" / "lib" / "pipelineStages.ts"


def render_ts() -> str:
    lines = [
        "// AUTO-GENERATED FILE - DO NOT EDIT BY HAND.",
        "// Source: config/pipeline_stages.json",
        "// Regenerate: python scripts/generate_stage_config.py",
        "",
        "export interface PipelineStageDefinition {",
        "  stage: string;",
        "  label: string;",
        "  desc: string;",
        "}",
        "",
        "export const PIPELINE_STAGES: PipelineStageDefinition[] = [",
    ]
    for stage in PIPELINE_STAGES:
        lines.append(
            "  { stage: %s, label: %s, desc: %s },"
            % (
                json.dumps(stage["stage"]),
                json.dumps(stage["label"]),
                json.dumps(stage["desc"]),
            )
        )
    lines.extend(["];", ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify without writing")
    args = parser.parse_args()

    rendered = render_ts()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != rendered:
            print(f"Out of date: {OUTPUT}. Run python scripts/generate_stage_config.py")
            return 1
        print("Pipeline stage config is in sync.")
        return 0

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
