# Builds a standalone WaddleDuck.exe into .\dist
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv")) { python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip --quiet
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt --quiet

& .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed --hidden-import pystray._win32 `
    --name WaddleDuck waddle.py

Write-Host "`nBuilt: $PSScriptRoot\dist\WaddleDuck.exe" -ForegroundColor Green
