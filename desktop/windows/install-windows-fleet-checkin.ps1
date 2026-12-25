<#
.SYNOPSIS
  Installs the AitherOS-UI-Fleet-Checkin Windows Scheduled Task (at logon + every 15m).
#>
[CmdletBinding()]
param(
  [string]$ScriptPath = "",
  [string]$RepoDir = ""
)

$ErrorActionPreference = "Stop"
if (-not $ScriptPath) {
  $ScriptPath = Join-Path $PSScriptRoot "aither-windows-fleet-checkin.ps1"
}
if (-not $RepoDir) {
  $RepoDir = (Resolve-Path (Join-Path (Split-Path -Parent $ScriptPath) "..\..")).Path
}
$taskName = "AitherOS-UI-Fleet-Checkin"
$arg = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ScriptPath`" -RepoDir `"$RepoDir`" -Trigger timer"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg
$tLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$tRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($tLogon, $tRepeat) -Settings $settings `
  -Description "Auto-sync AitherOS UI (aitheros-ui) + awkit-shell parity + Desk reload on Windows, mirroring Linux awnix-fleet-checkin" -Force | Out-Null

Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State | Format-List
