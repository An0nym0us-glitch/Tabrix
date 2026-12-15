# Build TABRIX for Windows (run in PowerShell from the repository root):
#     powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
# Requires Python 3.10+ on PATH. Output: dist\TABRIX\TABRIX.exe
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (-not (Test-Path ".venv")) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# Run the test suite headless before packaging
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:QT_QPA_PLATFORM

.\.venv\Scripts\pyinstaller.exe packaging\tabrix.spec --noconfirm --clean

Write-Host ""
Write-Host "Built dist\TABRIX\TABRIX.exe"
Write-Host "The models\standard and models\lite folders are created (empty) next to TABRIX.exe on first start."
