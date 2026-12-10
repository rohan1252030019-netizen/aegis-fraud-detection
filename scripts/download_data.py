"""Download raw Kaggle datasets for AEGIS into data/raw/<dataset_name>/.

Features:
- Config-driven slugs and file policies via configs/datasets.yaml
- Disk space pre-flight guard (aborts if < 15 GB free)
- WSL2 /mnt/<drive>/ performance warning
- Credential presence check without printing or logging secret values
- Optional slug verification via Kaggle CLI search before downloading
- Idempotent skipping (override with --force) and --dataset filtering
- Retry with exponential backoff, ZipSlip-safe unzip, and automatic .zip deletion
- Graceful HTTP 403 guidance for Kaggle competition rules acceptance
- IBM AML Small-only enforcement (deletes any Medium/Large files right after extraction)
"""
from __future__ import annotations

import argparse
from fnmatch import fnmatch
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import threading
import time
from typing import Any
import zipfile

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from verify_data import (  # noqa: E402
    DEFAULT_CONFIG,
    ROOT,
    _human_size,
    load_datasets_config,
    print_summary_table,
    verify_datasets,
    verify_single_dataset,
)

DEFAULT_RAW_DIR = ROOT / "data" / "raw"
ANSI_AUTH_HINT = (
    "\nKaggle credentials were NOT found.\n"
    "To configure Kaggle API access (never paste or commit your key):\n"
    "  1. Open https://www.kaggle.com -> Settings -> API -> Create New Token\n"
    "  2. Save kaggle.json at:\n"
    "       Linux / WSL: ~/.kaggle/kaggle.json  (then run: chmod 600 ~/.kaggle/kaggle.json)\n"
    "       Windows:     %USERPROFILE%\\.kaggle\\kaggle.json\n"
    "     OR set environment variables KAGGLE_USERNAME & KAGGLE_KEY (or KAGGLE_API_TOKEN).\n"
)


def is_wsl_environment() -> bool:
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    proc_version = Path("/proc/version")
    if proc_version.is_file():
        text = proc_version.read_text(encoding="utf-8", errors="ignore").lower()
        return "microsoft" in text or "wsl" in text
    return False


def check_environment(
    raw_dir: Path,
    min_free_disk_gb: float = 15.0,
) -> tuple[bool, float]:
    """Check Python version, WSL mount path, and free disk space."""
    resolved_root = ROOT.resolve()
    print(f"[ENV] Python {sys.version.split()[0]} on {platform.platform()}")
    print(f"[ENV] Repository path: {resolved_root}")

    if is_wsl_environment():
        posix_path = resolved_root.as_posix()
        if posix_path.startswith("/mnt/") and len(posix_path) > 6:
            print(
                f"[WARN] Running under WSL2 on Windows mount ({posix_path}). "
                "Disk I/O across /mnt/c/... is slow; move the repository to your Linux "
                "filesystem (for example ~/aegis-fraud-detection) for faster extraction and training."
            )

    probe_path = raw_dir if raw_dir.exists() else raw_dir.parent
    while not probe_path.exists() and probe_path != probe_path.parent:
        probe_path = probe_path.parent

    usage = shutil.disk_usage(probe_path)
    free_gb = usage.free / (1024**3)
    print(f"[DISK] Free space at {probe_path}: {free_gb:.2f} GB (minimum required: {min_free_disk_gb:.2f} GB)")
    if free_gb < min_free_disk_gb:
        print(
            f"[ABORT] Only {free_gb:.2f} GB free, which is below the {min_free_disk_gb:.2f} GB safety threshold. "
            "Free up disk space and re-run.",
            file=sys.stderr,
        )
        return False, free_gb
    return True, free_gb


def has_kaggle_credentials() -> tuple[bool, str]:
    """Check whether Kaggle credentials exist without reading secret values."""
    if os.environ.get("KAGGLE_API_TOKEN", "").strip():
        return True, "KAGGLE_API_TOKEN environment variable"
    if os.environ.get("KAGGLE_USERNAME", "").strip() and os.environ.get("KAGGLE_KEY", "").strip():
        return True, "KAGGLE_USERNAME / KAGGLE_KEY environment variables"

    kaggle_dir = Path.home() / ".kaggle"
    kaggle_json = kaggle_dir / "kaggle.json"
    access_token = kaggle_dir / "access_token"
    if kaggle_json.is_file() and kaggle_json.stat().st_size > 0:
        if os.name == "posix":
            mode = stat.S_IMODE(kaggle_json.stat().st_mode)
            if mode & 0o077:
                print(
                    f"[WARN] {kaggle_json} permissions are {oct(mode)}; "
                    f"recommended: chmod 600 {kaggle_json}"
                )
        return True, str(kaggle_json)
    if access_token.is_file() and access_token.stat().st_size > 0:
        return True, str(access_token)
    return False, ""


