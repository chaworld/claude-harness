# test-check-lessons-ids.ps1 — check-lessons-ids.ps1 的測試
# 用法:pwsh -NoProfile -File test-check-lessons-ids.ps1 [-RealLessons <41-lessons.md>] [-RealArchive <41-lessons-archive.md>]
# 全綠 exit 0、有 FAIL exit 1。夾具案例(C1–C15)只用暫存檔,結束時刪除;R1、R3 讀現行 41-lessons.md(R3 只改暫存副本),不寫真實檔。
# 斷言只比對 ASCII(鍵名、RESULT、NEW/KNOWN),不受主控台碼頁影響。
param(
  [string]$RealLessons = 'C:\Users\USER\.claude\harness\41-lessons.md',
  [string]$RealArchive = 'C:\Users\USER\.claude\harness\41-lessons-archive.md'
)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)   # 測試名稱含中文;不依賴主控台碼頁(此機器 cp950,見 41-lessons L173)
$here = $PSScriptRoot
$checker = Join-Path $here '..\check-lessons-ids.ps1'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('cli-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0

function Write-Fixture([string]$Name, [string[]]$Lines) {
  $p = Join-Path $tmp $Name
  [IO.File]::WriteAllText($p, (($Lines -join "`n") + "`n"), $utf8)
  return $p
}
function Get-Body([string]$Tag) { return @("- 任務:$Tag", '- 症狀:x', '- 根因:x', '- 規則缺口:x', '- 教訓:x', '- 證據:x') }
function Invoke-Checker([string[]]$CheckerArgs) {
  $text = (& pwsh -NoProfile -File $checker @CheckerArgs | Out-String)
  return [pscustomobject]@{ Code = $LASTEXITCODE; Out = $text }
}
function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}

