<#
.SYNOPSIS
  aither-windows-fleet-checkin.ps1 — Windows parity counterpart to Linux awnix-fleet-checkin.
  Pulls Aitherium/aitheros-ui on schedule (15m timer + logon), runs sync-awkit-shell.cjs,
  reloads AitherOS Desk when files change, and writes a receipt to ~/.aither/state/fleet-checkin.json.
#>
[CmdletBinding()]
param(
  [string]$RepoDir = "",
  [string]$Branch = "",
  [string]$Trigger = "manual",
  [switch]$NoRestart,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if (-not $RepoDir) {
  if ($env:AITHEROS_UI_DIR) {
    $RepoDir = $env:AITHEROS_UI_DIR
  } elseif ($env:AITHER_UI_ROOT) {
    $RepoDir = $env:AITHER_UI_ROOT
  } elseif ($PSScriptRoot) {
    $RepoDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
  } else {
    $RepoDir = Join-Path $HOME "aitheros-ui"
  }
}

$stateDir = Join-Path $HOME ".aither\state"
$receiptPath = Join-Path $stateDir "fleet-checkin.json"
$awsettingsPath = Join-Path $HOME ".aither\settings.json"
$cfgPath = Join-Path $HOME ".config\awnix\fleet-checkin.json"

if (-not (Test-Path $stateDir)) {
  New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
}

# Respect awsettings (~/.aither/settings.json fleet_checkin section) + ~/.config/awnix/fleet-checkin.json
$enabled = $true
$cfgBranch = ""
foreach ($p in @($awsettingsPath, $cfgPath)) {
  if (Test-Path $p) {
    try {
      $raw = Get-Content $p -Raw | ConvertFrom-Json
      $sec = if ($p -eq $awsettingsPath) { $raw.fleet_checkin } else { $raw }
      if ($null -ne $sec) {
        if ($null -ne $sec.enabled) { $enabled = [bool]$sec.enabled }
        if ($sec.branch) { $cfgBranch = [string]$sec.branch }
      }
    } catch {}
  }
}
if (-not $Branch) {
  $Branch = if ($cfgBranch) { $cfgBranch } else { "main" }
}

function Write-Receipt {
  param([hashtable]$Data)
  $Data["host"] = $env:COMPUTERNAME
  $Data["platform"] = "win32"
  $Data["repo_dir"] = $RepoDir
  $Data["branch"] = $Branch
  $Data["trigger"] = $Trigger
  $Data["updated_at"] = (Get-Date).ToUniversalTime().ToString("o")
  $json = $Data | ConvertTo-Json -Depth 5
  $tmp = "$receiptPath.tmp"
  Set-Content -Path $tmp -Value $json -Encoding UTF8
  Move-Item -Path $tmp -Destination $receiptPath -Force
}

if (-not $enabled) {
  Write-Receipt @{ ok = $true; status = "disabled"; changed = $false }
  Write-Output "fleet-checkin: disabled via awsettings / fleet-checkin.json"
  exit 0
}

# Sync portable Desk preferences via awsettings (best-effort, non-blocking)
# Canonical live preferences hub is https://app.aitherium.com/api/settings/preferences
# (api.aitherium.com returns 404; dead local 127.0.0.1:3003 refuses connections).
$awsettingsSync = "skipped"
if (-not $DryRun) {
  $canonicalPrefsUrl = "https://app.aitherium.com/api/settings/preferences"
  $awCfgPath = Join-Path $HOME ".awsettings\config.json"
  if (Test-Path $awCfgPath) {
    try {
      $awCfg = Get-Content -Path $awCfgPath -Raw | ConvertFrom-Json
      $curUrl = [string]($awCfg.url)
      if (-not $curUrl -or $curUrl -match "api\.aitherium\.com/api/settings/preferences|127\.0\.0\.1:3003") {
        $awCfg | Add-Member -NotePropertyName url -NotePropertyValue $canonicalPrefsUrl -Force
        [System.IO.File]::WriteAllText($awCfgPath, (($awCfg | ConvertTo-Json -Depth 5) + "`n"), (New-Object System.Text.UTF8Encoding($false)))
      }
    } catch { }
  }
  $awCmd = Get-Command awsettings -ErrorAction SilentlyContinue
  if ($awCmd) {
    try {
      $targetUrl = if ($env:AWSETTINGS_URL) { $env:AWSETTINGS_URL } else { $canonicalPrefsUrl }
      & $awCmd.Source --url $targetUrl --quiet --domain desk pull *> $null
      $awsettingsSync = if ($LASTEXITCODE -eq 0) { "ok" } else { "error:$LASTEXITCODE" }
    } catch {
      $awsettingsSync = "error"
    }
  } else {
    $awsettingsSync = "unavailable"
  }
}

if (-not (Test-Path (Join-Path $RepoDir ".git"))) {
  Write-Receipt @{ ok = $false; status = "missing_repo"; changed = $false }
  Write-Error "aitheros-ui repo not found at $RepoDir"
  exit 1
}

$prevReceipt = $null
if (Test-Path $receiptPath) {
  try { $prevReceipt = Get-Content -Path $receiptPath -Raw | ConvertFrom-Json } catch { $prevReceipt = $null }
}

$commitBefore = (& git -C $RepoDir rev-parse --short HEAD 2>$null).Trim()
$dirty = (& git -C $RepoDir status --porcelain 2>$null)
$syncScript = Join-Path $RepoDir "packages\awkit-shell\sync-awkit-shell.cjs"

function Get-RunningDeskProcesses {
  return @(Get-CimInstance Win32_Process -Filter "Name='electron.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*aitheros-ui*desk*" -and $_.CommandLine -notlike "*--type=*" })
}

