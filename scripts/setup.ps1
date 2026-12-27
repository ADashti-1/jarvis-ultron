# JARVIS / ULTRON One-Time Windows Setup Script
# Run from PowerShell: .\scripts\setup.ps1

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

Write-Host "=== JARVIS / ULTRON Setup (Windows 11 / Intel Core Ultra) ===" -ForegroundColor Cyan

# 1. Python virtual environment
if (-not (Test-Path "$RootDir\.venv")) {
    Write-Host "[1/4] Creating Python virtual environment..." -ForegroundColor Yellow
    python -m venv "$RootDir\.venv"
} else {
    Write-Host "[1/4] Python virtual environment already exists." -ForegroundColor Green
}

# 2. Install Python backend & AI dependencies
Write-Host "[2/4] Installing core Python dependencies..." -ForegroundColor Yellow
& "$RootDir\.venv\Scripts\pip.exe" install -r "$RootDir\requirements.txt"

Write-Host "[3/4] Installing Intel OpenVINO, ONNX Runtime, and Faster-Whisper..." -ForegroundColor Yellow
& "$RootDir\.venv\Scripts\pip.exe" install -r "$RootDir\requirements-ai.txt"

# 3. Build ULTRON Frontend
Write-Host "[4/4] Installing & building ULTRON 3D Holographic Frontend..." -ForegroundColor Yellow
Push-Location "$RootDir\frontend"
npm install
npm run build
Pop-Location

# 4. Copy default config if .env does not exist
if (-not (Test-Path "$RootDir\.env")) {
    Copy-Item "$RootDir\config\default.env" "$RootDir\.env"
    Write-Host "Created default .env file from config/default.env" -ForegroundColor Green
}

Write-Host "`nSetup complete! Launch JARVIS / ULTRON anytime with: .\start_jarvis.bat" -ForegroundColor Green
