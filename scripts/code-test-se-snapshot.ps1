#Requires -Version 7
# code-test-se-snapshot.ps1 — code-test 副作用(SE)前後快照與比對
# 快照:pwsh -NoProfile -File C:\Users\USER\.claude\scripts\code-test-se-snapshot.ps1 -Sandbox <沙盒> -Project <專案根> -Out <檔>.json [-ExtraDirs <目錄>[,<目錄>]] [-TempRoot <目錄>]
#   輸出 JSON:①監聽埠(LocalPort、OwningProcess、程序名) ②命令列或執行檔路徑含 -Sandbox 或 -Project 的行程
#   ③subst 輸出 ④TempRoot(預設 $env:TEMP)第一層資料夾(名稱 + 建立時間) ⑤-ExtraDirs 各目錄的第一層清單
#   不給 -Out 就把 JSON 印到 stdout。本腳本與它的上層行程(呼叫它的 shell)不列入行程清單。
# 比對:pwsh -NoProfile -File C:\Users\USER\.claude\scripts\code-test-se-snapshot.ps1 -Compare <a.json> <b.json>
#   印「差異筆數: N」和逐筆差異("+" = 只在 b、"-" = 只在 a);只讀、不寫任何檔。
# 結束碼:快照 0;比對 N=0 → 0、N>0 → 1;參數或檔案錯誤 → 2。輸出一律 UTF-8(41-lessons L110)。

[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Sandbox,
  [string]$Project,
  [string]$Out,
  [string[]]$ExtraDirs = @(),
  [string]$TempRoot = $env:TEMP,
  [switch]$Compare,
  [Parameter(Position = 0)][string]$FileA,
  [Parameter(Position = 1)][string]$FileB
)

$ErrorActionPreference = 'Stop'

$script:Utf8NoBom = [System.Text.UTF8Encoding]::new($false)
$script:OriginalOutputEncoding = $null
try { $script:OriginalOutputEncoding = [Console]::OutputEncoding } catch { }
try {
  [Console]::OutputEncoding = $script:Utf8NoBom
  $OutputEncoding = $script:Utf8NoBom
} catch { }

function ConvertTo-SeList($Value) {
  if ($null -eq $Value) { return @() }
  return @($Value)
}

function Format-SeTicks([long]$Ticks) {
  return ([datetime]::new($Ticks, [DateTimeKind]::Utc)).ToString('yyyy-MM-ddTHH:mm:ss.fffffffZ')
}

function Get-SeListeners {
  $names = @{}
  foreach ($proc in (Get-Process -ErrorAction SilentlyContinue)) { $names[[int]$proc.Id] = $proc.ProcessName }
  $seen = New-Object 'System.Collections.Generic.HashSet[string]'
  $rows = New-Object System.Collections.Generic.List[object]
  foreach ($conn in (Get-NetTCPConnection -State Listen -ErrorAction Stop)) {
    $ownerId = [int]$conn.OwningProcess
    $ownerName = if ($names.ContainsKey($ownerId)) { $names[$ownerId] } else { '' }
    if ($seen.Add("$($conn.LocalPort)|$ownerId|$ownerName")) {
      $rows.Add([pscustomobject]@{ port = [int]$conn.LocalPort; pid = $ownerId; process = $ownerName })
    }
  }
  return @($rows | Sort-Object port, pid)
}

function Test-SeContainsNeedle([string[]]$Texts, [string[]]$Needles) {
  foreach ($text in $Texts) {
    if ([string]::IsNullOrEmpty($text)) { continue }
    foreach ($needle in $Needles) {
      if ($text.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0) { return $true }
    }
  }
  return $false
}