function Test-DeskProcessStale {
  param(
    [array]$RunningProcs,
    [string]$HeadCommit,
    [string]$HeadCommitIso,
    [object]$PreviousReceipt
  )
  if (-not $RunningProcs -or $RunningProcs.Count -eq 0) { return $false }
  if ($PreviousReceipt -and $PreviousReceipt.running_desk_commit) {
    $recorded = [string]$PreviousReceipt.running_desk_commit
    if ($recorded -and $HeadCommit -and $recorded -ne $HeadCommit) {
      return $true
    }
  }
  if ($HeadCommitIso) {
    try {
      $headUtc = [DateTimeOffset]::Parse($HeadCommitIso).UtcDateTime
      foreach ($p in $RunningProcs) {
        if ($p.CreationDate) {
          $procUtc = ([DateTime]$p.CreationDate).ToUniversalTime()
          if ($procUtc -lt $headUtc) { return $true }
        }
      }
    } catch { }
  }
  return $false
}

function Resolve-AwbeamPython {
  $candidates = @()
  foreach ($cmdName in @("pythonw", "python", "python3")) {
    $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*WindowsApps*")) {
      $candidates += $cmd.Source
    }
  }
  $pyRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"
  if (Test-Path $pyRoot) {
    foreach ($dir in (Get-ChildItem -Path $pyRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
      $pw = Join-Path $dir.FullName "pythonw.exe"
      $py = Join-Path $dir.FullName "python.exe"
      if (Test-Path $pw) { $candidates += $pw }
      if (Test-Path $py) { $candidates += $py }
    }
  }
  foreach ($cand in $candidates) {
    if ($cand -like "*pythonw.exe" -and (Test-Path $cand)) {
      return @{ exe = $cand; is_windowless = $true }
    }
  }
  foreach ($cand in $candidates) {
    if ($cand -like "*python*.exe" -and (Test-Path $cand)) {
      $siblingPw = Join-Path (Split-Path -Parent $cand) "pythonw.exe"
      if (Test-Path $siblingPw) {
        return @{ exe = $siblingPw; is_windowless = $true }
      }
      return @{ exe = $cand; is_windowless = $false }
    }
  }
  return $null
}

