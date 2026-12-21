#Requires -Version 7
# quality-gate.ps1 — 專案品質關卡(第一項)
# 用法:pwsh -NoProfile -File C:\Users\USER\.claude\scripts\quality-gate.ps1 [-Root <專案路徑>] [-Changed <變更檔路徑,...>]
# 行為:從 -Root 往上找 .claude\quality.json,逐條執行裡面的指令,回報每條回傳碼與耗時。
# 契約檔每條可為字串(指令),或物件 {"command": "...", "when": ["相對路徑樣式", ...]}。
#   when:相對於契約根目錄、正斜線、`*` 萬用字元(-like,不分大小寫)。沒有 when 的條目永遠要跑。
# -Changed:本次變更的檔案(絕對或相對皆可;單一字串內可用逗號或分號分隔)。
#   沒給或空清單 → 全跑;有給 → 只跑「無 when」或「任一變更路徑符合任一 when」的條目,其餘印「略過(範圍外)」。
#   保險:變更含契約檔或 quality-gate.ps1、或任一路徑在根目錄之外 → 全跑。
# 結束碼:全通過 0;任一條失敗 1;找不到契約檔 0(並標示「無品質契約」)。

[CmdletBinding()]
param(
  [string]$Root = (Get-Location).Path,
  [string[]]$Changed = @()
)

$ErrorActionPreference = 'Continue'

# 主控台若為 Big5(cp950),中文輸出會亂碼;強制輸出為 UTF-8。
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

function Find-Contract([string]$start) {
  $rp = Resolve-Path -LiteralPath $start -ErrorAction SilentlyContinue
  if (-not $rp) { return $null }
  $cur = Get-Item -LiteralPath $rp.Path
  if (-not $cur.PSIsContainer) { $cur = $cur.Directory }
  while ($cur) {
    $cand = Join-Path $cur.FullName '.claude\quality.json'
    if (Test-Path -LiteralPath $cand) { return $cand }
    $cur = $cur.Parent
  }
  return $null
}

# 「全部都跑」的計畫;why 是印給使用者看的原因,空字串表示不印。
function New-RunAllPlan([string]$why) {
  return [pscustomobject]@{ RunAll = $true; Paths = @(); Why = $why }
}