function Get-SeProcesses([string[]]$Needles) {
  $needleList = New-Object System.Collections.Generic.List[string]
  foreach ($needle in $Needles) {
    if ([string]::IsNullOrWhiteSpace($needle)) { continue }
    $trimmed = $needle.TrimEnd('\', '/')
    if ($trimmed.Length -eq 0) { continue }
    $needleList.Add($trimmed)
    $needleList.Add($trimmed.Replace('\', '/'))
  }
  if ($needleList.Count -eq 0) { return @() }

  $all = @(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop)
  $byId = @{}
  foreach ($proc in $all) { $byId[[int]$proc.ProcessId] = $proc }

  # 本行程與所有上層行程不列入:它們的命令列帶著 -Sandbox/-Project 參數,前後兩次也不會是同一個。
  $skip = New-Object 'System.Collections.Generic.HashSet[int]'
  $cursor = [int]$PID
  while ($byId.ContainsKey($cursor) -and $skip.Add($cursor)) { $cursor = [int]$byId[$cursor].ParentProcessId }

  $rows = New-Object System.Collections.Generic.List[object]
  foreach ($proc in $all) {
    $procId = [int]$proc.ProcessId
    if ($skip.Contains($procId)) { continue }
    if (-not (Test-SeContainsNeedle @([string]$proc.CommandLine, [string]$proc.ExecutablePath) $needleList)) { continue }
    $rows.Add([pscustomobject]@{
      pid  = $procId
      name = [string]$proc.Name
      path = [string]$proc.ExecutablePath
      cmd  = [string]$proc.CommandLine
    })
  }
  return @($rows | Sort-Object pid)
}

function Get-SeSubst {
  # subst.exe 依主控台碼頁輸出;暫時還原原本的輸出編碼再讀,避免含中文的對應路徑被誤解碼。
  $lines = @()
  try {
    if ($script:OriginalOutputEncoding) { [Console]::OutputEncoding = $script:OriginalOutputEncoding }
    $lines = @(& subst.exe 2>&1 | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
  } finally {
    try { [Console]::OutputEncoding = $script:Utf8NoBom } catch { }
  }
  return $lines
}

function Get-SeDirItems([string]$Path, [bool]$DirectoriesOnly) {
  if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Container)) { return @() }
  $children = Get-ChildItem -LiteralPath $Path -Force -ErrorAction SilentlyContinue
  if ($DirectoriesOnly) { $children = $children | Where-Object { $_.PSIsContainer } }
  return @(foreach ($child in ($children | Sort-Object Name)) {
    [pscustomobject]@{
      name         = $child.Name
      type         = $(if ($child.PSIsContainer) { 'D' } else { 'F' })
      createdTicks = [long]$child.CreationTimeUtc.Ticks
    }
  })
}

function Split-SeExtraDirs([string[]]$Values) {
  # pwsh -File 不會把 a,b 拆成陣列;整段不是現存目錄時才依 , ; 拆開。
  $result = New-Object System.Collections.Generic.List[string]
  foreach ($value in $Values) {
    if ([string]::IsNullOrWhiteSpace($value)) { continue }
    if (Test-Path -LiteralPath $value) { $result.Add($value); continue }
    foreach ($part in ($value -split '[,;]')) {
      if (-not [string]::IsNullOrWhiteSpace($part)) { $result.Add($part.Trim()) }
    }
  }
  return @($result)
}

function Get-SeSnapshot {
  $extra = @(foreach ($dir in (Split-SeExtraDirs $ExtraDirs)) {
    [pscustomobject]@{
      path   = $dir
      exists = [bool](Test-Path -LiteralPath $dir -PathType Container)
      items  = @(Get-SeDirItems $dir $false)
    }
  })
  return [pscustomobject]@{
    schema    = 1
    taken     = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    sandbox   = $Sandbox
    project   = $Project
    tempRoot  = $TempRoot
    listeners = @(Get-SeListeners)
    processes = @(Get-SeProcesses @($Sandbox, $Project))
    subst     = @(Get-SeSubst)
    tempDirs  = @(Get-SeDirItems $TempRoot $true)
    extraDirs = @($extra)
  }
}

function Get-SeKeys($Snap) {
  $set = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::Ordinal)
  foreach ($row in (ConvertTo-SeList $Snap.listeners)) {
    [void]$set.Add("監聽埠: $($row.port) PID=$($row.pid) $($row.process)")
  }
  foreach ($row in (ConvertTo-SeList $Snap.processes)) {
    $what = if ($row.cmd) { $row.cmd } else { $row.path }
    [void]$set.Add("行程: PID=$($row.pid) $($row.name) $what")
  }
  foreach ($row in (ConvertTo-SeList $Snap.subst)) {
    [void]$set.Add("subst: $row")
  }
  foreach ($row in (ConvertTo-SeList $Snap.tempDirs)) {
    [void]$set.Add("TEMP 資料夾: $($row.name) 建立於 $(Format-SeTicks $row.createdTicks)")
  }
  foreach ($dir in (ConvertTo-SeList $Snap.extraDirs)) {
    if ($dir.exists) { [void]$set.Add("額外目錄存在: $($dir.path)") }
    foreach ($row in (ConvertTo-SeList $dir.items)) {
      [void]$set.Add("額外目錄 $($dir.path): [$($row.type)] $($row.name) 建立於 $(Format-SeTicks $row.createdTicks)")
    }
  }
  # 前面加逗號:包成單元素陣列,否則 PowerShell 會把 HashSet 展開 — 0 項變 null(.Contains 噴錯)、1 項變字串(.Contains 變子字串比對)。
  return ,$set
}

function Read-SeSnapshotFile([string]$Path) {
  $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
  if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { throw "找不到快照檔: $Path" }
  $text = [System.IO.File]::ReadAllText($full, $script:Utf8NoBom)
  try { return ($text | ConvertFrom-Json -ErrorAction Stop) } catch { throw "快照檔不是有效的 JSON: $Path" }
}

try {
  if ($Compare) {
    if ([string]::IsNullOrWhiteSpace($FileA) -or [string]::IsNullOrWhiteSpace($FileB)) {
      [Console]::Error.WriteLine('用法: code-test-se-snapshot.ps1 -Compare <a.json> <b.json>')
      exit 2
    }
    $keysA = Get-SeKeys (Read-SeSnapshotFile $FileA)
    $keysB = Get-SeKeys (Read-SeSnapshotFile $FileB)
    $onlyB = @($keysB | Where-Object { -not $keysA.Contains($_) } | Sort-Object)
    $onlyA = @($keysA | Where-Object { -not $keysB.Contains($_) } | Sort-Object)
    $diffCount = $onlyA.Count + $onlyB.Count
    Write-Output ("差異筆數: {0}" -f $diffCount)
    foreach ($line in $onlyB) { Write-Output "+ $line" }
    foreach ($line in $onlyA) { Write-Output "- $line" }
    if ($diffCount -eq 0) { exit 0 }
    exit 1
  }

  if ([string]::IsNullOrWhiteSpace($Sandbox) -and [string]::IsNullOrWhiteSpace($Project)) {
    [Console]::Error.WriteLine('用法: code-test-se-snapshot.ps1 -Sandbox <沙盒> -Project <專案根> [-Out <檔>.json] [-ExtraDirs <目錄>] [-TempRoot <目錄>]')
    exit 2
  }

  $snap = Get-SeSnapshot
  $json = $snap | ConvertTo-Json -Depth 8
  if ([string]::IsNullOrWhiteSpace($Out)) {
    Write-Output $json
  } else {
    $outFull = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
    $outDir = Split-Path -Parent $outFull
    if ($outDir -and -not (Test-Path -LiteralPath $outDir -PathType Container)) { New-Item -ItemType Directory -Path $outDir -Force | Out-Null }
    [System.IO.File]::WriteAllText($outFull, $json, $script:Utf8NoBom)
    Write-Output ("已寫入快照: {0}(監聽埠 {1}、行程 {2}、subst {3}、TEMP 資料夾 {4}、額外目錄 {5})" -f $outFull, $snap.listeners.Count, $snap.processes.Count, $snap.subst.Count, $snap.tempDirs.Count, $snap.extraDirs.Count)
  }
  exit 0
} catch {
  [Console]::Error.WriteLine("code-test-se-snapshot 失敗: $($_.Exception.Message)")
  exit 2
}
