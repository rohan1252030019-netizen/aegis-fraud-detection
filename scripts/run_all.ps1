<#
.SYNOPSIS
PowerShell runner for AEGIS ML & MLOps pipeline (Windows alternative to Makefile).
.EXAMPLE
.\scripts\run_all.ps1 -Task test
.\scripts\run_all.ps1 -Task train-all
.\scripts\run_all.ps1 -Task serve
#>
param(
    [Parameter(Mandatory = $false)]
    [ValidateSet("setup", "download-data", "verify-data", "train-all", "evaluate", "test", "serve")]
    [string]$Task = "test"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

switch ($Task) {
    "setup" {
        if (-not (Test-Path ".venv")) { uv venv .venv --python 3.12 }
        uv pip install --python .venv\Scripts\python.exe -r requirements.txt
    }
    "download-data" { & $Py scripts\download_data.py }
    "verify-data"   { & $Py scripts\verify_data.py }
    "train-all" {
        & $Py -m src.train --dataset baf --model all --config configs\baf.yaml
        & $Py -m src.train --dataset paysim --model all --config configs\paysim.yaml
        & $Py -m src.train --dataset ieee_cis --model all --config configs\ieee_cis.yaml
        & $Py -m src.train --dataset ibm_aml --model all --config configs\ibm_aml.yaml
    }
    "evaluate" {
        & $Py -c "from pathlib import Path; from src.evaluation.reporting import update_comparison_tables; print(update_comparison_tables(Path('reports')).to_string(index=False))"
    }
    "test" {
        & $Py -m ruff check --ignore S110 src scripts tests\test_stage0_utils.py tests\test_stage1_baf.py tests\test_stage2_paysim.py tests\test_stage3_ieee_cis.py tests\test_stage4_ibm_aml.py tests\test_stage5_api.py tests\test_data_download_and_verify.py
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $Py -m pytest tests\test_stage0_utils.py tests\test_stage1_baf.py tests\test_stage2_paysim.py tests\test_stage3_ieee_cis.py tests\test_stage4_ibm_aml.py tests\test_stage5_api.py tests\test_data_download_and_verify.py -v
    }
    "serve" {
        & $Py -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080
    }
}
