$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "Analytix Phase 9E - Security Regression Tests"
Write-Host "============================================="
Write-Host ""

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "ERROR: Run this command from the backend folder after creating .venv."
    exit 1
}

& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& .\.venv\Scripts\python.exe -m pytest tests\security -q
exit $LASTEXITCODE
