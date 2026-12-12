# AEGIS Windows Launch Script
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "  Starting AEGIS Fraud Detection Suite    " -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

$Root = Split-Path -Parent $PSScriptRoot
$ApiDir = Join-Path $Root "apps\api"
$WebDir = Join-Path $Root "apps\web"
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Warning "ML venv not found at $VenvPython; falling back to 'python'. Start scripts/dev.ps1 after creating the venv."
    $VenvPython = "python"
}

# 1. Start the ML inference service (src/api) in a new window.
Write-Host "[1/3] Starting ML inference service on http://127.0.0.1:8080 ..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$Root'; & '$VenvPython' -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080"

# 2. Start FastAPI Backend in new window
Write-Host "[2/3] Starting FastAPI Backend on http://localhost:8000 ..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$ApiDir'; python -m uvicorn app.main:app --reload --port 8000"

# 3. Start Next.js Frontend in new window
Write-Host "[3/3] Starting Next.js Web on http://localhost:3000 ..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$WebDir'; npm run dev"

Write-Host ""
Write-Host "✅ All three services are launching in dedicated windows!" -ForegroundColor Green
Write-Host "Web Interface: http://localhost:3000" -ForegroundColor White
Write-Host "API Swagger:   http://localhost:8000/docs" -ForegroundColor White
Write-Host "ML Health:     http://127.0.0.1:8080/health" -ForegroundColor White
Write-Host "==========================================" -ForegroundColor Cyan
