# Build the Freefall Windows tray app.
#
# Requires Windows, the installed Freefall Windows preview (for the brain and
# client), and Python 3.11+ on PATH. The Rust client that adds Drive,
# confirmation prompts and live steps is built separately with Cargo; see
# README.md. Freefall.spec makes PyInstaller write dist\Freefall\Freefall.exe.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $python -m pip install --upgrade pip
& $python -m pip install -r requirements.txt
& $python -m compileall -q freefall_gui
& $python -m PyInstaller --noconfirm --clean Freefall.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host "Built: $(Join-Path $PSScriptRoot 'dist\Freefall\Freefall.exe')"
