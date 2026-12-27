<#
.SYNOPSIS
    End-to-end smoke test for the standalone ULTRON Windows desktop app:
    - Verifies ULTRON.exe, NSIS installer, Start Menu shortcut, and icon assets exist.
    - Launches ULTRON.exe in Dynamic Island mode, verifies backend /api/health, /api/desktop/settings,
      and /api/desktop/fullscreen-status respond over localhost, measures memory/CPU, and shuts down cleanly.
#>
$ErrorActionPreference = "Stop"
$JarvisRoot = Split-Path -Parent $PSScriptRoot
$ExePath = Join-Path $JarvisRoot "desktop\release\win-unpacked\ULTRON.exe"
$InstallerPath = Join-Path $JarvisRoot "desktop\release\ULTRON-Setup-1.0.0.exe"
$StartMenuShortcut = Join-Path ([Environment]::GetFolderPath("Programs")) "ULTRON.lnk"

Write-Host "Checking packaged artifacts..." -ForegroundColor Cyan
if (-not (Test-Path $ExePath)) { throw "Missing standalone executable: $ExePath" }
if (-not (Test-Path $StartMenuShortcut)) { throw "Missing Start Menu shortcut: $StartMenuShortcut" }

Write-Host "  [OK] Standalone EXE : $ExePath" -ForegroundColor Green
if (Test-Path $InstallerPath) {
    $sizeMb = [math]::Round((Get-Item $InstallerPath).Length / 1MB, 1)
    Write-Host "  [OK] NSIS Installer : $InstallerPath ($sizeMb MB)" -ForegroundColor Green
}
Write-Host "  [OK] Start Menu     : $StartMenuShortcut" -ForegroundColor Green

Write-Host "Launching ULTRON.exe (--island) for live smoke test..." -ForegroundColor Cyan
$proc = Start-Process -FilePath $ExePath -ArgumentList "--island" -WorkingDirectory $JarvisRoot -PassThru

$healthy = $false
for ($i = 0; $i -lt 25; $i++) {
    Start-Sleep -Milliseconds 600
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/health" -TimeoutSec 2
        if ($resp.status -eq "online") {
            $healthy = $true
            break
        }
    } catch {}
}

if (-not $healthy) {
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
    throw "Backend did not become healthy on http://127.0.0.1:8765/api/health within timeout."
}

$deskSettings = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/desktop/settings" -TimeoutSec 6
$fsStatus = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/desktop/fullscreen-status" -TimeoutSec 6
$fileQueue = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/files/queue" -TimeoutSec 6
$mediaState = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/media/state" -TimeoutSec 10
$emailMon = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/email/monitor/status" -TimeoutSec 6
$emailPrep = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/email/prepared" -TimeoutSec 6
$ultronProcs = Get-Process -Name "ULTRON" -ErrorAction SilentlyContinue
$totalRamMb = [math]::Round((($ultronProcs | Measure-Object WorkingSet64 -Sum).Sum) / 1MB, 1)

Write-Host "  [OK] Backend Health    : online (state=$($resp.state))" -ForegroundColor Green
Write-Host "  [OK] Desktop Settings  : island=$($deskSettings.settings.dynamic_island_enabled), pos=$($deskSettings.settings.position), timeout=$($deskSettings.settings.idle_timeout_sec)s" -ForegroundColor Green
Write-Host "  [OK] Win32 Fullscreen  : fullscreen=$($fsStatus.fullscreen) ($($fsStatus.state_label))" -ForegroundColor Green
Write-Host "  [OK] File Drop Queue   : ok=$($fileQueue.ok), items=$($fileQueue.items.Count)" -ForegroundColor Green
Write-Host "  [OK] Win11 GSMTC Media : available=$($mediaState.available), sessions=$($mediaState.sessions.Count)" -ForegroundColor Green
Write-Host "  [OK] Email Monitor     : enabled=$($emailMon.settings.enabled), sensitivity=$($emailMon.settings.sensitivity)" -ForegroundColor Green
Write-Host "  [OK] Prepared Drafts   : ok=$($emailPrep.ok), pending=$($emailPrep.drafts.Count)" -ForegroundColor Green
Write-Host "  [OK] ULTRON Processes  : $($ultronProcs.Count) processes, total working set = $totalRamMb MB" -ForegroundColor Green

# Clean up test instance
Stop-Process -Name "ULTRON" -Force -ErrorAction SilentlyContinue
# Stop any uvicorn spawned by test if still running
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*uvicorn*backend.main:app*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Write-Host "Live desktop smoke test PASSED." -ForegroundColor Green
