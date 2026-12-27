<#
.SYNOPSIS
    Builds the ULTRON frontend, packages the standalone Windows desktop app (ULTRON.exe)
    and Windows NSIS Installer, and registers the Start Menu shortcut.
#>
$ErrorActionPreference = "Stop"
$JarvisRoot = Split-Path -Parent $PSScriptRoot

Write-Host "[1/4] Generating ULTRON icons..." -ForegroundColor Cyan
& "$JarvisRoot\.venv\Scripts\python.exe" "$JarvisRoot\scripts\generate_icons.py"

Write-Host "[2/4] Building ULTRON React + Three.js frontend..." -ForegroundColor Cyan
npm --prefix "$JarvisRoot\frontend" run build
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }

Write-Host "[3/4] Packaging standalone Windows desktop app & NSIS installer..." -ForegroundColor Cyan
npm --prefix "$JarvisRoot\desktop" run dist
if ($LASTEXITCODE -ne 0) { throw "Electron build failed" }

Write-Host "[4/4] Creating Windows Start Menu shortcut..." -ForegroundColor Cyan
& "$JarvisRoot\scripts\install_start_menu.ps1"

Write-Host ""
Write-Host "Build complete!" -ForegroundColor Green
Write-Host "  Standalone EXE : $JarvisRoot\desktop\release\win-unpacked\ULTRON.exe"
Write-Host "  Windows Setup  : $JarvisRoot\desktop\release\ULTRON-Setup-1.0.0.exe"
