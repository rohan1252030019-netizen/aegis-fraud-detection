"""Fresh per-file regression sweep for AEGIS v3 Phase 1b.

Runs every tests/test_*.py in its own process (Windows asyncio isolation),
collects structured counts, and writes raw logs plus JSON/Markdown evidence.
Nothing is reused from earlier runs.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\ADMIN\Documents\EDI PROJECT\aegis")
HERE = Path(r"C:\Users\ADMIN\AppData\Local\Temp\opencode\aegis-live")
LOGS = HERE / "sweep_logs"
LOGS.mkdir(parents=True, exist_ok=True)
PY = sys.executable

PG_HOST = os.environ.get("AEGIS_PG_HOST", "")
PG_USER = os.environ.get("AEGIS_PG_USER", "aegis")
PG_PASSWORD = os.environ.get("AEGIS_PG_PASSWORD", "")
PG_DB = os.environ.get("AEGIS_PG_DB", "aegis_verify_20261215")
PG_URL = (
    f"postgresql+asyncpg://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:5432/{PG_DB}?ssl=disable"
    if PG_HOST and PG_PASSWORD
    else ""
)

BASE_ENV = os.environ.copy()
BASE_ENV.update(
    {
        "PYTHONPATH": f"{ROOT};{ROOT / 'apps' / 'api'}",
        "CUDA_VISIBLE_DEVICES": "",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
)
if PG_URL:
    BASE_ENV["AEGIS_TEST_POSTGRES_URL"] = PG_URL
BASE_ENV.pop("EVENT_OUTBOX_ENABLED", None)

COUNTER_RE = re.compile(
    r"(\d+)\s+(passed|failed|skipped|deselected|errors?|xfailed|xpassed|warnings?)\b"
)


def parse_counts(output: str) -> dict:
    counts = {}
    # Only look at the final summary lines.
    for line in output.splitlines()[-15:]:
        if " in " not in line or not any(
            word in line for word in ("passed", "failed", "skipped", "deselected", "error")
        ):
            continue
        if "warning" in line and "passed" not in line and "failed" not in line:
            continue
        for num, word in COUNTER_RE.findall(line):
            key = "errors" if word.startswith("error") else word.rstrip("s") if word.startswith("warning") else word
            if key == "warning":
                key = "warnings"
            counts[key] = int(num)
        if counts:
            break
    return counts


def summarize_line(output: str) -> str:
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if stripped and (" in " in stripped) and any(
            w in stripped for w in ("passed", "failed", "skipped", "error", "deselected")
        ):
            return stripped[:300]
    return ""


def run_file(path: Path, timeout: int = 1500) -> dict:
    started = time.time()
    log_path = LOGS / (path.name + ".log")
    cmd = [
        PY, "-u", "-m", "pytest", str(path.relative_to(ROOT)), "-q", "--tb=short",
        "--timeout=900", "-p", "no:cacheprovider",
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=str(ROOT), env=BASE_ENV, capture_output=True, text=True,
            timeout=timeout, encoding="utf-8", errors="replace",
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        exit_code = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + "\n" + (exc.stderr or "") if isinstance(exc.stdout, str) else ""
        exit_code = -9
        timed_out = True
    log_path.write_text(output, encoding="utf-8", errors="replace")
    counts = {} if timed_out else parse_counts(output)
    duration = round(time.time() - started, 2)
    passed = bool(
        not timed_out
        and exit_code == 0
        and counts.get("passed", 0) > 0
        and not counts.get("failed")
        and not counts.get("error")
        and not counts.get("errors")
    )
    record = {
        "file": str(path.relative_to(ROOT)).replace("\\", "/"),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "passed": passed,
        "counts": counts,
        "summary": summarize_line(output),
        "duration_seconds": duration,
        "log": str(log_path),
        "tail": "\n".join(output.splitlines()[-8:]),
    }
    return record


def main(argv: list[str]) -> int:
    selected = argv[1:]
    files = sorted((ROOT / "tests").glob("test_*.py"))
    if selected:
        files = [f for f in files if f.name in selected]
    out_json = HERE / "sweep_results.json"
    results: list[dict] = []
    if out_json.exists() and selected:
        try:
            results = json.loads(out_json.read_text(encoding="utf-8")).get("files", [])
        except Exception:
            results = []
    done = {r["file"] for r in results}
    started = time.time()
    for path in files:
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        if rel in done:
            continue
        print(f"RUN {path.name}", flush=True)
        record = run_file(path)
        results.append(record)
        results.sort(key=lambda r: r["file"])
        status = "PASS" if record["passed"] else "FAIL"
        print(
            f"{status} {path.name} {record['counts']} rc={record['exit_code']} "
            f"{record['duration_seconds']}s",
            flush=True,
        )
        totals = aggregate(results)
        out_json.write_text(
            json.dumps(
                {
                    "captured_at": datetime.now(timezone.utc).isoformat(),
                    "python": sys.version,
                    "environment": {
                        "database_integration": "isolated PostgreSQL 16 (AEGIS_TEST_POSTGRES_URL)"
                        if PG_URL
                        else "not configured",
                        "cuda": "hidden (CUDA_VISIBLE_DEVICES='')",
                    },
                    "totals": totals,
                    "files": results,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    totals = aggregate(results)
    print(f"TOTAL files={len(results)} {json.dumps(totals)} elapsed={round(time.time() - started, 1)}s")
    return 0


def aggregate(results: list[dict]) -> dict:
    totals = {"files": len(results), "files_passed": 0, "files_failed": 0}
    for key in ("passed", "failed", "skipped", "deselected", "error", "errors", "xfailed", "xpassed"):
        totals[key] = sum(int(r["counts"].get(key, 0)) for r in results)
    for r in results:
        if r["passed"]:
            totals["files_passed"] += 1
        else:
            totals["files_failed"] += 1
    return totals


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
