# JARVIS / ULTRON Native Windows Desktop Launcher
# Launches the standalone ULTRON desktop application (which supervises the localhost JARVIS backend,
# renders the native Full ULTRON HUD, floating Dynamic Island overlay, and System Tray).

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$VenvPython = "$RootDir\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Virtual environment not found. Running scripts\setup.ps1 first..." -ForegroundColor Yellow
    & "$RootDir\scripts\setup.ps1"
}

if (-not (Test-Path "$RootDir\frontend\dist\index.html")) {
    Write-Host "Building ULTRON frontend bundle..." -ForegroundColor Yellow
    npm --prefix "$RootDir\frontend" run build
}

$PackagedExe = "$RootDir\desktop\release\win-unpacked\ULTRON.exe"
$DevElectron = "$RootDir\desktop\node_modules\electron\dist\electron.exe"

Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "  ULTRON // JARVIS Native Windows 11 Desktop App" -ForegroundColor Cyan
Write-Host "  Shortcuts: Ctrl+Alt+U (Full) | Ctrl+Alt+I (Island)" -ForegroundColor Green
Write-Host "             Ctrl+Alt+H (Hide) | Ctrl+Alt+Space (PTT)" -ForegroundColor Green
Write-Host "=====================================================" -ForegroundColor Cyan

if (Test-Path $PackagedExe) {
    Start-Process -FilePath $PackagedExe -WorkingDirectory $RootDir
} elseif (Test-Path $DevElectron) {
    Start-Process -FilePath $DevElectron -ArgumentList "`"$RootDir\desktop`"" -WorkingDirectory $RootDir
} else {
    Write-Host "Installing Electron desktop shell..." -ForegroundColor Yellow
    npm --prefix "$RootDir\desktop" install
    Start-Process -FilePath $DevElectron -ArgumentList "`"$RootDir\desktop`"" -WorkingDirectory $RootDir
}