def resolve_kaggle_exe() -> str | None:
    found = shutil.which("kaggle")
    if found:
        return found
    candidate_dir = Path(sys.executable).resolve().parent
    for exe_name in ("kaggle.exe", "kaggle"):
        cand = candidate_dir / exe_name
        if cand.is_file():
            return str(cand)
    return None


def _run_kaggle_with_retries(
    cmd: list[str],
    max_retries: int = 3,
    backoff_seconds: float = 2.0,
    timeout_seconds: float = 900.0,
) -> tuple[int, str]:
    """Execute a Kaggle CLI command with live unbuffered output and retries."""
    last_output = ""
    for attempt in range(1, max_retries + 1):
        print(f"[CMD] ({attempt}/{max_retries}) {' '.join(cmd)}", flush=True)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        captured_chunks: list[bytes] = []

        def _drain() -> None:
            assert proc.stdout is not None
            fd = proc.stdout.fileno()
            buf = getattr(sys.stdout, "buffer", None)
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                captured_chunks.append(chunk)
                if buf is not None:
                    buf.write(chunk)
                    buf.flush()
                else:
                    sys.stdout.write(chunk.decode("utf-8", errors="replace"))
                    sys.stdout.flush()

        reader = threading.Thread(target=_drain, daemon=True)
        reader.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
        reader.join(timeout=5.0)

        combined = b"".join(captured_chunks).decode("utf-8", errors="replace").strip()
        if timed_out:
            combined = f"{combined}\n[TIMEOUT] Kaggle command exceeded {timeout_seconds:.0f}s".strip()
            print(f"[TIMEOUT] Kaggle command exceeded {timeout_seconds:.0f}s", file=sys.stderr, flush=True)
        last_output = combined
        if proc.returncode == 0 and not timed_out:
            return 0, combined

        lowered = combined.lower()
        # Non-retryable client auth / competition rules / bad slug errors.
        if any(
            marker in lowered
            for marker in ("403", "forbidden", "401", "unauthorized", "404", "not found", "authentication required")
        ):
            return proc.returncode or 1, combined

        if attempt < max_retries:
            delay = backoff_seconds * (2 ** (attempt - 1))
            print(f"[RETRY] Command failed (exit {proc.returncode}); retrying in {delay:.1f}s...", flush=True)
            time.sleep(delay)

    return 1, last_output


def verify_slugs_with_kaggle(
    kaggle_exe: str,
    datasets_cfg: dict[str, Any],
    selected: list[str],
) -> None:
    print("\n=== Verifying Kaggle Slugs ===")
    for name in selected:
        spec = datasets_cfg.get(name)
        if not spec:
            continue
        query = str(spec.get("search_query", spec["slug"]))
        kind = str(spec.get("kind", "dataset"))
        if kind == "competition":
            cmd = [kaggle_exe, "competitions", "list", "-s", query]
        else:
            cmd = [kaggle_exe, "datasets", "list", "-s", query]
        print(f"\n[SLUG CHECK] {name} (configured: {spec['slug']})")
        _run_kaggle_with_retries(cmd, max_retries=1)


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> list[Path]:
    extracted: list[Path] = []
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (dest_root / member.filename).resolve()
            if member_path != dest_root and dest_root not in member_path.parents:
                raise ValueError(f"Unsafe zip entry path refused: {member.filename}")
        zf.extractall(dest_root)
        for member in zf.infolist():
            if not member.is_dir():
                extracted.append(dest_root / member.filename)
    return extracted


def extract_and_cleanup_zips(target_dir: Path) -> int:
    """Unzip all archives inside target_dir cleanly, then remove the .zip files."""
    removed = 0
    for zip_path in sorted(target_dir.rglob("*.zip")):
        print(f"[UNZIP] Extracting {zip_path.name} -> {target_dir}")
        _safe_extract_zip(zip_path, zip_path.parent)
        zip_path.unlink()
        removed += 1
        print(f"[CLEAN] Deleted archive {zip_path.name}")
    return removed