# 把變更清單正規化成「相對於根目錄的正斜線路徑」。
# 回傳物件:RunAll(bool,無清單或有任何路徑無法正規化/在根目錄外/是契約或本腳本 → true)、Paths(string[])、Why(全跑的原因)。
function ConvertTo-ChangedPlan([string[]]$raw, [string]$rootDir) {
  $items = @()
  foreach ($r in @($raw)) {
    if ($null -eq $r) { continue }
    foreach ($piece in ($r -split '[,;]')) {
      $t = $piece.Trim().Trim('"').Trim("'").Trim()
      if ($t -ne '') { $items += $t }
    }
  }
  if ($items.Count -eq 0) { return New-RunAllPlan '' }

  $rootFull = [System.IO.Path]::GetFullPath($rootDir).TrimEnd('\', '/')
  $paths = @()
  foreach ($it in $items) {
    try {
      $full = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($rootFull, ($it -replace '/', '\')))
    } catch {
      return New-RunAllPlan "路徑無法正規化:$it"
    }
    if (-not $full.StartsWith($rootFull + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
      return New-RunAllPlan "路徑在根目錄之外:$it"
    }
    $rel = $full.Substring($rootFull.Length + 1) -replace '\\', '/'
    if ($rel -ieq '.claude/quality.json' -or $rel -ieq 'scripts/quality-gate.ps1') {
      return New-RunAllPlan "變更含契約檔或關卡腳本:$rel"
    }
    $paths += $rel
  }
  return [pscustomobject]@{ RunAll = $false; Paths = $paths; Why = '' }
}

# 任一 when 樣式(反斜線視同正斜線)符合任一變更路徑 → true。
function Test-WhenMatch([string[]]$patterns, [string[]]$paths) {
  foreach ($pat in $patterns) {
    $slashPattern = $pat -replace '\\', '/'
    foreach ($cp in $paths) {
      if ($cp -like $slashPattern) { return $true }
    }
  }
  return $false
}

$contract = Find-Contract $Root
if (-not $contract) {
  Write-Output "品質關卡:本專案無品質契約(自 $Root 向上找不到 .claude\quality.json)"
  Write-Output '關卡結果:略過'
  exit 0
}

try {
  $cfg = Get-Content -LiteralPath $contract -Raw -Encoding UTF8 | ConvertFrom-Json
} catch {
  Write-Output "品質關卡:契約檔解析失敗 -> $contract"
  Write-Output "錯誤:$($_.Exception.Message)"
  Write-Output '關卡結果:不通過'
  exit 1
}

$projRoot = Split-Path -Parent (Split-Path -Parent $contract)
Write-Output "品質關卡:契約檔 $contract"
Write-Output "專案根目錄:$projRoot"

$plan = ConvertTo-ChangedPlan $Changed $projRoot
if ($plan.RunAll) {
  if ($plan.Why) { Write-Output "變更範圍:$($plan.Why) → 全部都跑" }
} else {
  Write-Output ("變更範圍:{0} 個檔案,只跑相關條目" -f $plan.Paths.Count)
}
Write-Output ''

$rows = @()
$fail = 0
$skipped = 0

foreach ($prop in $cfg.PSObject.Properties) {
  $name = $prop.Name
  $val  = $prop.Value
  $whenPatterns = @()
  if ($val -is [string]) {
    $cmd = $val
  } else {
    $cmd = [string]$val.command
    if ($null -ne $val.when) { $whenPatterns = @($val.when | ForEach-Object { [string]$_ }) }
  }
  if ([string]::IsNullOrWhiteSpace($cmd)) { continue }

  if (-not $plan.RunAll -and $whenPatterns.Count -gt 0 -and -not (Test-WhenMatch $whenPatterns $plan.Paths)) {
    Write-Output "略過(範圍外):$name"
    Write-Output ''
    $skipped++
    continue
  }

  Write-Output "--- 檢查項:$name"
  Write-Output "--- 指令  :$cmd"

  $exe  = ($cmd -split '\s+')[0]
  $out  = ''
  $code = 0
  $sw   = [System.Diagnostics.Stopwatch]::StartNew()

  if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) {
    $code = 127
    $out  = "找不到指令:$exe"
  } else {
    Push-Location -LiteralPath $projRoot
    try {
      $global:LASTEXITCODE = 0
      $out  = (Invoke-Expression $cmd 2>&1 | Out-String)
      $code = if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } else { 0 }
    } catch {
      $out  = $_.Exception.Message
      $code = 127
    } finally {
      Pop-Location
    }
  }
  $sw.Stop()
  $secs = $sw.Elapsed.TotalSeconds.ToString('0.0', [System.Globalization.CultureInfo]::InvariantCulture)

  $tail = ($out -split "`r?`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 8) -join "`n"
  if ($tail) { Write-Output $tail }
  Write-Output "--- 回傳碼:$code"
  Write-Output "--- 耗時  :$secs 秒"
  Write-Output ''

  if ($code -ne 0) { $fail++ }
  $rows += [pscustomobject]@{
    檢查項 = $name
    指令   = $cmd
    回傳碼 = $code
    判定   = $(if ($code -eq 0) { '通過' } else { '不通過' })
    秒數   = $secs
  }
}

if ($rows.Count -eq 0) {
  if ($skipped -gt 0) {
    Write-Output '品質關卡:變更範圍內沒有需要跑的檢查項'
    Write-Output ("範圍外略過:{0} 條" -f $skipped)
  } else {
    Write-Output '品質關卡:契約檔存在但沒有任何有效檢查項'
  }
  Write-Output '關卡結果:略過'
  exit 0
}

Write-Output '=== 品質關卡總表 ==='
foreach ($r in $rows) {
  Write-Output ("{0} | 回傳碼 {1} | {2} | {3} 秒 | {4}" -f $r.檢查項, $r.回傳碼, $r.判定, $r.秒數, $r.指令)
}
Write-Output ''

if ($skipped -gt 0) { Write-Output ("範圍外略過:{0} 條" -f $skipped) }
if ($fail -eq 0) {
  Write-Output ("關卡結果:通過({0}/{0})" -f $rows.Count)
  exit 0
} else {
  Write-Output ("關卡結果:不通過({0}/{1} 通過)" -f ($rows.Count - $fail), $rows.Count)
  exit 1
}
