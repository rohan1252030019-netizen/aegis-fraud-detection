# AEGIS Windows desktop launcher
$Root = Split-Path -Parent $PSScriptRoot
$ApiDir = Join-Path $Root "apps\api"
$WebDir = Join-Path $Root "apps\web"

$apiCommand = "`$env:PYTHONPATH='$Root;$ApiDir'; Set-Location '$ApiDir'; python -m uvicorn app.main:app --reload --port 8000"
Start-Process powershell -ArgumentList "-NoExit", "-Command", $apiCommand

Set-Location $WebDir
npm run desktop:dev