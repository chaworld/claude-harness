#Requires -Version 7
# test-quality-gate.ps1 — 測 quality-gate.ps1 的 -Changed 範圍篩選(when 欄位)
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\tests\test-quality-gate.ps1 [-GatePath <quality-gate.ps1 路徑>]
# 全程在暫存根目錄建假的 .claude\quality.json(假指令只有 exit 0 / exit 3),不碰真實契約檔,不寫任何正本。
param([string]$GatePath = 'C:\Users\USER\.claude\scripts\quality-gate.ps1')

$utf8 = New-Object System.Text.UTF8Encoding($false)
$work = Join-Path ([IO.Path]::GetTempPath()) ('qg-test-' + [guid]::NewGuid().ToString('N'))
$okCmd = 'pwsh -NoProfile -Command "exit 0"'
$ngCmd = 'pwsh -NoProfile -Command "exit 3"'

function New-FakeRoot([string]$Name, [hashtable]$Contract) {
  $dir = Join-Path $work $Name
  New-Item -ItemType Directory -Path (Join-Path $dir '.claude') -Force | Out-Null
  $json = $Contract | ConvertTo-Json -Depth 6
  [IO.File]::WriteAllText((Join-Path $dir '.claude\quality.json'), $json, $utf8)
  return $dir
}

# 回傳 Code/Stdout;-Changed 的值以單一參數傳入(null = 不帶 -Changed)。
function Invoke-Gate([string]$RootDir, $ChangedValue) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'pwsh'
  foreach ($a in @('-NoProfile', '-File', $GatePath, '-Root', $RootDir)) { $psi.ArgumentList.Add($a) }
  if ($null -ne $ChangedValue) { $psi.ArgumentList.Add('-Changed'); $psi.ArgumentList.Add([string]$ChangedValue) }
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = $utf8
  $psi.StandardErrorEncoding = $utf8
  $psi.UseShellExecute = $false
  $proc = [System.Diagnostics.Process]::Start($psi)
  try {
    $so = $proc.StandardOutput.ReadToEndAsync()
    $se = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(120000)) { return [pscustomobject]@{ Code = -1; Stdout = 'timeout'; Ran = @(); Skipped = @() } }
    $text = $so.Result
    $ran = @([regex]::Matches($text, '(?m)^--- 檢查項:(.+?)\s*$') | ForEach-Object { $_.Groups[1].Value })
    $skip = @([regex]::Matches($text, '(?m)^略過\(範圍外\):(.+?)\s*$') | ForEach-Object { $_.Groups[1].Value })
    return [pscustomobject]@{ Code = $proc.ExitCode; Stdout = $text; Ran = $ran; Skipped = $skip }
  } finally {
    if (-not $proc.HasExited) { try { $proc.Kill($true) } catch { } }
    $proc.Dispose()
  }
}

$pass = 0; $fail = 0
function Test-Case([string]$Name, [string]$Expect, [string]$Actual, [bool]$Ok) {
  Write-Output ("{0} | expect={1} | actual={2} | {3}" -f $Name, $Expect, $Actual, $(if ($Ok) { 'PASS' } else { 'FAIL' }))
  if ($Ok) { $script:pass++ } else { $script:fail++ }
}
function Test-RanSet([string]$Name, $Result, [string[]]$ExpectRan, [string[]]$ExpectSkipped, [int]$ExpectCode = 0) {
  $ranS = (($Result.Ran | Sort-Object) -join ',')
  $skS = (($Result.Skipped | Sort-Object) -join ',')
  $eR = (($ExpectRan | Sort-Object) -join ',')
  $eS = (($ExpectSkipped | Sort-Object) -join ',')
  $ok = ($ranS -eq $eR) -and ($skS -eq $eS) -and ($Result.Code -eq $ExpectCode)
  Test-Case $Name "ran=[$eR] skipped=[$eS] code=$ExpectCode" "ran=[$ranS] skipped=[$skS] code=$($Result.Code)" $ok
}

