"""AEGIS - Backup, Integrity Manifest, and Restore Utility (Phase 12).

Creates reproducible, SHA-256 verified backup bundles covering:
- SQLite DB (using SQLite online backup API) OR PostgreSQL logical SQL dump (`pg_dump` or WSL/local PG URL),
- Model artifacts + SHA-256 manifests (`ml/models`),
- External audit anchors (`apps/api/audit_anchors` or configured dir),
- Threat memory store (`ml/models/threat_memory`).

And performs non-destructive verified restores into a target path / disposable DB.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup_bundle(
    *,
    output_dir: Path,
    sqlite_db_path: Path | None = None,
    pg_url: str | None = None,
    models_dir: Path | None = None,
    anchors_dir: Path | None = None,
) -> dict:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bundle_dir = Path(output_dir).resolve() / f"aegis_backup_{stamp}"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    manifest_files: dict[str, dict] = {}

    if sqlite_db_path and sqlite_db_path.exists():
        dst_db = bundle_dir / "aegis.db"
        src_conn = sqlite3.connect(str(sqlite_db_path))
        dst_conn = sqlite3.connect(str(dst_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        manifest_files["aegis.db"] = {
            "sha256": _sha256_file(dst_db),
            "bytes": dst_db.stat().st_size,
        }

    if pg_url:
        pg_dump_bin = shutil.which("pg_dump")
        clean_pg = pg_url.replace("postgresql+asyncpg://", "postgresql://")
        dst_sql = bundle_dir / "postgres_dump.sql"
        if pg_dump_bin:
            subprocess.run([pg_dump_bin, clean_pg, "-f", str(dst_sql)], check=True)
        elif shutil.which("wsl"):
            proc = subprocess.run(
                ["wsl", "-d", "Ubuntu-24.04", "-u", "postgres", "pg_dump", clean_pg],
                capture_output=True,
                check=True,
            )
            dst_sql.write_bytes(proc.stdout)
        else:
            raise RuntimeError("Neither pg_dump nor WSL PostgreSQL pg_dump is available for PostgreSQL backup.")
        manifest_files["postgres_dump.sql"] = {
            "sha256": _sha256_file(dst_sql),
            "bytes": dst_sql.stat().st_size,
        }

    for sub_name, src_dir in [
        ("models", models_dir or (ROOT / "ml" / "models")),
        ("audit_anchors", anchors_dir or (ROOT / "apps" / "api" / "audit_anchors")),
    ]:
        if src_dir.exists():
            dst_sub = bundle_dir / sub_name
            shutil.copytree(src_dir, dst_sub, dirs_exist_ok=True)
            for item in sorted(dst_sub.rglob("*")):
                if item.is_file():
                    rel = str(item.relative_to(bundle_dir)).replace("\\", "/")
                    manifest_files[rel] = {
                        "sha256": _sha256_file(item),
                        "bytes": item.stat().st_size,
                    }

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "bundle_dir": str(bundle_dir),
        "file_count": len(manifest_files),
        "files": manifest_files,
    }
    (bundle_dir / "backup_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def verify_and_restore_bundle(
    *,
    bundle_dir: Path,
    restore_sqlite_path: Path | None = None,
    restore_pg_url: str | None = None,
    restore_models_dir: Path | None = None,
    restore_anchors_dir: Path | None = None,
) -> dict:
    bundle = Path(bundle_dir).resolve()
    manifest_path = bundle / "backup_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # Verify every checksum BEFORE writing any destination paths (fail closed).
    for rel, meta in manifest["files"].items():
        fp = bundle / rel
        if not fp.exists():
            raise FileNotFoundError(f"Backup file missing: {rel}")
        actual = _sha256_file(fp)
        if actual != meta["sha256"]:
            raise ValueError(f"Backup checksum mismatch on {rel}")

    if restore_sqlite_path and (bundle / "aegis.db").exists():
        restore_sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        src_conn = sqlite3.connect(str(bundle / "aegis.db"))
        dst_conn = sqlite3.connect(str(restore_sqlite_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

    if restore_pg_url and (bundle / "postgres_dump.sql").exists():
        clean_pg = restore_pg_url.replace("postgresql+asyncpg://", "postgresql://")
        sql_bytes = (bundle / "postgres_dump.sql").read_bytes()
        psql_bin = shutil.which("psql")
        if psql_bin:
            subprocess.run([psql_bin, clean_pg, "-v", "ON_ERROR_STOP=1"], input=sql_bytes, check=True)
        elif shutil.which("wsl"):
            subprocess.run(
                ["wsl", "-d", "Ubuntu-24.04", "-u", "postgres", "psql", clean_pg, "-v", "ON_ERROR_STOP=1"],
                input=sql_bytes,
                check=True,
            )
        else:
            raise RuntimeError("Neither psql nor WSL psql is available for PostgreSQL restore.")

    if restore_models_dir and (bundle / "models").exists():
        shutil.copytree(bundle / "models", restore_models_dir, dirs_exist_ok=True)
    if restore_anchors_dir and (bundle / "audit_anchors").exists():
        shutil.copytree(bundle / "audit_anchors", restore_anchors_dir, dirs_exist_ok=True)

    return {"verified_files": len(manifest["files"]), "restored": True}


def main() -> int:
    parser = argparse.ArgumentParser(description="AEGIS Backup & Restore")
    sub = parser.add_subparsers(dest="cmd", required=True)
    b_p = sub.add_parser("backup")
    b_p.add_argument("--output-dir", default=str(ROOT / "backups"))
    b_p.add_argument("--sqlite-db", default=str(ROOT / "apps" / "api" / "aegis.db"))
    b_p.add_argument("--pg-url", default=None)

    r_p = sub.add_parser("restore")
    r_p.add_argument("--bundle-dir", required=True)
    r_p.add_argument("--sqlite-db", default=None)
    r_p.add_argument("--models-dir", default=None)
    r_p.add_argument("--anchors-dir", default=None)

    args = parser.parse_args()
    if args.cmd == "backup":
        res = create_backup_bundle(
            output_dir=Path(args.output_dir),
            sqlite_db_path=Path(args.sqlite_db) if args.sqlite_db else None,
            pg_url=args.pg_url,
        )
        print(json.dumps(res, indent=2))
    else:
        res = verify_and_restore_bundle(
            bundle_dir=Path(args.bundle_dir),
            restore_sqlite_path=Path(args.sqlite_db) if args.sqlite_db else None,
            restore_models_dir=Path(args.models_dir) if args.models_dir else None,
            restore_anchors_dir=Path(args.anchors_dir) if args.anchors_dir else None,
        )
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
