# test-distill-lessons.ps1 -- distill-lessons.ps1 的測試
# 用法:pwsh -NoProfile -File test-distill-lessons.ps1   全綠 exit 0、有 FAIL exit 1。
# 夾具一律建在系統暫存目錄的隨機子資料夾,結束時刪除;不碰 harness 底下的正本。
# 斷言以 ASCII 內容(編號、exit code、雜湊)為主,不受主控台碼頁影響。
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$here = $PSScriptRoot
$tool = Join-Path $here '..\distill-lessons.ps1'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('dl-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0

function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}
function New-EntryText([int]$Id, [string]$Date, [string]$Eol, [string]$Mark = 'x') {
  $l = @("## L$Id | $Date | title $Id", "- 任務:t$Id $Mark", '- 症狀:s', '- 根因:r', '- 規則缺口:g', '- 教訓:l', '- 證據:e', '')
  return (($l -join $Eol) + $Eol)
}
function New-Scene([string]$Name, [string]$LEol, [string]$AEol, [object[]]$Entries) {
  # $Entries: @(@(id,'date'),...);回傳 hashtable(Dir, L, A, Bak)
  $d = Join-Path $tmp $Name
  New-Item -ItemType Directory -Path $d | Out-Null
  $sb = New-Object System.Text.StringBuilder
  [void]$sb.Append("# 41 header$LEol${LEol}> note line$LEol$LEol")
  [void]$sb.Append("## 已封存條目索引(env)$LEol${LEol}- idx a$LEol$LEol")
  [void]$sb.Append("## 已蒸餾條目索引(rules)$LEol${LEol}- idx b$LEol$LEol")
  [void]$sb.Append("## 重號改號對照(2026-11-02)$LEol${LEol}- map c$LEol$LEol")
  foreach ($e in $Entries) { [void]$sb.Append((New-EntryText $e[0] $e[1] $LEol)) }
  $L = Join-Path $d '41-lessons.md'; $A = Join-Path $d '41-lessons-archive.md'
  [IO.File]::WriteAllBytes($L, $utf8.GetBytes($sb.ToString()))
  $arch = "# 41-archive$AEol$AEol" + (New-EntryText 1 '2026-01-01' $AEol 'arch')
  [IO.File]::WriteAllBytes($A, $utf8.GetBytes($arch))
  return @{ Dir = $d; L = $L; A = $A; Bak = (Join-Path $d 'bak'); BakN = 0 }
}
function Invoke-Tool($Scene, [string[]]$Extra, [switch]$NoBackup) {
  $a = @('-NoProfile', '-File', $tool, '-Lessons', $Scene.L, '-Archive', $Scene.A) + $Extra
  if (-not $NoBackup -and ($Extra -notcontains '-BackupDir')) { $Scene.BakN = $Scene.BakN + 1; $a += @('-BackupDir', ($Scene.Bak + $Scene.BakN)) }
  $out = (& pwsh @a 2>&1 | Out-String)
  return [pscustomobject]@{ Code = $LASTEXITCODE; Out = $out }
}
function Get-Hash([string]$P) { return (Get-FileHash -LiteralPath $P -Algorithm SHA256).Hash }
function Get-Ids([string]$P) { return @([regex]::Matches([IO.File]::ReadAllText($P, $utf8), '(?m)^## L(\d+) \| ') | ForEach-Object { [int]$_.Groups[1].Value }) }
function Get-Bytes([string]$P) { return [Text.Encoding]::Latin1.GetString([IO.File]::ReadAllBytes($P)) }
function Get-Both($S) { return (Get-Hash $S.L) + (Get-Hash $S.A) }