try {
  if (-not (Test-Path -LiteralPath $GatePath)) { Write-Output "FAIL | 找不到 $GatePath"; exit 1 }
  New-Item -ItemType Directory -Path $work -Force | Out-Null

  # 夾具 A:legacy 字串(無 when)、物件但無 when、三條有 when
  $rootA = New-FakeRoot 'rootA' ([ordered]@{
    'legacy'   = $okCmd
    'nowhen'   = @{ command = $okCmd }
    'hitA'     = @{ command = $okCmd; when = @('scripts/a.ps1') }
    'hitB'     = @{ command = $okCmd; when = @('docs/*.md', 'zzz/none') }
    'miss'     = @{ command = $okCmd; when = @('other/x.txt') }
  })
  $all = @('legacy', 'nowhen', 'hitA', 'hitB', 'miss')
  $alwaysRun = @('legacy', 'nowhen')

  $r = Invoke-Gate $rootA $null
  Test-RanSet '1 不給 -Changed 全跑' $r $all @()
  Test-Case '1b 通過摘要與耗時行' '關卡結果:通過(5/5) 且有耗時' ($r.Stdout -split "`r?`n" | Where-Object { $_ -like '關卡結果*' } | Select-Object -First 1) (($r.Stdout -match '關卡結果:通過\(5/5\)') -and ($r.Stdout -match '--- 耗時  :\d+\.\d 秒') -and ($r.Stdout -notmatch '範圍外略過'))

  $r = Invoke-Gate $rootA 'scripts/a.ps1'
  Test-RanSet '2 -Changed 命中 → 跑(其餘略過)' $r ($alwaysRun + 'hitA') @('hitB', 'miss')

  $r = Invoke-Gate $rootA 'unrelated/file.txt'
  Test-RanSet '3 -Changed 沒命中 → 略過且 exit 0;無 when 的仍跑(含 4)' $r $alwaysRun @('hitA', 'hitB', 'miss')
  Test-Case '3b 摘要' '範圍外略過:3 條 且 通過(2/2)' ($r.Stdout -split "`r?`n" | Where-Object { $_ -like '範圍外略過*' } | Select-Object -First 1) (($r.Stdout -match '範圍外略過:3 條') -and ($r.Stdout -match '關卡結果:通過\(2/2\)'))

  $r = Invoke-Gate $rootA '.claude/quality.json'
  Test-RanSet '5 變更含契約檔 → 全跑' $r $all @()
  $r = Invoke-Gate $rootA 'scripts/quality-gate.ps1'
  Test-RanSet '5b 變更含 quality-gate.ps1 → 全跑' $r $all @()

  $outside = Join-Path ([IO.Path]::GetTempPath()) 'qg-outside-file.txt'
  $r = Invoke-Gate $rootA $outside
  Test-RanSet '6 絕對路徑在根目錄之外 → 全跑' $r $all @()
  $r = Invoke-Gate $rootA '..\escape.txt'
  Test-RanSet '6b 相對路徑跳出根目錄 → 全跑' $r $all @()
  $r = Invoke-Gate $rootA 'scripts/a.ps1,..\escape.txt'
  Test-RanSet '6c 清單中任一在根目錄外 → 全跑' $r $all @()

  $r = Invoke-Gate $rootA ''
  Test-RanSet '7 空字串清單 → 全跑' $r $all @()
  $r = Invoke-Gate $rootA ' ; , '
  Test-RanSet '7b 只有分隔符 → 全跑' $r $all @()

  $r = Invoke-Gate $rootA 'scripts/a.ps1,docs/readme.md'
  Test-RanSet '8 逗號分隔字串 → 兩條命中' $r ($alwaysRun + 'hitA' + 'hitB') @('miss')
  $r = Invoke-Gate $rootA 'other/x.txt; unrelated.txt'
  Test-RanSet '8b 分號分隔字串' $r ($alwaysRun + 'miss') @('hitA', 'hitB')

  $r = Invoke-Gate $rootA 'SCRIPTS\A.PS1'
  Test-RanSet '9 反斜線與大小寫差異 → 命中' $r ($alwaysRun + 'hitA') @('hitB', 'miss')
  $r = Invoke-Gate $rootA (Join-Path $rootA 'Docs\Sub\Note.MD')
  Test-RanSet '9b 絕對路徑(含萬用字元跨目錄、大小寫)→ 命中' $r ($alwaysRun + 'hitB') @('hitA', 'miss')

  # 夾具 B:失敗條目
  $rootB = New-FakeRoot 'rootB' ([ordered]@{
    'ok'    = $okCmd
    'failA' = @{ command = $ngCmd; when = @('scripts/f.ps1') }
    'failB' = @{ command = $ngCmd; when = @('scripts/g.ps1') }
  })
  $r = Invoke-Gate $rootB 'scripts/f.ps1'
  Test-RanSet '10 有條目失敗 → exit 1,略過的失敗條目不影響' $r @('ok', 'failA') @('failB') 1
  Test-Case '10b 失敗摘要分母=實際有跑' '不通過(1/2 通過)' ($r.Stdout -split "`r?`n" | Where-Object { $_ -like '關卡結果*' } | Select-Object -First 1) ($r.Stdout -match '關卡結果:不通過\(1/2 通過\)')
  $r = Invoke-Gate $rootB 'unrelated.txt'
  Test-RanSet '10c 失敗條目全被略過 → exit 0' $r @('ok') @('failA', 'failB') 0
  $r = Invoke-Gate $rootB $null
  Test-RanSet '10d 不給 -Changed → 全跑、exit 1' $r @('ok', 'failA', 'failB') @() 1

  # 夾具 C:全部有 when 且都不命中
  $rootC = New-FakeRoot 'rootC' ([ordered]@{ 'only' = @{ command = $okCmd; when = @('x/y') } })
  $r = Invoke-Gate $rootC 'q.txt'
  Test-Case '11 範圍內沒有條目 → 略過、exit 0' '關卡結果:略過 code=0' ("code=$($r.Code)") (($r.Code -eq 0) -and ($r.Stdout -match '關卡結果:略過'))
} finally {
  if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $pass, $fail)
if ($fail -gt 0) { exit 1 }
exit 0
