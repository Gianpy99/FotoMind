<#
.SYNOPSIS
    Install, inspect or remove the Windows Task Scheduler job that starts fotomind-worker at logon.

.EXAMPLE
    .\scripts\install-worker-autostart.ps1 -StartNow
    .\scripts\install-worker-autostart.ps1 -Status
    .\scripts\install-worker-autostart.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$TaskName = "FotoMindWorker",
    [switch]$StartNow,
    [switch]$Status,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Launcher = Join-Path $Root "scripts\run-worker-hidden.ps1"
$Worker = Join-Path $Root ".venv\Scripts\fotomind-worker.exe"
$LogFile = Join-Path $Root ".data\worker.log"

if ($Status) {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task) {
        Write-Host "Task '$TaskName' is not installed."
        exit 0
    }
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Host "Task:       $TaskName ($($task.State))"
    Write-Host "Last run:   $($info.LastRunTime)"
    Write-Host "Last code:  $($info.LastTaskResult)"
    if (Test-Path $LogFile) {
        Write-Host "`nRecent log ($LogFile):"
        Get-Content $LogFile -Tail 15
    }
    exit 0
}

if ($Uninstall) {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task) {
        Write-Host "Task '$TaskName' is not installed."
        exit 0
    }
    if ($task.State -eq "Running") {
        Stop-ScheduledTask -TaskName $TaskName
    }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
    exit 0
}

if (-not (Test-Path $Worker)) {
    throw "Worker executable not found at $Worker. Run .\scripts\setup-dev.ps1 first."
}
if (-not (Test-Path $Launcher)) {
    throw "Launcher script not found at $Launcher."
}

$UserId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Launcher`"" `
    -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$Principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType Interactive -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 2) `
    -ExecutionTimeLimit (New-TimeSpan -Days 0) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Description "FotoMind PC worker: polls the Pi API for scan jobs and uploads metadata/previews." `
    -Action $Action `
    -Trigger $Trigger `
    -Principal $Principal `
    -Settings $Settings `
    -Force | Out-Null

Write-Host "Installed scheduled task '$TaskName' (runs at logon for $UserId, logs to .data\worker.log)."

if ($StartNow) {
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Started '$TaskName'. Check status with: .\scripts\install-worker-autostart.ps1 -Status"
}
