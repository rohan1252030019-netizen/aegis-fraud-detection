"""B2 (Option A): Z3 is not part of AEGIS. Keep it that way.

The test fails if:
- a z3 import or z3-solver dependency appears, or
- a positive Z3 / theorem-prover claim appears in code, UI, docs or exports.

Negative statements such as "not a theorem prover" and the withdrawn-claim
entry in docs/CLAIMS_REGISTER.md are allowed.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    ".next",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".cache",
    "tests",
    "cache",
    "data",
    "mlruns",
}
TEXT_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".json", ".toml", ".yml", ".yaml", ".txt"}
SKIP_FILES = {"package-lock.json", "CLAIMS_REGISTER.md"}
# Word boundaries matter: base64 integrity hashes in package-lock.json contain
# "z3" as a substring and are not claims about Z3.
Z3_CLAIM = re.compile(r"\bz3\b|theorem[- ]prov(er|ing)", re.IGNORECASE)
NEGATIVE_CONTEXT = re.compile(r"\b(no|not|without|removed|withdrawn|nowhere|absent)\b", re.IGNORECASE)
FORBIDDEN_IMPORT = re.compile(r"^\s*(import\s+z3\b|from\s+z3(\.|\s+import))", re.MULTILINE)


def public_files():
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES:
            continue
        yield path


def test_no_z3_dependency():
    pyproject = (ROOT / "apps" / "api" / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "z3-solver" not in pyproject
    assert re.search(r"^\s*z3\s*=", pyproject, re.MULTILINE) is None


def test_no_z3_import_or_positive_claim():
    offenders = []
    for path in public_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        if FORBIDDEN_IMPORT.search(text):
            offenders.append(f"{path.relative_to(ROOT)}: z3 import")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if Z3_CLAIM.search(line) and not NEGATIVE_CONTEXT.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{line_no}: {line.strip()}")
    assert not offenders, "Unsupported Z3/theorem-prover claim reappeared:\n" + "\n".join(offenders)