try {
  $arch = Write-Fixture 'archive.md' (@('## L1 | 2026-01-01 | archived') + (Get-Body 'a'))
  $clean = @('# header', '## L2 | 2026-01-02 | two') + (Get-Body 'b') + @('', '## L3 | 2026-01-03 | three') + (Get-Body 'c')

  # C1 乾淨 → 0
  $f = Write-Fixture 'clean.md' $clean
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch)
  Assert-That 'C1 乾淨檔 exit 0' ($r.Code -eq 0 -and $r.Out -match 'RESULT: OK') $r.Out

  # C2 重號(反例:追加一條撞號的標題)
  $f = Write-Fixture 'dup.md' ($clean + @('', '## L3 | 2026-01-04 | three again') + (Get-Body 'd'))
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch)
  Assert-That 'C2 追加撞號標題 → exit 1 + DUP:3x2' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+DUP:3x2') $r.Out

  # C3 重號跨檔(本體撞封存檔的號)
  $f = Write-Fixture 'dup-arch.md' ($clean + @('', '## L1 | 2026-01-05 | collides with archive') + (Get-Body 'e'))
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch)
  Assert-That 'C3 撞封存檔的號 → DUP:1x2' ($r.Code -eq 1 -and $r.Out -match 'DUP:1x2') $r.Out

  # C4 標題黏在上一行尾(L175 型)
  $lines = $clean + @('', '## L4 | 2026-01-06 | four') + (Get-Body 'f')
  $lines[-1] = $lines[-1] + '## L5 | 2026-01-06 | glued heading'
  $f = Write-Fixture 'glued.md' ($lines + (Get-Body 'g'))
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch)
  Assert-That 'C4 黏行標題 → GLUED:5' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+GLUED:5') $r.Out
  Assert-That 'C4b 黏行標題不被當成上一條的重複內文(沒有 MULTITASK)' ($r.Out -notmatch 'MULTITASK') $r.Out

  # C5 空殼標題 + 內文被擠到下一條(L69/L70 型)
  $f = Write-Fixture 'orphan.md' (@('## L6 | 2026-01-07 | empty shell', '', '## L7 | 2026-01-07 | seven') + (Get-Body 'h') + (Get-Body 'i'))
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch)
  Assert-That 'C5 空殼標題 → EMPTY:6' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+EMPTY:6') $r.Out
  Assert-That 'C5b 內文被擠到下一條 → MULTITASK:7x2' ($r.Out -match 'NEW\s+MULTITASK:7x2') $r.Out

  # C6 Baseline:已知重號只回報不失敗;出現第三份才失敗
  $bl = Write-Fixture 'bl.txt' @('# known', 'DUP:3x2')
  $f = Write-Fixture 'dup-known.md' ($clean + @('', '## L3 | 2026-01-04 | three again') + (Get-Body 'd'))
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch, '-Baseline', $bl)
  Assert-That 'C6 Baseline 內的重號 → exit 0 + KNOWN' ($r.Code -eq 0 -and $r.Out -match 'KNOWN\s+DUP:3x2') $r.Out
  $f = Write-Fixture 'dup-third.md' ($clean + @('', '## L3 | 2026-01-04 | again') + (Get-Body 'd') + @('', '## L3 | 2026-01-05 | third') + (Get-Body 'e'))
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch, '-Baseline', $bl)
  Assert-That 'C6b 已知重號冒出第三份 → exit 1(DUP:3x3 不在 Baseline)' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+DUP:3x3') $r.Out

  # C7 Baseline 過期提醒
  $f = Write-Fixture 'clean2.md' $clean
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch, '-Baseline', $bl)
  Assert-That 'C7 Baseline 內已不再違規 → exit 0 + STALE' ($r.Code -eq 0 -and $r.Out -match 'STALE\s+DUP:3x2') $r.Out

  # C8 -Next
  $r = Invoke-Checker @('-Lessons', $f, '-Archive', $arch, '-Next')
  Assert-That 'C8 -Next 印最大號+1(夾具最大 L3 → L4)' ($r.Code -eq 0 -and $r.Out.Trim() -eq 'L4') $r.Out

  # C9 檔案錯誤 → 2
  $r = Invoke-Checker @('-Lessons', (Join-Path $tmp 'nope.md'), '-Archive', $arch)
  Assert-That 'C9 檔案不存在 → exit 2' ($r.Code -eq 2) $r.Out

  # C10–C15 防再犯欄位(-PreventFrom 3:L2 不檢查、L3 起檢查;相對路徑以 -Root 解析)
  New-Item -ItemType Directory -Path (Join-Path $tmp 'scripts') -Force | Out-Null
  [IO.File]::WriteAllText((Join-Path $tmp 'scripts\guard.py'), "x`n", $utf8)
  function Get-PreventCase([string]$Line) {
    return @('# header', '## L2 | 2026-01-02 | two') + (Get-Body 'b') + @('', '## L3 | 2026-01-03 | three') + (Get-Body 'c') + @($Line)
  }
  $prevArgs = @('-Archive', $arch, '-PreventFrom', '3', '-Root', $tmp)
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p10.md' (Get-PreventCase ''))) + $prevArgs)
  Assert-That 'C10 缺防再犯行 → NOPREVENT:3,L2 小於起點不檢查' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+NOPREVENT:3' -and $r.Out -notmatch 'NOPREVENT:2') $r.Out
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p11.md' (Get-PreventCase '- 防再犯:`scripts\nope.py`'))) + $prevArgs)
  Assert-That 'C11 路徑不存在 → NOPREVENT:3' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+NOPREVENT:3') $r.Out
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p12.md' (Get-PreventCase '- 防再犯:`scripts\guard.py:12`(第 12 行的檢查)'))) + $prevArgs)
  Assert-That 'C12 相對路徑存在(帶行號)→ exit 0' ($r.Code -eq 0 -and $r.Out -match 'RESULT: OK') $r.Out
  $abs = (Join-Path $tmp 'scripts\guard.py').Replace('\', '/')
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p12b.md' (Get-PreventCase ('- 防再犯:`' + $abs + '`')))) + $prevArgs)
  Assert-That 'C12b 絕對路徑(正斜線)存在 → exit 0' ($r.Code -eq 0) $r.Out
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p13.md' (Get-PreventCase '- 防再犯:不做成檢查:只發生在一次性的外部服務設定,沒有可重複判定的訊號'))) + $prevArgs)
  Assert-That 'C13 不做成檢查+理由 → exit 0' ($r.Code -eq 0) $r.Out
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p14.md' (Get-PreventCase '- 防再犯:不做成檢查:懶得做'))) + $prevArgs)
  Assert-That 'C14 理由少於 8 個字 → NOPREVENT:3' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+NOPREVENT:3') $r.Out
  $r = Invoke-Checker (@('-Lessons', (Write-Fixture 'p15.md' (Get-PreventCase '- 防再犯:之後再補檢查'))) + $prevArgs)
  Assert-That 'C15 沒有路徑也沒寫不做成檢查 → NOPREVENT:3' ($r.Code -eq 1 -and $r.Out -match 'NEW\s+NOPREVENT:3') $r.Out
  $r = Invoke-Checker @('-Lessons', (Write-Fixture 'p15b.md' (Get-PreventCase '')), '-Archive', $arch)
  Assert-That 'C15b 預設起點(上線當天的下一號)以下的舊條目不檢查' ($r.Code -eq 0) $r.Out

  # R1、R3 真實檔案(唯讀)
  if (Test-Path -LiteralPath $RealLessons) {
    $r = Invoke-Checker @('-Lessons', $RealLessons, '-Archive', $RealArchive)
    Assert-That 'R1 現行 41-lessons.md → exit 0 且 RESULT: OK(部署後的乾淨狀態)' ($r.Code -eq 0 -and $r.Out -match 'RESULT: OK') $r.Out
    # R3 真實反例:在現行檔副本尾端追加撞「目前最大號」的標題(模擬「沿用舊號」);-Next 印的是最大號+1,減 1 就是目前最大號
    $r = Invoke-Checker @('-Lessons', $RealLessons, '-Archive', $RealArchive, '-Next')
    if ($r.Code -eq 0 -and $r.Out.Trim() -match '^L(\d+)$') {
      $max = [int]$Matches[1] - 1
      $copy = Join-Path $tmp 'real-plus-dup.md'
      $realText = [IO.File]::ReadAllText($RealLessons, $utf8)
      $dupBody = (Get-Body 'z') + @('- 防再犯:不做成檢查:這是測試用的撞號反例條目')
      [IO.File]::WriteAllText($copy, $realText + "`n## L$max | 2026-11-02 | 反例:沿用已存在的號碼`n" + ($dupBody -join "`n") + "`n", $utf8)
      $r = Invoke-Checker @('-Lessons', $copy, '-Archive', $RealArchive)
      Assert-That "R3 現行檔副本追加 L$max 撞號 → exit 1 且只有 DUP:${max}x2 是 NEW" ($r.Code -eq 1 -and $r.Out -match "NEW\s+DUP:${max}x2" -and (([regex]::Matches($r.Out, '(?m)^NEW ')).Count -eq 1)) $r.Out
    }
    else {
      Assert-That 'R3 取得目前最大號(-Next 應印 L<n> 且 exit 0)' $false $r.Out
    }
  }
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output "SUMMARY: pass=$($script:pass) fail=$($script:fail)"
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