def cleanup_disallowed_files(target_dir: Path, patterns: list[str]) -> list[str]:
    """Delete disallowed Medium/Large files right after extraction."""
    if not patterns or not target_dir.is_dir():
        return []
    deleted: list[str] = []
    for path in sorted(target_dir.rglob("*")):
        if path.is_file() and any(fnmatch(path.name, pat) for pat in patterns):
            size_label = _human_size(path.stat().st_size)
            rel = path.relative_to(target_dir).as_posix()
            path.unlink()
            deleted.append(f"{rel} ({size_label})")
            print(f"[PRUNE] Removed oversized/excluded file: {rel} ({size_label})")
    return deleted


def _clean_directory_contents(target_dir: Path) -> None:
    if not target_dir.exists():
        return
    for item in target_dir.iterdir():
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()


def _dir_size_bytes(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    return sum(p.stat().st_size for p in directory.rglob("*") if p.is_file())


def download_single_dataset(
    name: str,
    spec: dict[str, Any],
    kaggle_exe: str,
    repo_root: Path = ROOT,
    force: bool = False,
    max_retries: int = 3,
    backoff_seconds: float = 2.0,
) -> tuple[str, str]:
    target_dir = Path(spec.get("target_dir", f"data/raw/{name}"))
    if not target_dir.is_absolute():
        target_dir = repo_root / target_dir

    # Idempotency check unless --force.
    if not force:
        existing = verify_single_dataset(name=name, spec=spec, repo_root=repo_root)
        if existing.status == "PASS":
            msg = f"Already present and valid ({existing.files_found} file(s), {_human_size(existing.total_bytes)})"
            print(f"[SKIP] {name}: {msg}")
            return "SKIPPED", msg

    if force and target_dir.exists():
        print(f"[FORCE] Clearing existing files in {target_dir}")
        _clean_directory_contents(target_dir)

    target_dir.mkdir(parents=True, exist_ok=True)
    kind = str(spec.get("kind", "dataset"))
    slug = str(spec["slug"])
    mode = str(spec.get("download_mode", "full"))
    requested_files = list(spec.get("requested_files") or [])
    disallowed = list(spec.get("disallowed_globs") or [])

    if spec.get("requires_rules_acceptance"):
        rules_url = spec.get("rules_url", f"https://www.kaggle.com/competitions/{slug}/rules")
        print(
            f"[NOTICE] '{name}' is a Kaggle competition. You must accept its rules at "
            f"{rules_url} with your account before downloading (otherwise Kaggle returns 403)."
        )

    if kind == "competition":
        for fname in requested_files:
            cmd = [
                kaggle_exe,
                "competitions",
                "download",
                "-c",
                slug,
                "-f",
                fname,
                "-p",
                str(target_dir),
            ]
            if force:
                cmd.append("--force")
            rc, out = _run_kaggle_with_retries(cmd, max_retries=max_retries, backoff_seconds=backoff_seconds)
            if rc != 0:
                if "403" in out or "forbidden" in out.lower() or "rules" in out.lower():
                    rules_url = spec.get("rules_url", f"https://www.kaggle.com/competitions/{slug}/rules")
                    explanation = (
                        f"403 Forbidden from Kaggle for '{slug}'. Accept the competition rules at "
                        f"{rules_url} using the same Kaggle account as your API token, then re-run."
                    )
                    print(f"[403 BLOCKED] {explanation}", file=sys.stderr)
                    return "BLOCKED_403", explanation
                return "FAILED", f"Failed fetching {fname} (exit {rc})"
    elif mode == "small_only" and requested_files:
        small_all_ok = True
        for fname in requested_files:
            cmd = [
                kaggle_exe,
                "datasets",
                "download",
                "-d",
                slug,
                "-f",
                fname,
                "-p",
                str(target_dir),
            ]
            if force:
                cmd.append("--force")
            rc, out = _run_kaggle_with_retries(cmd, max_retries=max_retries, backoff_seconds=backoff_seconds)
            if rc != 0:
                if "401" in out or "403" in out or "authentication" in out.lower():
                    return "FAILED", "Kaggle authentication failed"
                small_all_ok = False
                break
        if not small_all_ok:
            print(f"[FALLBACK] Single-file download unavailable for {slug}; downloading full archive and pruning Medium/Large...")
            cmd = [kaggle_exe, "datasets", "download", "-d", slug, "-p", str(target_dir)]
            if force:
                cmd.append("--force")
            rc, _ = _run_kaggle_with_retries(cmd, max_retries=max_retries, backoff_seconds=backoff_seconds)
            if rc != 0:
                return "FAILED", f"Failed downloading dataset {slug}"
    else:
        cmd = [kaggle_exe, "datasets", "download", "-d", slug, "-p", str(target_dir)]
        if force:
            cmd.append("--force")
        rc, _ = _run_kaggle_with_retries(cmd, max_retries=max_retries, backoff_seconds=backoff_seconds)
        if rc != 0:
            return "FAILED", f"Failed downloading dataset {slug}"

    extract_and_cleanup_zips(target_dir)
    pruned = cleanup_disallowed_files(target_dir, disallowed)

    size_str = _human_size(_dir_size_bytes(target_dir))
    note = f"Downloaded to {target_dir} ({size_str})"
    if pruned:
        note += f"; pruned Medium/Large: {', '.join(pruned)}"
    print(f"[DONE] {name}: {note}")
    return "DOWNLOADED", note


def print_raw_tree(raw_dir: Path) -> None:
    print(f"\n=== Folder Tree: {raw_dir} ===")
    if not raw_dir.exists():
        print("(not created yet)")
        return
    total_bytes = 0
    for root_str, dirs, files in os.walk(raw_dir):
        dirs.sort()
        files.sort()
        rel = Path(root_str).relative_to(raw_dir)
        indent = "  " * len(rel.parts)
        if rel.parts:
            print(f"{indent}{rel.name}/")
        for fname in files:
            fpath = Path(root_str) / fname
            sz = fpath.stat().st_size
            total_bytes += sz
            print(f"{indent}  {fname} ({_human_size(sz)})")
    print(f"Total disk used under {raw_dir}: {_human_size(total_bytes)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download AEGIS raw Kaggle datasets.")
    parser.add_argument(
        "--dataset",
        nargs="+",
        default=["all"],
        help="Dataset key(s) from configs/datasets.yaml (baf, ieee_cis, ibm_aml, paysim, or all).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download even if the dataset already exists and passes verification.",
    )
    parser.add_argument(
        "--verify-slugs",
        action="store_true",
        help="Query Kaggle CLI search to verify dataset/competition slugs before downloading.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to datasets.yaml manifest.",
    )
    args = parser.parse_args(argv)

    cfg = load_datasets_config(args.config)
    settings = cfg.get("settings", {})
    datasets_cfg = cfg.get("datasets", {})
    raw_dir = Path(settings.get("raw_dir", "data/raw"))
    if not raw_dir.is_absolute():
        raw_dir = ROOT / raw_dir

    selected = list(datasets_cfg.keys()) if "all" in args.dataset else args.dataset
    unknown = [d for d in selected if d not in datasets_cfg]
    if unknown:
        print(f"[ERROR] Unknown dataset(s): {', '.join(unknown)}. Valid: {', '.join(datasets_cfg)}", file=sys.stderr)
        return 1

    disk_ok, _ = check_environment(
        raw_dir=raw_dir,
        min_free_disk_gb=float(settings.get("min_free_disk_gb", 15.0)),
    )
    if not disk_ok:
        return 1

    creds_ok, cred_source = has_kaggle_credentials()
    if not creds_ok:
        print(ANSI_AUTH_HINT, file=sys.stderr)
        return 1
    print(f"[AUTH] Kaggle credentials detected ({cred_source})")

    kaggle_exe = resolve_kaggle_exe()
    if not kaggle_exe:
        print("[ERROR] 'kaggle' CLI executable not found. Install it with: pip install kaggle", file=sys.stderr)
        return 1

    if args.verify_slugs:
        verify_slugs_with_kaggle(kaggle_exe, datasets_cfg, selected)

    max_retries = int(settings.get("max_retries", 3))
    backoff_seconds = float(settings.get("retry_backoff_seconds", 2.0))
    outcomes: dict[str, tuple[str, str]] = {}

    for name in selected:
        print(f"\n--- Processing dataset: {name} ---")
        status, note = download_single_dataset(
            name=name,
            spec=datasets_cfg[name],
            kaggle_exe=kaggle_exe,
            repo_root=ROOT,
            force=args.force,
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
        )
        outcomes[name] = (status, note)

    print_raw_tree(raw_dir)
    results, total_gb = verify_datasets(dataset_names=selected, config_path=args.config, repo_root=ROOT)
    print_summary_table(results, total_gb)

    any_problem = any(st not in {"DOWNLOADED", "SKIPPED"} for st, _ in outcomes.values())
    all_verified = all(r.status == "PASS" for r in results)
    return 0 if (not any_problem and all_verified) else 1


if __name__ == "__main__":
    raise SystemExit(main())
