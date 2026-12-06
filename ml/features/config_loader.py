"""AEGIS Centralized Detection Config Loader (YAML + Settings fallback)."""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "detection_thresholds.yaml"


def _active_config_path() -> Path:
    """Resolve the YAML path, allowing an explicit ``AEGIS_DETECTION_CONFIG`` override."""
    override = os.environ.get("AEGIS_DETECTION_CONFIG", "").strip()
    return Path(override) if override else DEFAULT_CONFIG_PATH


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val in ("true", "True"):
        return True
    if val in ("false", "False"):
        return False
    if val == "[]":
        return []
    if val == "{}":
        return {}
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        try:
            return json.loads(val)
        except Exception:
            return [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
    try:
        if "." in val or "e" in val.lower():
            return float(val)
        return int(val)
    except ValueError:
        return val


def _simple_yaml_load(text: str) -> dict[str, Any]:
    """Dependency-free subset YAML loader handling comments, scalars, lists, and 1-level maps."""
    data: dict[str, Any] = {}
    current_map_key: str | None = None
    for raw_line in text.splitlines():
        no_comment = raw_line.split("#", 1)[0].rstrip()
        if not no_comment.strip():
            continue
        indent = len(no_comment) - len(no_comment.lstrip(" "))
        stripped = no_comment.strip()
        if indent > 0 and current_map_key is not None and ":" in stripped:
            sub_k, sub_v = stripped.split(":", 1)
            sub_dict = data.setdefault(current_map_key, {})
            if isinstance(sub_dict, dict):
                sub_dict[sub_k.strip()] = _parse_scalar(sub_v)
            continue
        if ":" in stripped:
            k, v = stripped.split(":", 1)
            k = k.strip()
            v = v.strip()
            if v == "":
                data[k] = {}
                current_map_key = k
            else:
                data[k] = _parse_scalar(v)
                current_map_key = None
    return data


@lru_cache(maxsize=4)
def load_detection_thresholds(path: str | None = None) -> dict[str, Any]:
    """Load detection thresholds cleanly from ``config/detection_thresholds.yaml``."""
    cfg_path = Path(path) if path else _active_config_path()
    if not cfg_path.exists():
        return {}
    raw_text = cfg_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(raw_text)
        return loaded if isinstance(loaded, dict) else {}
    except ImportError:
        return _simple_yaml_load(raw_text)
