# AEGIS Full-Stack Local Development Launcher (Windows PowerShell)
# Starts:
#   1. ML Inference Service (src/api)   -> http://127.0.0.1:8080
#   2. Gateway API (apps/api)          -> http://127.0.0.1:8000
#   3. Web Console (apps/web)          -> http://127.0.0.1:3000

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Error "Missing .venv Python at $VenvPython. Create the ML venv first."
}

Write-Host "Running Alembic migrations in apps/api..." -ForegroundColor Cyan
Push-Location (Join-Path $RepoRoot "apps\api")
python -m alembic upgrade head
Pop-Location

$mlProc = Start-Process -FilePath $VenvPython `
    -ArgumentList "-m", "uvicorn", "src.api.app:app", "--host", "127.0.0.1", "--port", "8080" `
    -WorkingDirectory $RepoRoot -PassThru -NoNewWindow

$apiProc = Start-Process -FilePath "python" `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory (Join-Path $RepoRoot "apps\api") -PassThru -NoNewWindow

$webProc = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev", "--", "--port", "3000" `
    -WorkingDirectory (Join-Path $RepoRoot "apps\web") -PassThru -NoNewWindow

Write-Host ""
Write-Host "AEGIS Services Started:" -ForegroundColor Green
Write-Host "  ML Service (src/api):  http://127.0.0.1:8080/health"
Write-Host "  Gateway API (apps/api): http://127.0.0.1:8000/docs"
Write-Host "  Web Console (apps/web): http://127.0.0.1:3000"
Write-Host "Press Ctrl+C to stop all services." -ForegroundColor Yellow

try {
    Wait-Process -Id $mlProc.Id, $apiProc.Id, $webProc.Id
} finally {
    foreach ($p in @($mlProc, $apiProc, $webProc)) {
        if ($p -and -not $p.HasExited) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
