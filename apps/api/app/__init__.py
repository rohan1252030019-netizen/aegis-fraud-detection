"""AEGIS API Package Init."""
from __future__ import annotations

import os
import sys

# Ensure repository root (containing ml/ and config/) is importable even when
# uvicorn or celery is invoked from apps/api directly.
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

