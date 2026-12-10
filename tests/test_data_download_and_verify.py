"""Unit tests for the Kaggle data download and streaming verification layer."""
from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

from scripts import download_data, verify_data


def _write_csv(path: Path, header: list[str], rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(header) + "\n")
        filler = ",".join(["1"] * len(header)) + "\n"
        for _ in range(rows):
            fh.write(filler)


def test_datasets_yaml_schema_and_targets():
    cfg = verify_data.load_datasets_config()
    datasets = cfg["datasets"]
    assert set(datasets.keys()) == {"baf", "ieee_cis", "ibm_aml", "paysim"}
    assert cfg["settings"]["min_free_disk_gb"] == 15.0
    assert cfg["settings"]["max_raw_budget_gb"] == 6.0
    assert datasets["ieee_cis"]["kind"] == "competition"
    assert datasets["ieee_cis"]["requested_files"] == ["train_transaction.csv", "train_identity.csv"]
    assert "Is Laundering" in datasets["ibm_aml"]["expected_files"][0]["label_column"]


def test_disk_space_check_aborts_below_15_gb(monkeypatch, tmp_path):
    low_disk = SimpleNamespace(total=100 * 1024**3, used=90 * 1024**3, free=10 * 1024**3)
    monkeypatch.setattr(download_data.shutil, "disk_usage", lambda _p: low_disk)
    ok, free_gb = download_data.check_environment(tmp_path, min_free_disk_gb=15.0)
    assert ok is False
    assert free_gb < 15.0


def test_missing_credentials_abort_without_traceback(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("KAGGLE_API_TOKEN", raising=False)
    monkeypatch.delenv("KAGGLE_USERNAME", raising=False)
    monkeypatch.delenv("KAGGLE_KEY", raising=False)
    monkeypatch.setattr(download_data.Path, "home", classmethod(lambda cls: tmp_path))

    ok_disk = SimpleNamespace(total=200 * 1024**3, used=50 * 1024**3, free=150 * 1024**3)
    monkeypatch.setattr(download_data.shutil, "disk_usage", lambda _p: ok_disk)

    rc = download_data.main([])
    assert rc == 1
    captured = capsys.readouterr()
    assert "kaggle.json" in captured.err
    assert "chmod 600" in captured.err


def test_ieee_403_handled_gracefully_and_zips_pruned(monkeypatch, tmp_path):
    target_ieee = tmp_path / "data" / "raw" / "ieee_cis"
    ieee_spec = {
        "display_name": "IEEE-CIS",
        "kind": "competition",
        "slug": "ieee-fraud-detection",
        "target_dir": str(target_ieee),
        "requires_rules_acceptance": True,
        "rules_url": "https://www.kaggle.com/competitions/ieee-fraud-detection/rules",
        "requested_files": ["train_transaction.csv", "train_identity.csv"],
        "expected_files": [],
    }

    monkeypatch.setattr(
        download_data,
        "_run_kaggle_with_retries",
        lambda *_a, **_kw: (1, "403 Client Error: Forbidden for url: competitions/download"),
    )
    status, note = download_data.download_single_dataset(
        name="ieee_cis",
        spec=ieee_spec,
        kaggle_exe="kaggle",
        repo_root=tmp_path,
    )
    assert status == "BLOCKED_403"
    assert "Accept the competition rules" in note

    # Also test Zip cleanup + Medium/Large pruning for ibm_aml + idempotency.
    target_aml = tmp_path / "data" / "raw" / "ibm_aml"
    aml_spec = {
        "display_name": "IBM AML",
        "kind": "dataset",
        "slug": "ealtman2019/ibm-transactions-for-anti-money-laundering-aml",
        "target_dir": str(target_aml),
        "download_mode": "small_only",
        "requested_files": ["HI-Small_Trans.csv", "LI-Small_Trans.csv"],
        "disallowed_globs": ["*Medium*", "*Large*"],
        "expected_files": [
            {"pattern": "HI-Small_Trans.csv", "min_files": 1, "min_file_size_mb": 0.0, "min_rows": 2, "max_rows": 100, "label_column": "Is Laundering"},
            {"pattern": "LI-Small_Trans.csv", "min_files": 1, "min_file_size_mb": 0.0, "min_rows": 2, "max_rows": 100, "label_column": "Is Laundering"},
        ],
    }

    def fake_aml_download(cmd, **_kw):
        if "-f" in cmd:
            return 1, "simulated single-file unavailable"
        target_aml.mkdir(parents=True, exist_ok=True)
        zpath = target_aml / "ibm-aml.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("HI-Small_Trans.csv", "Timestamp,Is Laundering\n1,0\n2,1\n")
            zf.writestr("LI-Small_Trans.csv", "Timestamp,Is Laundering\n1,0\n2,0\n")
            zf.writestr("HI-Medium_Trans.csv", "Timestamp,Is Laundering\n1,0\n")
            zf.writestr("LI-Large_Trans.csv", "Timestamp,Is Laundering\n1,0\n")
        return 0, "Downloaded archive"

    monkeypatch.setattr(download_data, "_run_kaggle_with_retries", fake_aml_download)
    status2, note2 = download_data.download_single_dataset(
        name="ibm_aml",
        spec=aml_spec,
        kaggle_exe="kaggle",
        repo_root=tmp_path,
    )
    assert status2 == "DOWNLOADED"
    assert not list(target_aml.glob("*.zip"))
    assert (target_aml / "HI-Small_Trans.csv").is_file()
    assert (target_aml / "LI-Small_Trans.csv").is_file()
    assert not (target_aml / "HI-Medium_Trans.csv").exists()
    assert not (target_aml / "LI-Large_Trans.csv").exists()
    assert "HI-Medium_Trans.csv" in note2

    # Second run without --force skips idempotently.
    status3, _ = download_data.download_single_dataset(
        name="ibm_aml",
        spec=aml_spec,
        kaggle_exe="kaggle",
        repo_root=tmp_path,
        force=False,
    )
    assert status3 == "SKIPPED"


def test_verify_single_dataset_streaming_checks(tmp_path):
    baf_dir = tmp_path / "data" / "raw" / "baf"
    _write_csv(baf_dir / "Base.csv", ["income", "fraud_bool"], rows=5)

    spec = {
        "display_name": "BAF",
        "target_dir": str(baf_dir),
        "expected_files": [
            {
                "pattern": "*.csv",
                "min_files": 1,
                "min_file_size_mb": 0.0,
                "min_rows": 4,
                "max_rows": 10,
                "label_column": "fraud_bool",
            }
        ],
    }
    ok_res = verify_data.verify_single_dataset("baf", spec, repo_root=tmp_path, chunk_bytes=16)
    assert ok_res.status == "PASS"
    assert ok_res.total_rows == 5
    assert ok_res.labels_ok is True

    # Missing label column fails cleanly.
    _write_csv(baf_dir / "Base.csv", ["income", "other_col"], rows=5)
    bad_res = verify_data.verify_single_dataset("baf", spec, repo_root=tmp_path, chunk_bytes=16)
    assert bad_res.status == "FAIL"
    assert bad_res.labels_ok is False
