<#
.SYNOPSIS
  aither-windows-fleet-checkin.ps1 — Windows parity counterpart to Linux awnix-fleet-checkin.
  Pulls Aitherium/aitheros-ui on schedule (15m timer + logon), runs sync-awkit-shell.cjs,
  reloads AitherOS Desk when files change, and writes a receipt to ~/.aither/state/fleet-checkin.json.
#>
[CmdletBinding()]
param(
  [string]$RepoDir = $(if ($env:AITHER_UI_ROOT) { $env:AITHER_UI_ROOT } else { Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }),
  [string]$Branch = "",
  [string]$Trigger = "manual",
  [switch]$NoRestart,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"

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

if ($dirty) {
  # Never clobber uncommitted local changes; still ensure awkit-shell parity is intact.
  $syncChanged = $false
  if (Test-Path $syncScript) {
    & node $syncScript --check *> $null
    if ($LASTEXITCODE -ne 0 -and -not $DryRun) {
      & node $syncScript *> $null
      $syncChanged = ($LASTEXITCODE -eq 0)
    }
  }
  Write-Receipt @{
    ok = $true
    status = "skipped_dirty"
    commit_before = $commitBefore
    commit_after = $commitBefore
    running_desk_commit = $(if ($prevReceipt -and $prevReceipt.running_desk_commit) { [string]$prevReceipt.running_desk_commit } else { $null })
    changed = $syncChanged
  }
  Write-Output "fleet-checkin: skipped git pull (dirty worktree at $commitBefore)"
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
}
Write-Output "fleet-checkin: $(if ($changed) { "updated $commitBefore -> $commitAfter" } elseif ($staleDeskRestart) { "restarted_stale ($commitAfter)" } else { "up_to_date ($commitAfter)" }) rebuilt_dist=$rebuiltDist restarted=$restarted awsettings=$awsettingsSync"
