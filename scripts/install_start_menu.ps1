<#
.SYNOPSIS
    Installs a Windows Start Menu shortcut for the standalone ULTRON desktop application.
#>
$ErrorActionPreference = "Stop"

$JarvisRoot = Split-Path -Parent $PSScriptRoot
$ExePath = Join-Path $JarvisRoot "desktop\release\win-unpacked\ULTRON.exe"
$IconPath = Join-Path $JarvisRoot "desktop\assets\ultron.ico"

if (-not (Test-Path $ExePath)) {
    Write-Host "Packaged ULTRON.exe not found at $ExePath. Falling back to Electron launcher." -ForegroundColor Yellow
    $ExePath = Join-Path $JarvisRoot "desktop\node_modules\electron\dist\electron.exe"
    $Arguments = "`"$JarvisRoot\desktop`""
} else {
    $Arguments = ""
}

$StartMenuDir = [Environment]::GetFolderPath("Programs")
if (-not $StartMenuDir) {
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
}
$ShortcutPath = Join-Path $StartMenuDir "ULTRON.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $ExePath
if ($Arguments) { $Shortcut.Arguments = $Arguments }
$Shortcut.WorkingDirectory = $JarvisRoot
$Shortcut.Description = "ULTRON // JARVIS Autonomous Windows AI Assistant"
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.Save()

Write-Host "Windows Start Menu shortcut created: $ShortcutPath" -ForegroundColor Green
Write-Host "Target: $ExePath $Arguments" -ForegroundColor Cyan
