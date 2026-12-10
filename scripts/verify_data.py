"""Verify downloaded Kaggle datasets under data/raw/ in streaming constant memory.

Reads dataset specifications from configs/datasets.yaml so expected files,
row-count ranges, file-size bounds, and label columns stay configuration-driven.
Large files are counted in binary chunks rather than loaded into memory.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
import sys
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs" / "datasets.yaml"
DEFAULT_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MiB


@dataclass
class DatasetVerificationResult:
    name: str
    display_name: str
    status: str  # PASS | FAIL | MISSING
    files_found: int = 0
    total_rows: int = 0
    total_bytes: int = 0
    labels_ok: bool = True
    details: list[str] = field(default_factory=list)

    @property
    def size_mb(self) -> float:
        return self.total_bytes / (1024 * 1024)


def load_datasets_config(config_path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    if not config_path.is_file():
        raise FileNotFoundError(f"Dataset config not found: {config_path}")
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "datasets" not in data:
        raise ValueError(f"Invalid dataset config format in {config_path}")
    return data


def count_lines_chunked(file_path: Path, chunk_bytes: int = DEFAULT_CHUNK_BYTES) -> int:
    """Count newline-delimited lines using fixed-size binary reads."""
    total_bytes = file_path.stat().st_size
    if total_bytes == 0:
        return 0
    lines = 0
    last_byte = b""
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_bytes)
            if not chunk:
                break
            lines += chunk.count(b"\n")
            last_byte = chunk[-1:]
    if last_byte and last_byte != b"\n":
        lines += 1
    return lines


def read_csv_header(file_path: Path) -> list[str]:
    """Read only the first CSV header row without scanning the rest of the file."""
    with file_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.reader(fh)
        row = next(reader, [])
    return [col.strip() for col in row]


def _human_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.2f} MB"


def verify_single_dataset(
    name: str,
    spec: dict[str, Any],
    repo_root: Path = ROOT,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
) -> DatasetVerificationResult:
    display_name = str(spec.get("display_name", name))
    target_dir = Path(spec.get("target_dir", f"data/raw/{name}"))
    if not target_dir.is_absolute():
        target_dir = repo_root / target_dir

    if not target_dir.is_dir():
        return DatasetVerificationResult(
            name=name,
            display_name=display_name,
            status="MISSING",
            labels_ok=False,
            details=[f"Directory missing: {target_dir}"],
        )

    all_files = sorted(p for p in target_dir.rglob("*") if p.is_file())
    if not all_files:
        return DatasetVerificationResult(
            name=name,
            display_name=display_name,
            status="MISSING",
            labels_ok=False,
            details=[f"Directory is empty: {target_dir}"],
        )

    result = DatasetVerificationResult(
        name=name,
        display_name=display_name,
        status="PASS",
        files_found=len(all_files),
        total_bytes=sum(p.stat().st_size for p in all_files),
    )

    issues: list[str] = []
    zip_files = [p.name for p in all_files if p.suffix.lower() == ".zip"]
    if zip_files:
        issues.append(f"Leftover zip archive(s): {', '.join(zip_files)}")

    disallowed_globs = list(spec.get("disallowed_globs") or [])
    disallowed_hits = [
        p.name
        for p in all_files
        if any(fnmatch(p.name, pat) for pat in disallowed_globs)
    ]
    if disallowed_hits:
        issues.append(f"Disallowed file(s) present: {', '.join(disallowed_hits)}")

    checked_paths: set[Path] = set()
    for rule in spec.get("expected_files", []):
        pattern = str(rule["pattern"])
        matches = sorted(
            p for p in all_files if fnmatch(p.name, pattern)
        )
        min_files = int(rule.get("min_files", 1))
        if len(matches) < min_files:
            issues.append(
                f"Expected >= {min_files} file(s) matching '{pattern}', found {len(matches)}"
            )
            continue

        min_size_mb = float(rule.get("min_file_size_mb", 0.0))
        min_rows = rule.get("min_rows")
        max_rows = rule.get("max_rows")
        label_col = rule.get("label_column")

        for fp in matches:
            size_mb = fp.stat().st_size / (1024 * 1024)
            if size_mb < min_size_mb:
                issues.append(
                    f"{fp.name}: size {size_mb:.2f} MB < min {min_size_mb:.2f} MB"
                )

            line_count = count_lines_chunked(fp, chunk_bytes=chunk_bytes)
            is_csv = fp.suffix.lower() == ".csv"
            row_count = max(0, line_count - 1) if is_csv and line_count > 0 else line_count
            if fp not in checked_paths:
                result.total_rows += row_count
                checked_paths.add(fp)

            if min_rows is not None and row_count < int(min_rows):
                issues.append(
                    f"{fp.name}: {row_count:,} rows < min {int(min_rows):,}"
                )
            if max_rows is not None and row_count > int(max_rows):
                issues.append(
                    f"{fp.name}: {row_count:,} rows > max {int(max_rows):,}"
                )

            if label_col:
                header = read_csv_header(fp)
                if label_col not in header:
                    result.labels_ok = False
                    issues.append(
                        f"{fp.name}: missing label column '{label_col}'"
                    )

    if issues:
        result.status = "FAIL"
        result.details = issues
    else:
        result.details = [f"Verified {len(checked_paths)} file(s), {_human_size(result.total_bytes)}"]

    return result


def verify_datasets(
    dataset_names: list[str] | None = None,
    config_path: Path = DEFAULT_CONFIG,
    repo_root: Path = ROOT,
) -> tuple[list[DatasetVerificationResult], float]:
    cfg = load_datasets_config(config_path)
    settings = cfg.get("settings", {})
    chunk_bytes = int(settings.get("chunk_bytes", DEFAULT_CHUNK_BYTES))
    max_budget_gb = float(settings.get("max_raw_budget_gb", 6.0))
    datasets_cfg = cfg.get("datasets", {})

    selected = list(datasets_cfg.keys()) if not dataset_names or "all" in dataset_names else dataset_names
    results: list[DatasetVerificationResult] = []
    for name in selected:
        if name not in datasets_cfg:
            results.append(
                DatasetVerificationResult(
                    name=name,
                    display_name=name,
                    status="FAIL",
                    labels_ok=False,
                    details=[f"Unknown dataset '{name}' (not in {config_path})"],
                )
            )
            continue
        results.append(
            verify_single_dataset(
                name=name,
                spec=datasets_cfg[name],
                repo_root=repo_root,
                chunk_bytes=chunk_bytes,
            )
        )

    total_gb = sum(r.total_bytes for r in results) / (1024**3)
    if total_gb > max_budget_gb:
        print(
            f"[WARN] Total raw dataset size ({total_gb:.2f} GB) exceeds configured budget ({max_budget_gb:.2f} GB).",
            file=sys.stderr,
        )
    return results, total_gb


def print_summary_table(results: list[DatasetVerificationResult], total_gb: float) -> None:
    headers = ("Dataset", "Status", "Files", "Rows", "Size", "Label", "Notes")
    rows: list[tuple[str, str, str, str, str, str, str]] = []
    for r in results:
        rows.append(
            (
                r.name,
                r.status,
                str(r.files_found),
                f"{r.total_rows:,}" if r.total_rows else "-",
                _human_size(r.total_bytes) if r.total_bytes else "-",
                "OK" if (r.status == "PASS" and r.labels_ok) else ("-" if r.status == "MISSING" else "ERR"),
                "; ".join(r.details),
            )
        )

    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], min(len(cell), 72))

    def fmt(vals: tuple[str, ...]) -> str:
        return " | ".join(
            (v[:69] + "..." if len(v) > 72 else v).ljust(widths[i])
            for i, v in enumerate(vals)
        )

    print("\n" + fmt(headers))
    print("-+-".join("-" * w for w in widths))
    for row in rows:
        print(fmt(row))
    print(f"\nTotal verified raw size: {total_gb:.3f} GB")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify AEGIS Kaggle datasets in data/raw/.")
    parser.add_argument(
        "--dataset",
        nargs="+",
        default=["all"],
        help="Dataset key(s) from configs/datasets.yaml (default: all).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to datasets.yaml manifest.",
    )
    args = parser.parse_args(argv)

    results, total_gb = verify_datasets(
        dataset_names=args.dataset,
        config_path=args.config,
        repo_root=ROOT,
    )
    print_summary_table(results, total_gb)
    return 0 if results and all(r.status == "PASS" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
