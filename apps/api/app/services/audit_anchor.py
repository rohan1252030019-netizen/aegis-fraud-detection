"""AEGIS - External checkpoint anchoring adapters (local dev + S3 Object Lock WORM interface)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Protocol

from app.core.config import settings

API_DIR = Path(__file__).resolve().parents[2]


class AuditAnchorBackend(Protocol):
    name: str

    def anchor_checkpoint(self, checkpoint: dict[str, Any]) -> str:
        """Persist checkpoint proof outside the database and return its reference."""

    def verify_anchor(self, checkpoint: dict[str, Any], anchor_reference: str) -> tuple[bool, str]:
        """Verify stored checkpoint matches the external anchor proof."""


class LocalFileAnchorBackend:
    """Local filesystem anchor backend for development and test isolation.

    NOTE ON IMMUTABILITY: This backend writes to the local host filesystem.
    Local filesystems are MUTABLE and do NOT guarantee Write-Once-Read-Many (WORM)
    compliance or hardware write protection. For enterprise regulatory compliance
    (SEC 17a-4, FINRA), configure `ObjectLockAnchorAdapter` with S3 Object Lock
    in COMPLIANCE mode.
    """

    name = "local_file"

    def __init__(self, root_dir: Path | str | None = None):
        raw = str(root_dir or settings.AUDIT_ANCHOR_PATH or "audit_anchors")
        p = Path(raw)
        self.root = p if p.is_absolute() else (API_DIR / p).resolve()

    def _chain_dir(self, chain_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in chain_id)
        return self.root / safe

    def anchor_checkpoint(self, checkpoint: dict[str, Any]) -> str:
        chain_dir = self._chain_dir(str(checkpoint["chain_id"]))
        chain_dir.mkdir(parents=True, exist_ok=True)
        to_seq = int(checkpoint["to_seq"])

        # Rollback detection: reject attempts to anchor lower seq than already anchored
        existing_checkpoints = list(chain_dir.glob("checkpoint_*.json"))
        if existing_checkpoints:
            highest_seq = -1
            for cp_path in existing_checkpoints:
                stem = cp_path.stem
                if stem.startswith("checkpoint_"):
                    try:
                        seq_val = int(stem.split("_")[1])
                        highest_seq = max(highest_seq, seq_val)
                    except ValueError:
                        pass
            if to_seq < highest_seq:
                raise ValueError(
                    f"Rollback detected for chain {checkpoint['chain_id']}: "
                    f"attempted to anchor sequence {to_seq} but highest anchored sequence is {highest_seq}."
                )

        proof_path = chain_dir / f"checkpoint_{to_seq:08d}.json"
        canonical = json.dumps(checkpoint, sort_keys=True, separators=(",", ":"), default=str)
        proof_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        envelope = {
            "checkpoint": checkpoint,
            "proof_sha256": proof_sha256,
        }
        if proof_path.exists():
            existing = json.loads(proof_path.read_text(encoding="utf-8"))
            if existing.get("proof_sha256") != proof_sha256:
                raise ValueError(
                    f"Existing anchor proof for {checkpoint['chain_id']} seq {to_seq} differs; refusing overwrite."
                )
            return str(proof_path)

        proof_path.write_text(json.dumps(envelope, indent=2, sort_keys=True), encoding="utf-8")
        with (chain_dir / "anchors.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(envelope, sort_keys=True) + "\n")
        return str(proof_path)

    def verify_anchor(self, checkpoint: dict[str, Any], anchor_reference: str) -> tuple[bool, str]:
        p = Path(anchor_reference)
        if not p.exists():
            return False, f"External anchor proof missing: {anchor_reference}"
        try:
            stored = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return False, f"Corrupted anchor proof file: {exc}"
        anchored = stored.get("checkpoint") or {}
        if (
            anchored.get("chain_id") != checkpoint.get("chain_id")
            or int(anchored.get("to_seq", -1)) != int(checkpoint.get("to_seq", -2))
            or anchored.get("head_hash") != checkpoint.get("head_hash")
            or anchored.get("checkpoint_hash") != checkpoint.get("checkpoint_hash")
        ):
            return False, (
                f"Anchor mismatch for {checkpoint.get('chain_id')} seq {checkpoint.get('to_seq')}: "
                "database checkpoint diverges from external anchor."
            )
        return True, "ANCHOR_VERIFIED"

    def list_anchors(self, chain_id: str) -> list[dict[str, Any]]:
        """List all externally anchored checkpoints for a chain to detect DB truncation."""
        chain_dir = self._chain_dir(chain_id)
        if not chain_dir.exists():
            return []
        by_seq: dict[int, dict[str, Any]] = {}
        for proof_file in sorted(chain_dir.glob("checkpoint_*.json")):
            try:
                stored = json.loads(proof_file.read_text(encoding="utf-8"))
                cp = stored.get("checkpoint") or {}
                if cp.get("chain_id") == chain_id and "to_seq" in cp:
                    by_seq[int(cp["to_seq"])] = cp
            except Exception:  # noqa: BLE001
                continue
        ledger = chain_dir / "anchors.jsonl"
        if ledger.exists():
            for line in ledger.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    stored = json.loads(line)
                    cp = stored.get("checkpoint") or {}
                    if cp.get("chain_id") == chain_id and "to_seq" in cp:
                        seq_val = int(cp["to_seq"])
                        if seq_val not in by_seq:
                            by_seq[seq_val] = cp
                except Exception:  # noqa: BLE001
                    continue
        return [by_seq[k] for k in sorted(by_seq)]


class ObjectLockAnchorAdapter:
    """Production S3 Object Lock (WORM) adapter interface.

    Refuses to silently succeed when boto3 or an explicit Object Lock bucket is
    not provisioned.
    """

    name = "object_lock_s3"

    def __init__(self, bucket: str | None = None):
        self.bucket = (bucket or settings.AUDIT_ANCHOR_S3_BUCKET or "").strip()

    def anchor_checkpoint(self, checkpoint: dict[str, Any]) -> str:
        if not self.bucket:
            raise RuntimeError(
                "AUDIT_ANCHOR_S3_BUCKET must be configured for S3 Object Lock anchoring."
            )
        try:
            import boto3  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "boto3 is not installed; S3 Object Lock anchoring is unavailable."
            ) from exc

        key = f"aegis-audit-anchors/{checkpoint['chain_id']}/checkpoint_{int(checkpoint['to_seq']):08d}.json"
        body = json.dumps(checkpoint, sort_keys=True, separators=(",", ":")).encode("utf-8")
        client = boto3.client("s3")
        client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            ObjectLockMode="COMPLIANCE",
        )
        return f"s3://{self.bucket}/{key}"

    def verify_anchor(self, checkpoint: dict[str, Any], anchor_reference: str) -> tuple[bool, str]:
        if not anchor_reference.startswith("s3://"):
            return False, "Invalid S3 anchor reference."
        try:
            import boto3  # type: ignore
        except ImportError:
            return False, "boto3 unavailable to verify S3 Object Lock anchor."
        _, rest = anchor_reference.split("s3://", 1)
        bucket, key = rest.split("/", 1)
        client = boto3.client("s3")
        obj = client.get_object(Bucket=bucket, Key=key)
        anchored = json.loads(obj["Body"].read().decode("utf-8"))
        if anchored.get("checkpoint_hash") != checkpoint.get("checkpoint_hash"):
            return False, "S3 Object Lock checkpoint hash mismatch."
        return True, "ANCHOR_VERIFIED"

    def list_anchors(self, chain_id: str) -> list[dict[str, Any]]:
        if not self.bucket:
            return []
        try:
            import boto3  # type: ignore
        except ImportError:
            return []
        prefix = f"aegis-audit-anchors/{chain_id}/"
        client = boto3.client("s3")
        resp = client.list_objects_v2(Bucket=self.bucket, Prefix=prefix)
        anchors: list[dict[str, Any]] = []
        for item in resp.get("Contents", []):
            obj = client.get_object(Bucket=self.bucket, Key=item["Key"])
            anchors.append(json.loads(obj["Body"].read().decode("utf-8")))
        return sorted(anchors, key=lambda c: int(c.get("to_seq", 0)))


def get_anchor_backend(mode: str | None = None) -> AuditAnchorBackend | None:
    chosen = (mode or settings.AUDIT_ANCHOR_BACKEND or "local_file").strip().lower()
    if chosen == "none":
        return None
    if chosen == "object_lock_s3":
        return ObjectLockAnchorAdapter()
    return LocalFileAnchorBackend()