function Get-AwbeamRescueProcesses {
  return @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*awbeam-rescue-win.py*" -and $_.CommandLine -like "*serve*" })
}

function Get-LocalTailnetIPv4 {
  try {
    $addr = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
      Where-Object { $_.IPAddress -like "100.*" } |
      Select-Object -First 1 -ExpandProperty IPAddress
    if ($addr) { return [string]$addr }
  } catch { }
  return ""
}

function Test-AwbeamRescueHealthy {
  param(
    [string]$HostIp = "",
    [int]$Port = 9449
  )
  $targets = @()
  if ($HostIp) { $targets += $HostIp }
  $targets += "127.0.0.1"
  foreach ($t in $targets) {
    try {
      $resp = Invoke-WebRequest -UseBasicParsing -Uri "http://${t}:${Port}/api/status" -TimeoutSec 2 -ErrorAction Stop
      if ($resp.StatusCode -eq 200 -and $resp.Content -match '"service"\s*:\s*"awbeam-rescue-win"') {
        return $true
      }
    } catch { }
  }
  return $false
}

function Ensure-AwbeamRescueService {
  param(
    [string]$RepoRoot,
    [int]$Port = 9449,
    [switch]$DryRun,
    [switch]$NoRestart,
    [switch]$ForceRestart
  )

  $rescueScript = Join-Path $RepoRoot "desktop\windows\awbeam-rescue-win.py"
  if (-not (Test-Path $rescueScript)) {
    return @{
      ok = $true
      status = "skipped_missing_script"
      task_name = "AitherOS-awbeam-rescue"
      task_status = "skipped"
      firewall_rule = "AitherOS-awbeam-rescue-9449"
      firewall_status = "skipped"
      started = $false
      healthy = $false
    }
  }

  $pyInfo = Resolve-AwbeamPython
  if ($null -eq $pyInfo) {
    return @{
      ok = $false
      status = "python_missing"
      task_name = "AitherOS-awbeam-rescue"
      task_status = "skipped"
      firewall_rule = "AitherOS-awbeam-rescue-9449"
      firewall_status = "skipped"
      started = $false
      healthy = $false
    }
  }

  $taskName = "AitherOS-awbeam-rescue"
  $fwRuleName = "AitherOS-awbeam-rescue-9449"
  $hiddenVbs = Join-Path $HOME ".aither\bin\run-hidden.vbs"
  if ($pyInfo.is_windowless) {
    $desiredExe = [string]$pyInfo.exe
    $desiredArgs = "`"$rescueScript`" serve --port $Port"
  } elseif (Test-Path $hiddenVbs) {
    $desiredExe = "wscript.exe"
    $desiredArgs = "//B //Nologo `"$hiddenVbs`" `"$($pyInfo.exe)`" `"$rescueScript`" serve --port $Port"
  } else {
    $desiredExe = [string]$pyInfo.exe
    $desiredArgs = "`"$rescueScript`" serve --port $Port"
  }

  # 1. Idempotently install/update the AitherOS-awbeam-rescue scheduled task
  $taskStatus = "up_to_date"
  $existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
  $taskDrifted = $false
  if ($null -eq $existingTask) {
    $taskDrifted = $true
  } else {
    $curAction = $existingTask.Actions | Select-Object -First 1
    if ($null -eq $curAction -or $curAction.Execute -ne $desiredExe -or $curAction.Arguments -ne $desiredArgs) {
      $taskDrifted = $true
    }
  }

  if ($taskDrifted) {
    if ($DryRun) {
      $taskStatus = if ($null -eq $existingTask) { "would_install" } else { "would_update" }
    } else {
      try {
        $action = New-ScheduledTaskAction -Execute $desiredExe -Argument $desiredArgs
        $tLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
        $settings = New-ScheduledTaskSettingsSet `
          -AllowStartIfOnBatteries `
          -DontStopIfGoingOnBatteries `
          -StartWhenAvailable `
          -ExecutionTimeLimit ([TimeSpan]::Zero) `
          -RestartCount 3 `
          -RestartInterval (New-TimeSpan -Minutes 1) `
          -MultipleInstances IgnoreNew
        Register-ScheduledTask `
          -TaskName $taskName `
          -Action $action `
          -Trigger @($tLogon) `
          -Settings $settings `
          -Description "AitherOS awbeam-rescue-win CPU-capture :$Port rescue viewer (tailnet-only)" `
          -Force | Out-Null
        $taskStatus = if ($null -eq $existingTask) { "installed" } else { "updated" }
      } catch {
        $taskStatus = "error:$($_.Exception.Message)"
      }
    }
  }

  # 2. Idempotently ensure Windows Firewall allows TCP 9449 from AitherMesh CGNAT (100.64.0.0/10)
  $fwStatus = "up_to_date"
  $fwNeedsUpdate = $false
  try {
    $existingFw = @(Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue)
    if ($existingFw.Count -eq 0) {
      $fwNeedsUpdate = $true
    } else {
      $ruleOk = $false
      foreach ($r in $existingFw) {
        $pf = $r | Get-NetFirewallPortFilter -ErrorAction SilentlyContinue
        $af = $r | Get-NetFirewallAddressFilter -ErrorAction SilentlyContinue
        $ports = @($pf.LocalPort)
        $remotes = @($af.RemoteAddress)
        if ($r.Enabled -eq "True" -and $r.Direction -eq "Inbound" -and $r.Action -eq "Allow" -and
            $pf.Protocol -eq "TCP" -and ($ports -contains [string]$Port) -and
            ($remotes -contains "100.64.0.0/10" -or $remotes -contains "100.64.0.0/255.192.0.0")) {
          $ruleOk = $true
          break
        }
      }
      if (-not $ruleOk) { $fwNeedsUpdate = $true }
    }
  } catch {
    $fwNeedsUpdate = $true
  }

  if ($fwNeedsUpdate) {
    if ($DryRun) {
      $fwStatus = "would_create"
    } else {
      try {
        Get-NetFirewallRule -DisplayName $fwRuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
        New-NetFirewallRule `
          -DisplayName $fwRuleName `
          -Direction Inbound `
          -Action Allow `
          -Protocol TCP `
          -LocalPort $Port `
          -RemoteAddress "100.64.0.0/10" `
          -Profile Any `
          -Enabled True `
          -Description "Allow AitherMesh (100.64.0.0/10) access to awbeam-rescue-win CPU rescue viewer on TCP $Port" `
          -ErrorAction Stop | Out-Null
        $fwStatus = "created"
      } catch {
        $fwStatus = "needs_elevation"
      }
    }
  }

  # 3. Ensure live service is running and responding on :9449
  $meshIp = Get-LocalTailnetIPv4
  $procs = @(Get-AwbeamRescueProcesses)
  $healthy = Test-AwbeamRescueHealthy -HostIp $meshIp -Port $Port
  $started = $false

  if ($ForceRestart -and $procs.Count -gt 0 -and -not $DryRun -and -not $NoRestart) {
    foreach ($p in $procs) {
      Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 700
    $procs = @()
    $healthy = $false
  }

  if (($procs.Count -eq 0 -or -not $healthy) -and -not $DryRun -and -not $NoRestart) {
    if ($procs.Count -gt 0 -and -not $healthy) {
      foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
      }
      Start-Sleep -Milliseconds 500
    }
    try {
      Start-ScheduledTask -TaskName $taskName -ErrorAction Stop
      Start-Sleep -Seconds 2
      $started = $true
    } catch { }
    $healthy = Test-AwbeamRescueHealthy -HostIp $meshIp -Port $Port
    if (-not $healthy) {
      try {
        Start-Process -FilePath $desiredExe -ArgumentList $desiredArgs -WindowStyle Hidden
        Start-Sleep -Seconds 2
        $started = $true
        $healthy = Test-AwbeamRescueHealthy -HostIp $meshIp -Port $Port
      } catch { }
    }
  }

  $overallStatus = if ($healthy) {
    if ($started -or $taskStatus -in @("installed", "updated") -or $fwStatus -eq "created") { "converged" } else { "up_to_date" }
  } elseif ($DryRun) {
    "dry_run"
  } else {
    "degraded"
  }

  return @{
    ok = ($healthy -or $DryRun)
    status = $overallStatus
    task_name = $taskName
    task_status = $taskStatus
    firewall_rule = $fwRuleName
    firewall_status = $fwStatus
    mesh_ip = $meshIp
    port = $Port
    started = $started
    healthy = $healthy
  }
}

if ($dirty) {
  # Never clobber uncommitted local changes; still ensure awkit-shell parity and awbeam-rescue service are intact.
  $syncChanged = $false
  if (Test-Path $syncScript) {
    & node $syncScript --check *> $null
    if ($LASTEXITCODE -ne 0 -and -not $DryRun) {
      & node $syncScript *> $null
      $syncChanged = ($LASTEXITCODE -eq 0)
    }
  }
  $awbeamRescue = Ensure-AwbeamRescueService -RepoRoot $RepoDir -DryRun:$DryRun -NoRestart:$NoRestart
  Write-Receipt @{
    ok = $true
    status = "skipped_dirty"
    commit_before = $commitBefore
    commit_after = $commitBefore
    running_desk_commit = $(if ($prevReceipt -and $prevReceipt.running_desk_commit) { [string]$prevReceipt.running_desk_commit } else { $null })
    changed = $syncChanged
    awbeam_rescue = $awbeamRescue
  }
  Write-Output "fleet-checkin: skipped git pull (dirty worktree at $commitBefore) awbeam_rescue=$($awbeamRescue.status)"
  exit 0
}

& git -C $RepoDir fetch origin $Branch --quiet 2>$null
if ($LASTEXITCODE -ne 0) {
  Write-Receipt @{
    ok = $false
    status = "fetch_failed"
    commit_before = $commitBefore
    commit_after = $commitBefore
    changed = $false
  }
  Write-Output "fleet-checkin: git fetch origin $Branch failed"
  exit 0
}

$remoteHead = (& git -C $RepoDir rev-parse --short "origin/$Branch" 2>$null).Trim()
$changed = $false

if ($remoteHead -and $remoteHead -ne $commitBefore) {
  if ($DryRun) {
    Write-Output "fleet-checkin: dry-run would fast-forward $commitBefore -> $remoteHead"
    exit 0
  }
  & git -C $RepoDir pull --ff-only origin $Branch --quiet 2>$null
  if ($LASTEXITCODE -ne 0) {
    Write-Receipt @{
      ok = $false
      status = "ff_failed"
      commit_before = $commitBefore
      commit_after = $commitBefore
      remote_head = $remoteHead
      changed = $false
    }
    Write-Output "fleet-checkin: git pull --ff-only failed ($commitBefore -> $remoteHead)"
    exit 1
  }
  $changed = $true
}

$commitAfter = (& git -C $RepoDir rev-parse --short HEAD 2>$null).Trim()
$headCommitIso = (& git -C $RepoDir log -1 --format=%cI HEAD 2>$null).Trim()

if (Test-Path $syncScript) {
  & node $syncScript --check *> $null
  if ($LASTEXITCODE -ne 0 -and -not $DryRun) {
    & node $syncScript *> $null
    if ($LASTEXITCODE -eq 0) { $changed = $true }
  }
}

$rebuiltDist = $false
$deskDir = Join-Path $RepoDir "apps\desk"
$distIndex = Join-Path $deskDir "dist\index.html"
$srcDir = Join-Path $deskDir "src"
$needsBuild = $false
if (Test-Path (Join-Path $deskDir "package.json")) {
  if (-not (Test-Path $distIndex)) {
    $needsBuild = $true
  } else {
    $distMtime = (Get-Item $distIndex).LastWriteTimeUtc
    $newerSrc = Get-ChildItem -Path $srcDir -Recurse -File -ErrorAction SilentlyContinue |
      Where-Object { $_.LastWriteTimeUtc -gt $distMtime } |
      Select-Object -First 1
    if ($newerSrc) { $needsBuild = $true }
  }
}
if ($needsBuild -and -not $DryRun) {
  $npmCmd = Get-Command npm -ErrorAction SilentlyContinue
  if ($npmCmd) {
    Push-Location $deskDir
    try {
      & $npmCmd.Source run build *> $null
      if ($LASTEXITCODE -eq 0) { $rebuiltDist = $true; $changed = $true }
    } finally {
      Pop-Location
    }
  }
}

$restarted = $false
$staleDeskRestart = $false
if (-not $DryRun) {
  $deskStartCmd = Join-Path $deskDir "desk-start.cmd"
  $startMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Aitherium"
  $browserLnk = Join-Path $startMenuDir "AitherBrowser.lnk"
  if ((Test-Path $deskStartCmd) -and -not (Test-Path $browserLnk)) {
    try {
      if (-not (Test-Path $startMenuDir)) {
        New-Item -ItemType Directory -Path $startMenuDir -Force | Out-Null
      }
      $wsh = New-Object -ComObject WScript.Shell
      $sc = $wsh.CreateShortcut($browserLnk)
      $sc.TargetPath = $deskStartCmd
      $sc.Arguments = "--browser"
      $sc.WorkingDirectory = $deskDir
      $sc.Description = "Open native AitherBrowser inside AitherDesk"
      $sc.Save()
    } catch { }
  }
}

$runningDesk = @(Get-RunningDeskProcesses)
$staleDesk = Test-DeskProcessStale -RunningProcs $runningDesk -HeadCommit $commitAfter -HeadCommitIso $headCommitIso -PreviousReceipt $prevReceipt
if (($changed -or $staleDesk) -and -not $NoRestart -and -not $DryRun) {
  $deskElectron = Join-Path $RepoDir "apps\desk\node_modules\electron\dist\electron.exe"
  if ($runningDesk.Count -gt 0 -and (Test-Path $deskElectron)) {
    foreach ($p in $runningDesk) {
      Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
    Start-Process -FilePath $deskElectron -ArgumentList $deskDir, "--keepalive" -WorkingDirectory $deskDir
    $restarted = $true
    if ($staleDesk -and -not $changed) { $staleDeskRestart = $true }
  }
}

$awbeamRescue = Ensure-AwbeamRescueService -RepoRoot $RepoDir -DryRun:$DryRun -NoRestart:$NoRestart -ForceRestart:$changed

$runningCommitOut = if ($restarted) {
  $commitAfter
} elseif ($runningDesk.Count -gt 0 -and -not $staleDesk) {
  $commitAfter
} elseif ($prevReceipt -and $prevReceipt.running_desk_commit) {
  [string]$prevReceipt.running_desk_commit
} else {
  $null
}

$statusLabel = if ($changed) {
  "updated"
} elseif ($staleDeskRestart) {
  "restarted_stale"
} else {
  "up_to_date"
}

Write-Receipt @{
  ok = $true
  status = $statusLabel
  commit_before = $commitBefore
  commit_after = $commitAfter
  remote_head = $remoteHead
  head_commit_time = $headCommitIso
  running_desk_commit = $runningCommitOut
  changed = $changed
  rebuilt_dist = $rebuiltDist
  restarted_desk = $restarted
  stale_desk_restart = $staleDeskRestart
  awsettings_pull = $awsettingsSync
  awbeam_rescue = $awbeamRescue
}
Write-Output "fleet-checkin: $(if ($changed) { "updated $commitBefore -> $commitAfter" } elseif ($staleDeskRestart) { "restarted_stale ($commitAfter)" } else { "up_to_date ($commitAfter)" }) rebuilt_dist=$rebuiltDist restarted=$restarted awsettings=$awsettingsSync awbeam_rescue=$($awbeamRescue.status)"
