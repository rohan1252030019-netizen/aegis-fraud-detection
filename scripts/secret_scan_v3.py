"""Read-only repository secret scan for the v3 working tree/release gate.

Scans tracked + untracked text files (excluding local venv/node_modules/build
artifacts/data caches) for high-signal secret patterns. Never prints matched
values; outputs file paths/line numbers and pattern names only. Exit code 0
when no findings, 1 when findings exist.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "private_key_block": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    "aws_access_key_id": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "slack_token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    "service_secret_literal": re.compile(r"aegis_sk_[A-Za-z0-9_-]{30,}"),
    "jwt_literal": re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b"),
    "generic_high_entropy_assignment": re.compile(
        r"(?i)(?:api[_-]?key|secret[_-]?key|password|token)\s*[:=]\s*['\"]([A-Za-z0-9+/=_-]{32,})['\"]"
    ),
}
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    ".next",
    "data",
    "cache",
    "models",
    "audit_anchors",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".db",
    ".sqlite", ".joblib", ".pt", ".pth", ".parquet", ".csv", ".jsonl", ".mp4",
    ".woff", ".woff2", ".ttf", ".eot", ".pyc", ".so", ".dll", ".exe",
}


def _files() -> list[Path]:
    out = subprocess.check_output(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, text=True)
    files: list[Path] = []
    for line in out.splitlines():
        rel = line.strip().strip('"')
        if not rel:
            continue
        path = ROOT / rel
        if any(part in SKIP_DIRS for part in Path(rel).parts):
            continue
        if path.suffix.lower() in SKIP_EXTENSIONS:
            continue
        if path.is_file():
            files.append(path)
    return sorted(set(files))


def main() -> int:
    findings: list[dict[str, object]] = []
    scanned = 0
    for path in _files():
        try:
            if path.stat().st_size > 5_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        for line_no, line in enumerate(text.splitlines(), 1):
            # Skip obvious test fixtures/dummy values that are explicitly fake.
            lowered = line.lower()
            known_placeholder = "aegis_super_secret_jwt_key_development_32chars_min_length_ok" in lowered
            for name, pattern in PATTERNS.items():
                match = pattern.search(line)
                if not match:
                    continue
                value = match.group(0)
                if known_placeholder or any(
                    marker in value.lower()
                    for marker in ("placeholder", "example", "dummy", "not-a-real", "test_secret")
                ):
                    continue
                findings.append(
                    {
                        "file": str(path.relative_to(ROOT)).replace("\\", "/"),
                        "line": line_no,
                        "pattern": name,
                        "match_length": len(value),
                        "redacted": value[:4] + "…" + value[-2:] if len(value) > 8 else "***",
                    }
                )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files_scanned": scanned,
        "findings_count": len(findings),
        "findings": findings,
        "status": "PASS" if not findings else "FINDINGS",
        "notes": (
            "Scans tracked + untracked repository text files excluding local environment/build/data/cache dirs. "
            "Only paths/line numbers/pattern names/redacted prefixes are recorded; never raw values. "
            "The known development-only DEFAULT_SECRET_KEY placeholder is ignored (production validation rejects it; "
            "release requires a unique SECRET_KEY)."
        ),
    }
    out_path = Path(
        sys.argv[1]
        if len(sys.argv) > 1
        else ROOT / "docs" / "v3" / "evidence" / "2026-12-18-secret-scan.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "files_scanned": scanned, "findings": len(findings), "report": str(out_path)}))
    if findings:
        for item in findings[:50]:
            print(f"{item['file']}:{item['line']} {item['pattern']} ({item['redacted']})")
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