try {
  $base = @(@(10, '2026-10-01'), @(11, '2026-11-10'), @(12, '2026-11-16'))

  # T1 基本搬移:日期切分
  $s = New-Scene 't1' "`n" "`n" $base
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $bi = Get-Ids $s.L; $ai = Get-Ids $s.A
  Assert-That 'T1 日期切分:exit 0、本體留 L11 L12、封存檔有 L1 L10' ($r.Code -eq 0 -and ($bi -join ',') -eq '11,12' -and ($ai -join ',') -eq '1,10') "$($r.Code) $($bi -join ',') | $($ai -join ',') $($r.Out)"
  Assert-That 'T1b 摘要有搬走/留下條數' ($r.Out -match '搬走 1 條' -and $r.Out -match '留下 2 條') $r.Out
  Assert-That 'T1c 備份兩檔都存在' ((Test-Path (Join-Path ($s.Bak + '1') '41-lessons.md')) -and (Test-Path (Join-Path ($s.Bak + '1') '41-lessons-archive.md')))

  # T2 -AlsoMoveIds
  $s = New-Scene 't2' "`n" "`n" $base
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09', '-AlsoMoveIds', '11')
  Assert-That 'T2 AlsoMoveIds 11:本體只剩 L12' ($r.Code -eq 0 -and ((Get-Ids $s.L) -join ',') -eq '12' -and ((Get-Ids $s.A) -join ',') -eq '1,10,11') $r.Out
  $s = New-Scene 't2b' "`n" "`n" $base
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09', '-AlsoMoveIds', '11,12')
  Assert-That 'T2b AlsoMoveIds 逗號清單(pwsh -File 傳字串)11,12 全搬' ($r.Code -eq 0 -and (Get-Ids $s.L).Count -eq 0 -and ((Get-Ids $s.A) -join ',') -eq '1,10,11,12') $r.Out

  # T3 非條目段搬走
  $s = New-Scene 't3' "`r`n" "`n" $base
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $body = [IO.File]::ReadAllText($s.L, $utf8); $arch = [IO.File]::ReadAllText($s.A, $utf8)
  $titles = @('已封存條目索引', '已蒸餾條目索引', '重號改號對照')
  $okBody = $true; $okArch = $true
  foreach ($t in $titles) {
    if ($body -match ('(?m)^#+ ' + [regex]::Escape($t))) { $okBody = $false }
    if ($arch -notmatch ('(?m)^### ' + [regex]::Escape($t))) { $okArch = $false }
  }
  Assert-That 'T3 本體不再含三個非條目段標題' ($r.Code -eq 0 -and $okBody) $body
  Assert-That 'T3b 封存檔有三段(### 開頭)且內文 idx a/b/c 保留' ($okArch -and $arch.Contains('- idx a') -and $arch.Contains('- idx b') -and $arch.Contains('- map c'))
  Assert-That 'T3c 本體有指標段且保留檔頭' ($body.Contains('蒸餾指標') -and $body.Contains('# 41 header') -and $body.Contains('41-lessons*.md'))
  Assert-That 'T3d 批次標記是 HTML 註解、不以 ## 開頭' ($arch -match '(?m)^<!-- \d{4}-\d{2}-\d{2} 蒸餾批次:自本體搬入 1 條 -->')

  # T4 逐位元組保留(CRLF 本體 + LF 封存;全 LF;全 CRLF)
  foreach ($cfg in @(@('t4crlf', "`r`n", "`n"), @('t4lf', "`n", "`n"), @('t4allcrlf', "`r`n", "`r`n"))) {
    $s = New-Scene $cfg[0] $cfg[1] $cfg[2] $base
    $before = Get-Bytes $s.L
    $e10 = [regex]::Match($before, '(?ms)^## L10 \| .*?(?=^## L11 \| )').Value
    $e11 = [regex]::Match($before, '(?ms)^## L11 \| .*?(?=^## L12 \| )').Value
    $e12 = [regex]::Match($before, '(?ms)^## L12 \| .*\z').Value
    $r = Invoke-Tool $s @('-KeepSince', '2026-11-11')
    $archB = Get-Bytes $s.A; $bodyB = Get-Bytes $s.L
    $n10 = $e10.Replace("`r`n", "`n"); $n11 = $e11.Replace("`r`n", "`n")   # 搬進封存檔會轉成封存檔的換行,故以換行正規化後比對
    $archNorm = $archB.Replace("`r`n", "`n")
    $crInArch = [regex]::Matches($archB, "`r`n").Count
    $expectCr = if ($cfg[2] -eq "`r`n") { $true } else { $false }
    Assert-That "T4 $($cfg[0]) 搬走條目(換行正規化後)原文在封存檔" ($r.Code -eq 0 -and $e10.Length -gt 50 -and $e11.Length -gt 50 -and $archNorm.Contains($n10) -and $archNorm.Contains($n11)) $r.Out
    Assert-That "T4 $($cfg[0]) 封存檔換行維持自己的慣例(CRLF 數=$crInArch)" ((($crInArch -gt 0) -eq $expectCr) -and ($expectCr -or $crInArch -eq 0) -and ((-not $expectCr) -or [regex]::Matches($archB, "(?<!`r)`n").Count -eq 0))
    Assert-That "T4 $($cfg[0]) 留下條目原文逐位元組在本體" ($e12.Length -gt 50 -and $bodyB.Contains($e12))
  }

  # T5 冪等
  $s = New-Scene 't5' "`r`n" "`n" $base
  [void](Invoke-Tool $s @('-KeepSince', '2026-11-09'))
  $h1 = Get-Both $s
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $markers = [regex]::Matches([IO.File]::ReadAllText($s.A, $utf8), '蒸餾批次').Count
  Assert-That 'T5 再跑一次:exit 0、搬 0 條、雜湊不變、只有 1 個批次標記' ($r.Code -eq 0 -and $r.Out -match '搬走 0 條' -and $h1 -eq (Get-Both $s) -and $markers -eq 1) "$($r.Code) $markers $($r.Out)"

  # T6 -WhatIf 不寫檔
  $s = New-Scene 't6' "`r`n" "`n" $base
  $h1 = Get-Both $s
  $r = (& pwsh -NoProfile -File $tool -Lessons $s.L -Archive $s.A -KeepSince 2026-11-09 -WhatIf | Out-String)
  $code = $LASTEXITCODE
  Assert-That 'T6 -WhatIf(不給 BackupDir):exit 0、印計畫、雜湊不變、無暫存檔' ($code -eq 0 -and $r -match '搬走 1 條' -and $r -match '非條目段搬走 3 段' -and $h1 -eq (Get-Both $s) -and @(Get-ChildItem $s.Dir -Force -Filter '.distill-*').Count -eq 0) $r

  # T7 重號 → 中止
  $s = New-Scene 't7' "`n" "`n" ($base + @(, @(10, '2026-11-12')))
  $h1 = Get-Both $s
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  Assert-That 'T7 本體內重號 → exit 2、不寫檔、不建備份' ($r.Code -eq 2 -and $r.Out -match '重號' -and $h1 -eq (Get-Both $s) -and -not (Test-Path ($s.Bak + '1'))) $r.Out
  $s = New-Scene 't7b' "`n" "`n" ($base + @(, @(1, '2026-11-12')))
  $h1 = Get-Both $s
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  Assert-That 'T7b 本體與封存檔跨檔重號 → exit 2、不寫檔' ($r.Code -eq 2 -and $h1 -eq (Get-Both $s)) $r.Out

  # T8 標題日期壞掉 → 中止
  $k = 0
  foreach ($bad in @('2026-13-45', 'notadate')) {
    $k++
    $s = New-Scene "t8_$k" "`n" "`n" ($base + @(, @(13, $bad)))
    $h1 = Get-Both $s
    $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
    Assert-That "T8 標題日期壞($bad) → exit 2、不寫檔" ($r.Code -eq 2 -and $h1 -eq (Get-Both $s)) $r.Out
  }

  # T9 超過 MaxBodyLines → 失敗且兩檔還原
  $s = New-Scene 't9' "`n" "`n" $base
  $h1 = Get-Both $s
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09', '-MaxBodyLines', '5')
  Assert-That 'T9 搬完本體 > MaxBodyLines → exit 非 0、兩檔雜湊不變、無暫存檔' ($r.Code -ne 0 -and $h1 -eq (Get-Both $s) -and @(Get-ChildItem $s.Dir -Force -Filter '.distill-*').Count -eq 0) $r.Out

  # T10 備份目錄已有同名檔 → 中止
  $s = New-Scene 't10' "`n" "`n" $base
  $bk = Join-Path $s.Dir 'existing-bak'; New-Item -ItemType Directory $bk | Out-Null
  [IO.File]::WriteAllText((Join-Path $bk '41-lessons.md'), 'precious', $utf8)
  $h1 = Get-Both $s
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09', '-BackupDir', $bk)
  Assert-That 'T10 備份目錄已有同名檔 → exit 2、既有備份未被覆蓋、兩檔不變' ($r.Code -eq 2 -and [IO.File]::ReadAllText((Join-Path $bk '41-lessons.md')) -eq 'precious' -and $h1 -eq (Get-Both $s)) $r.Out
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09') -NoBackup
  Assert-That 'T10b 非 -WhatIf 沒給 BackupDir → exit 2、不寫檔' ($r.Code -eq 2 -and $h1 -eq (Get-Both $s)) $r.Out

  # T11 搬移後本體又被追加新條目 → 再跑只處理符合條件者
  $s = New-Scene 't11' "`r`n" "`n" $base
  [void](Invoke-Tool $s @('-KeepSince', '2026-11-09'))
  $add = (New-EntryText 20 '2026-11-12' "`r`n") + (New-EntryText 21 '2026-10-05' "`r`n") + (New-EntryText 22 '2026-11-16' "`r`n")
  $fs = [IO.File]::Open($s.L, [IO.FileMode]::Append); $b = $utf8.GetBytes($add); $fs.Write($b, 0, $b.Length); $fs.Dispose()
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $bodyT = [IO.File]::ReadAllText($s.L, $utf8); $archT = [IO.File]::ReadAllText($s.A, $utf8)
  Assert-That 'T11 追加 L20(新)L21(舊)L22(新):只搬 L21,不重複加指標、不重複搬非條目段' ($r.Code -eq 0 -and ((Get-Ids $s.L) -join ',') -eq '11,12,20,22' -and ((Get-Ids $s.A) -join ',') -eq '1,10,21' -and ([regex]::Matches($bodyT, '蒸餾指標').Count -eq 1) -and ([regex]::Matches($archT, '(?m)^### 已封存').Count -eq 1)) $r.Out
  Assert-That 'T11b 兩次批次標記共 2 個' ([regex]::Matches($archT, '蒸餾批次').Count -eq 2)

  # T12 -IndexBlock 內容出現在封存檔,且在批次標記之後、條目之前
  $s = New-Scene 't12' "`n" "`n" $base
  $ib = Join-Path $s.Dir 'index.md'
  [IO.File]::WriteAllText($ib, "| K1 群 | L10 | rule.md:1 | 已有條文 |`n", $utf8)
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09', '-IndexBlock', $ib)
  $arch = [IO.File]::ReadAllText($s.A, $utf8)
  $ix = $arch.IndexOf('| K1 群 | L10 | rule.md:1 | 已有條文 |'); $mk = $arch.IndexOf('蒸餾批次'); $e10 = $arch.IndexOf('## L10 |')
  Assert-That 'T12 IndexBlock 原文在批次標記之後、搬入條目之前' ($r.Code -eq 0 -and $mk -ge 0 -and $ix -gt $mk -and $e10 -gt $ix) "$mk $ix $e10"

  # T13 後檢:-Next 搬移前後相同
  $s = New-Scene 't13' "`r`n" "`n" $base
  $chk = Join-Path $here '..\check-lessons-ids.ps1'
  $n1 = (& pwsh -NoProfile -File $chk -Lessons $s.L -Archive $s.A -Next | Out-String).Trim()
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $n2 = (& pwsh -NoProfile -File $chk -Lessons $s.L -Archive $s.A -Next | Out-String).Trim()
  Assert-That "T13 -Next 前後相同($n1 -> $n2)且摘要有印" ($r.Code -eq 0 -and $n1 -eq 'L13' -and $n1 -eq $n2 -and $r.Out -match '-Next L13 -> L13') $r.Out

  # T14 BOM 保留
  $s = New-Scene 't14' "`n" "`n" $base
  $raw = [IO.File]::ReadAllBytes($s.L); [IO.File]::WriteAllBytes($s.L, ([byte[]](0xEF, 0xBB, 0xBF) + $raw))
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $nb = [IO.File]::ReadAllBytes($s.L)
  Assert-That 'T14 本體原有 BOM 搬移後仍在且只有一個' ($r.Code -eq 0 -and $nb[0] -eq 0xEF -and $nb[1] -eq 0xBB -and $nb[2] -eq 0xBF -and $nb[3] -ne 0xEF) $r.Out
  $ab = [IO.File]::ReadAllBytes($s.A)
  Assert-That 'T14b 封存檔本來無 BOM → 搬移後仍無 BOM' ($ab[0] -ne 0xEF)
  $s = New-Scene 't14c' "`n" "`n" $base
  $raw = [IO.File]::ReadAllBytes($s.A); [IO.File]::WriteAllBytes($s.A, ([byte[]](0xEF, 0xBB, 0xBF) + $raw))
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $ab = [IO.File]::ReadAllBytes($s.A); $nb = [IO.File]::ReadAllBytes($s.L)
  Assert-That 'T14c 封存檔原有 BOM → 搬移後仍在且只有一個;本體原本無 BOM 仍無' ($r.Code -eq 0 -and $ab[0] -eq 0xEF -and $ab[1] -eq 0xBB -and $ab[2] -eq 0xBF -and $ab[3] -ne 0xEF -and $nb[0] -ne 0xEF -and ((Get-Ids $s.A) -join ',') -eq '1,10') $r.Out

  # T15 後檢失敗(故障注入)→ 兩檔與執行前相同、exit 非 0、無暫存檔
  $s = New-Scene 't15' "`r`n" "`n" $base
  $h1 = Get-Both $s
  $env:DISTILL_LESSONS_TEST_FAULT = 'postcheck'
  try { $r = Invoke-Tool $s @('-KeepSince', '2026-11-09') } finally { Remove-Item Env:\DISTILL_LESSONS_TEST_FAULT -ErrorAction SilentlyContinue }
  Assert-That 'T15 後檢失敗 → exit 非 0、兩檔雜湊不變、無暫存檔' ($r.Code -ne 0 -and $r.Out -match '後檢失敗' -and $h1 -eq (Get-Both $s) -and @(Get-ChildItem $s.Dir -Force -Filter '.distill-*').Count -eq 0) $r.Out

  # T16 第二個檔替換失敗(故障注入)→ 第一個檔(本體)被還原
  $s = New-Scene 't16' "`r`n" "`n" $base
  $h1 = Get-Both $s
  $env:DISTILL_LESSONS_TEST_FAULT = 'replace2'
  try { $r = Invoke-Tool $s @('-KeepSince', '2026-11-09') } finally { Remove-Item Env:\DISTILL_LESSONS_TEST_FAULT -ErrorAction SilentlyContinue }
  Assert-That 'T16 第二檔替換失敗 → exit 非 0、本體已還原、封存檔未動、無暫存檔' ($r.Code -ne 0 -and $r.Out -match '已用備份還原本體' -and $h1 -eq (Get-Both $s) -and @(Get-ChildItem $s.Dir -Force -Filter '.distill-*').Count -eq 0) $r.Out

  # T17 目的檔換行混用 → 以多數者為準並警告
  $s = New-Scene 't17' "`n" "`n" $base
  $mixed = "# 41-archive`r`n`r`n" + (New-EntryText 1 '2026-01-01' "`r`n" 'a') + "tail lf line`n" + "more lf`n"   # CRLF 行數(9)多於 LF(2)
  [IO.File]::WriteAllBytes($s.A, $utf8.GetBytes($mixed))
  $r = Invoke-Tool $s @('-KeepSince', '2026-11-09')
  $archB = Get-Bytes $s.A
  Assert-That 'T17 封存檔混用:印警告、搬入內容用多數者(CRLF)' ($r.Code -eq 0 -and $r.Out -match '警告: 封存檔換行混用' -and $r.Out -match 'CRLF' -and [regex]::Match($archB, '(?ms)^## L10 \| .*?(?=\z)').Value -notmatch "(?<!`r)`n") $r.Out

  # T18 競態:處理期間別的 session 追加本體 → 兩檔都不動、追加的行還在
  $s = New-Scene 't18' "`r`n" "`n" $base
  $hA = Get-Hash $s.A
  $orig = [IO.File]::ReadAllText($s.L, $utf8)
  $env:DISTILL_LESSONS_TEST_FAULT = 'mutate'
  try { $r = Invoke-Tool $s @('-KeepSince', '2026-11-09') } finally { Remove-Item Env:\DISTILL_LESSONS_TEST_FAULT -ErrorAction SilentlyContinue }
  $bodyT = [IO.File]::ReadAllText($s.L, $utf8)
  Assert-That 'T18 競態(mutate):exit 1、提示重跑、被追加的行還在、本體其餘內容未動、封存檔未變、無暫存檔' ($r.Code -eq 1 -and $r.Out -match '請重跑' -and $bodyT.Contains('appended-by-other-session') -and $bodyT.StartsWith($orig) -and $hA -eq (Get-Hash $s.A) -and @(Get-ChildItem $s.Dir -Force -Filter '.distill-*').Count -eq 0) $r.Out

  # T19 還原時本體已被別人改過 → 不用備份蓋回,印備份位置
  $s = New-Scene 't19' "`r`n" "`n" $base
  $env:DISTILL_LESSONS_TEST_FAULT = 'replace2mutate'
  try { $r = Invoke-Tool $s @('-KeepSince', '2026-11-09') } finally { Remove-Item Env:\DISTILL_LESSONS_TEST_FAULT -ErrorAction SilentlyContinue }
  $bodyT = [IO.File]::ReadAllText($s.L, $utf8)
  Assert-That 'T19 還原前本體已被改:exit 1、不蓋回(追加的行還在)、印備份位置、備份存在、無暫存檔' ($r.Code -eq 1 -and $r.Out -match '請人工處理' -and $bodyT.Contains('appended-by-other-session') -and (Test-Path (Join-Path ($s.Bak + '1') '41-lessons.md')) -and @(Get-ChildItem $s.Dir -Force -Filter '.distill-*').Count -eq 0) $r.Out
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output "pass=$($script:pass) fail=$($script:fail)"
if ($script:fail -gt 0) { exit 1 }
exit 0
