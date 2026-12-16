<#
.SYNOPSIS
    Hidden launcher for the FotoMind PC worker, invoked by Windows Task Scheduler.
#>
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$LogDir = Join-Path $Root ".data"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "worker.log"

# Keep the log file bounded (~5 MB, one backup).
if ((Test-Path $LogFile) -and (Get-Item $LogFile).Length -gt 5MB) {
    Move-Item -Force $LogFile "$LogFile.1"
}

$Worker = Join-Path $Root ".venv\Scripts\fotomind-worker.exe"
$Timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path $LogFile -Value "[$Timestamp] Starting fotomind-worker run" -Encoding UTF8

& $Worker run 2>&1 | Out-File -FilePath $LogFile -Append -Encoding UTF8
