# distill-lessons.ps1 -- 41-lessons 蒸餾:在套用當下依規則把舊條目原文搬到封存檔(不靠靜態草稿,本體可被別的 session 繼續追加)。
# 用法:pwsh -NoProfile -File distill-lessons.ps1 -KeepSince 2026-11-09 -BackupDir <dir> [-AlsoMoveIds 1,2] [-IndexBlock <md>] [-MaxBodyLines 300] [-WhatIf]
# 規則:日期 >= KeepSince 留在本體,其餘(加上 AlsoMoveIds)依編號遞增附加到封存檔尾端;本體的非條目 `## ` 段(索引/對照)原文搬到封存檔並把 `## ` 改 `### `。
# 實作:檔案以 Latin1 讀成字串(1 byte = 1 char),逐位元組保真;只在產生標記/指標時把 UTF-8 文字轉成同樣的 byte 字串。
# 換行:搬進封存檔的一切(條目/非條目段/標記/索引區塊)轉成封存檔的換行慣例(混用時以多數者為準並警告);本體留下的維持本體慣例。條目比對為換行正規化後相同。
# 警告:不指定 -Lessons/-Archive 就是動正本(harness\41-lessons*.md);正式套用必須給 -BackupDir;試跑請用副本或 -WhatIf。
# 競態:替換前會重算兩檔雜湊,與讀入時不同(別的 session 追加了)→ 兩檔都不動、exit 1、請重跑;還原時若本體已不是本腳本寫入的內容,不蓋回,改印備份位置。
# 測試專用:環境變數 DISTILL_LESSONS_TEST_FAULT=postcheck|replace2|mutate|replace2mutate 故障注入(只供 tests\test-distill-lessons.ps1 驗還原/競態路徑,正常執行不設)。
# exit:0 成功(含「沒有可搬的」)、1 後檢失敗/競態/還原(兩檔已還原或未動)、2 參數/解析錯誤(未寫檔)。
param(
  [string]$Lessons = 'C:\Users\USER\.claude\harness\41-lessons.md',
  [string]$Archive = 'C:\Users\USER\.claude\harness\41-lessons-archive.md',
  [Parameter(Mandatory = $true)][string]$KeepSince,
  [string[]]$AlsoMoveIds = @(),   # 宣告成 string[] 再轉 int:pwsh -File 傳 1,2,3 會被當成單一字串,int[] 綁不上
  [string]$IndexBlock = '',
  [string]$BackupDir = '',
  [int]$MaxBodyLines = 300,
  [switch]$WhatIf
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$script:Latin1 = [System.Text.Encoding]::Latin1
$script:Utf8 = New-Object System.Text.UTF8Encoding($false)
$script:Checker = Join-Path $PSScriptRoot 'check-lessons-ids.ps1'
$script:Utf8BomBytes = [string]([char]0xEF) + [char]0xBB + [char]0xBF

class AbortError : System.Exception { AbortError([string]$m) : base($m) {} }

function ConvertTo-ByteString([string]$Text) { return $script:Latin1.GetString($script:Utf8.GetBytes($Text)) }
function ConvertFrom-ByteString([string]$ByteString) { return $script:Utf8.GetString($script:Latin1.GetBytes($ByteString)) }
$script:MarkerPrefix = ConvertTo-ByteString '<!-- '
$script:MarkerKey = ConvertTo-ByteString '蒸餾批次'
function Get-TextHash([string]$ByteString) {
  $h = [System.Security.Cryptography.SHA256]::HashData($script:Latin1.GetBytes($ByteString))
  return [System.BitConverter]::ToString($h).Replace('-', '')
}
function Get-LineCount([string]$ByteString) {
  if ($ByteString.Length -eq 0) { return 0 }
  $n = [regex]::Matches($ByteString, "`n").Count
  if ($ByteString[$ByteString.Length - 1] -ne "`n") { $n++ }   # 檔尾沒換行時,最後一個不完整行也算一行
  return $n
}
function Get-EolInfo([string]$ByteString) {
  $crlf = [regex]::Matches($ByteString, "`r`n").Count
  $lf = [regex]::Matches($ByteString, "(?<!`r)`n").Count
  $eol = "`n"; if ($crlf -gt $lf) { $eol = "`r`n" }
  return [pscustomobject]@{ Eol = $eol; Crlf = $crlf; BareLf = $lf; Mixed = ($crlf -gt 0 -and $lf -gt 0) }
}
function Convert-Eol([string]$ByteString, [string]$Eol) { return ([regex]::Replace($ByteString, "\r?\n", $Eol)) }
function Add-EolIfMissing([string]$ByteString, [string]$Eol) {
  if ($ByteString.Length -eq 0 -or $ByteString.EndsWith("`n")) { return $ByteString }
  return $ByteString + $Eol
}
function Split-KeepEol([string]$ByteString) {
  $out = New-Object System.Collections.Generic.List[string]
  foreach ($m in [regex]::Matches($ByteString, "[^\n]*\n|[^\n]+$")) { $out.Add($m.Value) }
  return , $out
}
function Read-ByteString([string]$Path) {
  $s = $script:Latin1.GetString([System.IO.File]::ReadAllBytes($Path))
  $hash = Get-TextHash $s   # 讀入當下的整檔雜湊,替換前用來偵測別的 session 追加
  $leadingBom = ''
  if ($s.StartsWith($script:Utf8BomBytes)) { $leadingBom = $script:Utf8BomBytes; $s = $s.Substring(3) }
  return [pscustomobject]@{ Bom = $leadingBom; Text = $s; Hash = $hash }
}
function Get-EntryInfo([string]$Content, [string]$Where) {
  # 回傳 @{Id;Date} 或 $null(不是條目標題);長得像條目標題(## L<數字>)卻解析不出日期 → 中止
  if ($Content -notmatch '^## L\d') { return $null }
  $m = [regex]::Match($Content, '^## L(\d+) \| (\d{4}-\d{2}-\d{2}) \|')
  $d = [datetime]::MinValue
  if (-not $m.Success -or -not [datetime]::TryParseExact($m.Groups[2].Value, 'yyyy-MM-dd', [cultureinfo]::InvariantCulture, 'None', [ref]$d)) {
    throw [AbortError]::new("標題解析不出有效日期:$Where :: $Content")
  }
  return [pscustomobject]@{ Id = [int]$m.Groups[1].Value; Date = $m.Groups[2].Value }
}

# 本體:切成 Header / Entry / Section 三種區段(皆保留原始位元組)
function New-Segment([string]$Kind, [int]$Id, [string]$Date, [string]$Title) {
  return [pscustomobject]@{ Kind = $Kind; Id = $Id; Date = $Date; Title = $Title; Sb = (New-Object System.Text.StringBuilder) }
}
function Read-LessonsFile([string]$Path) {
  $f = Read-ByteString $Path
  $segs = New-Object System.Collections.Generic.List[object]
  $cur = $null; $n = 0
  foreach ($ln in (Split-KeepEol $f.Text)) {
    $n++
    $c = $ln.TrimEnd("`r", "`n")
    $e = Get-EntryInfo $c "${Path}:$n"
    $newSeg = $null
    if ($null -ne $e) { $newSeg = New-Segment 'Entry' $e.Id $e.Date $c }
    elseif ($c.StartsWith('## ')) { $newSeg = New-Segment 'Section' 0 '' $c }
    elseif ($null -eq $cur) { $newSeg = New-Segment 'Header' 0 '' '' }
    if ($null -ne $newSeg) { $cur = $newSeg; $segs.Add($cur) }
    [void]$cur.Sb.Append($ln)
  }
  foreach ($s in $segs) { $s | Add-Member -NotePropertyName Text -NotePropertyValue $s.Sb.ToString() }
  return [pscustomobject]@{ Bom = $f.Bom; Raw = $f.Text; Segs = $segs; Hash = $f.Hash }
}
# 封存檔:條目到下一個 `# `/`## ` 標題或批次標記為止
function Read-ArchiveFile([string]$Path) {
  $f = Read-ByteString $Path
  $entries = New-Object System.Collections.Generic.List[object]
  $cur = $null; $n = 0
  foreach ($ln in (Split-KeepEol $f.Text)) {
    $n++
    $c = $ln.TrimEnd("`r", "`n")
    $e = Get-EntryInfo $c "${Path}:$n"
    if ($null -ne $e) { $cur = [pscustomobject]@{ Id = $e.Id; Date = $e.Date; Sb = (New-Object System.Text.StringBuilder) }; $entries.Add($cur) }
    elseif ($c -match '^#{1,2} ' -or ($c.StartsWith($script:MarkerPrefix) -and $c.Contains($script:MarkerKey))) { $cur = $null }
    if ($null -ne $cur) { [void]$cur.Sb.Append($ln) }
  }
  $list = New-Object System.Collections.Generic.List[object]
  foreach ($x in $entries) { $list.Add([pscustomobject]@{ Id = $x.Id; Date = $x.Date; Text = $x.Sb.ToString() }) }
  return [pscustomobject]@{ Bom = $f.Bom; Raw = $f.Text; Entries = $list; Hash = $f.Hash }
}
function Get-EntryHash([string]$Text) { return Get-TextHash ((Convert-Eol $Text "`n").TrimEnd("`n")) }   # 比對:換行正規化成 LF、忽略條目尾端換行(其餘位元組須相同)

function Invoke-IdChecker([string]$LessonsPath, [string]$ArchivePath, [switch]$NextOnly) {
  $checkerArgs = @('-NoProfile', '-File', $script:Checker, '-Lessons', $LessonsPath, '-Archive', $ArchivePath)
  if ($NextOnly) { $checkerArgs += '-Next' }
  $out = (& pwsh @checkerArgs | Out-String).Trim()
  return [pscustomobject]@{ Code = $LASTEXITCODE; Out = $out }
}
function Get-FileSha([string]$Path) { return Get-TextHash ($script:Latin1.GetString([System.IO.File]::ReadAllBytes($Path))) }
function Add-TestLine([string]$Path) {   # 只供故障注入:模擬別的 session 追加
  $b = $script:Utf8.GetBytes("`n# appended-by-other-session`n")
  $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Append); try { $fs.Write($b, 0, $b.Length) } finally { $fs.Dispose() }
}
function Get-TempSiblingPath([string]$Path) {
  return Join-Path (Split-Path -Parent $Path) ('.distill-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.tmp')
}

$tmpFiles = New-Object System.Collections.Generic.List[string]
$replacedLessons = $false
$backupL = ''
try {
  # ---- 參數與解析 ----
  $keepDate = [datetime]::MinValue
  if ($KeepSince -notmatch '^\d{4}-\d{2}-\d{2}$' -or -not [datetime]::TryParseExact($KeepSince, 'yyyy-MM-dd', [cultureinfo]::InvariantCulture, 'None', [ref]$keepDate)) { throw [AbortError]::new("KeepSince 格式須為 yyyy-MM-dd:$KeepSince") }
  if (-not $WhatIf -and -not $BackupDir) { throw [AbortError]::new('非 -WhatIf 必須給 -BackupDir') }
  foreach ($p in @($Lessons, $Archive)) { if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw [AbortError]::new("找不到檔案:$p") } }
  if ($IndexBlock -and -not (Test-Path -LiteralPath $IndexBlock -PathType Leaf)) { throw [AbortError]::new("找不到 IndexBlock:$IndexBlock") }
  $Lessons = (Resolve-Path -LiteralPath $Lessons).Path; $Archive = (Resolve-Path -LiteralPath $Archive).Path

  $L = Read-LessonsFile $Lessons
  $A = Read-ArchiveFile $Archive
  $lEntries = @($L.Segs | Where-Object { $_.Kind -eq 'Entry' })
  $sections = @($L.Segs | Where-Object { $_.Kind -eq 'Section' })
  $header = ($L.Segs | Where-Object { $_.Kind -eq 'Header' } | Select-Object -First 1)
  $headerText = ''; if ($header) { $headerText = $header.Text }

  $lIds = @($lEntries | ForEach-Object { $_.Id })
  $allIds = $lIds + @($A.Entries | ForEach-Object { $_.Id })
  $dups = @($allIds | Group-Object | Where-Object { $_.Count -gt 1 } | ForEach-Object { 'L' + $_.Name + 'x' + $_.Count })
  if ($dups.Count -gt 0) { throw [AbortError]::new('兩檔合計有重號:' + ($dups -join ' ')) }

  # 轉好的 int 放新變數:寫回 [string[]] 的 $AlsoMoveIds 會被轉回字串
  $extraMoveIds = @($AlsoMoveIds | ForEach-Object { $_ -split '[,;\s]+' } | Where-Object { $_ -ne '' } | ForEach-Object { [int]($_ -replace '^[Ll]', '') })
  $moved = @($lEntries | Where-Object { $_.Date -lt $KeepSince -or $extraMoveIds -contains $_.Id } | Sort-Object Id)
  $movedIds = @($moved | ForEach-Object { $_.Id })
  $kept = @($lEntries | Where-Object { $movedIds -notcontains $_.Id })
  $missingIds = @($extraMoveIds | Where-Object { $lIds -notcontains $_ })
  $hasWork = ($moved.Count -gt 0 -or $sections.Count -gt 0)

  $lInfo = Get-EolInfo $L.Raw; $aInfo = Get-EolInfo $A.Raw
  $linesBefore = Get-LineCount $L.Raw; $archLinesBefore = Get-LineCount $A.Raw

  # ---- 組新內容(記憶體)----
  # 本體 = BOM + 開頭段 + (首次蒸餾才加的)指標 + 留下的條目
  $newBody = $L.Bom + $headerText
  $pointerPrefix = ConvertTo-ByteString '> 蒸餾指標:'
  if ($hasWork -and -not $L.Raw.Contains($pointerPrefix)) {
    $harnessDir = Split-Path -Parent $Archive
    $pointerLines = @(
      "> 蒸餾指標:舊條目(編號不變)已搬到 $Archive 。",
      "> 查環境事實或舊教訓時兩檔都要搜:Grep path=``$harnessDir`` glob=``41-lessons*.md``。",
      '> 原本的「已封存條目索引」「已蒸餾條目索引」「重號改號對照」三段已移到封存檔(標題改 ### )。'
    )
    if ($headerText -and -not $headerText.EndsWith("`n")) { $newBody += $lInfo.Eol }
    $newBody += (Convert-Eol (ConvertTo-ByteString (($pointerLines -join "`n") + "`n`n")) $lInfo.Eol)
  }
  foreach ($k in $kept) { $newBody += $k.Text }

  # 封存檔 = 原內容 + 空行 + 批次(標記 + IndexBlock + 非條目段 + 搬走的條目),全轉封存檔換行
  $newArch = $A.Raw
  if ($hasWork) {
    $ae = $aInfo.Eol
    $stamp = (Get-Date).ToString('yyyy-MM-dd')
    $batch = (Convert-Eol (ConvertTo-ByteString "<!-- $stamp 蒸餾批次:自本體搬入 $($moved.Count) 條 -->`n") $ae)
    if ($IndexBlock) {
      $ib = Read-ByteString $IndexBlock
      $batch += (Add-EolIfMissing (Convert-Eol $ib.Text $ae) $ae)
    }
    foreach ($s in $sections) { $batch += (Convert-Eol ('### ' + $s.Text.Substring(3)) $ae) }
    $batch = Add-EolIfMissing $batch $ae
    foreach ($m in $moved) { $batch += (Add-EolIfMissing (Convert-Eol $m.Text $ae) $ae) }
    $newArch = (Add-EolIfMissing $A.Raw $ae) + $ae + $batch
  }
  $linesAfter = Get-LineCount $newBody; $archLinesAfter = Get-LineCount $newArch

  # ---- 計畫輸出 ----
  Write-Output "計畫: 搬走 $($moved.Count) 條、留下 $($kept.Count) 條、非條目段搬走 $($sections.Count) 段、本體行數 $linesBefore -> $linesAfter(預估)、封存檔行數 $archLinesBefore -> $archLinesAfter"
  Write-Output ("換行: 本體 CRLF=$($lInfo.Crlf) 單LF=$($lInfo.BareLf)" + $(if ($lInfo.Mixed) { '(混用,照原樣不正規化)' } else { '' }) + "; 封存檔 CRLF=$($aInfo.Crlf) 單LF=$($aInfo.BareLf)" + $(if ($aInfo.Mixed) { '(混用)' } else { '' }))
  if ($aInfo.Mixed) { Write-Output "警告: 封存檔換行混用,以多數者($(if ($aInfo.Eol -eq "`r`n") { 'CRLF' } else { 'LF' }))為準" }
  if ($lInfo.Mixed) { Write-Output '警告: 本體換行混用,照原樣不正規化' }
  foreach ($s in $sections) { Write-Output ('非條目段 -> 封存檔(改 ###): ' + (ConvertFrom-ByteString $s.Title)) }
  if ($missingIds.Count -gt 0) { Write-Output ('注意: AlsoMoveIds 在本體找不到: ' + ($missingIds -join ',')) }
  if ($moved.Count -gt 0) { Write-Output ('搬走編號: ' + (($moved | ForEach-Object { 'L' + $_.Id }) -join ' ')) }

  if (-not $hasWork) { Write-Output '沒有可搬的條目或非條目段,不寫任何檔。'; exit 0 }
  if ($WhatIf) { Write-Output '-WhatIf:未寫任何檔。'; exit 0 }
  if ($linesAfter -gt $MaxBodyLines) { throw [AbortError]::new("搬完後本體 $linesAfter 行 > MaxBodyLines $MaxBodyLines(未寫檔)") }

  # ---- 前檢:基準 ----
  $pre = Invoke-IdChecker $Lessons $Archive
  if ($pre.Code -ne 0) { throw [AbortError]::new("搬移前 check-lessons-ids 未通過(exit $($pre.Code)),先修正:`n$($pre.Out)") }
  $nextBefore = (Invoke-IdChecker $Lessons $Archive -NextOnly).Out

  # ---- 備份 ----
  [void](New-Item -ItemType Directory -Path $BackupDir -Force)
  $backupL = Join-Path $BackupDir (Split-Path -Leaf $Lessons)
  $backupA = Join-Path $BackupDir (Split-Path -Leaf $Archive)
  foreach ($b in @($backupL, $backupA)) { if (Test-Path -LiteralPath $b) { throw [AbortError]::new("備份目錄已有同名檔,中止(不覆蓋):$b") } }
  Copy-Item -LiteralPath $Lessons -Destination $backupL
  Copy-Item -LiteralPath $Archive -Destination $backupA

  # ---- 寫暫存檔(同目錄)----
  $tmpL = Get-TempSiblingPath $Lessons
  $tmpA = Get-TempSiblingPath $Archive
  $tmpFiles.Add($tmpL); $tmpFiles.Add($tmpA)
  # BOM:$newBody 已含 $L.Bom;$newArch 不含,寫入時補回 $A.Bom
  [System.IO.File]::WriteAllBytes($tmpL, $script:Latin1.GetBytes($newBody))
  [System.IO.File]::WriteAllBytes($tmpA, $script:Latin1.GetBytes($A.Bom + $newArch))

  # ---- 後檢(對暫存檔)----
  $L2 = Read-LessonsFile $tmpL
  $A2 = Read-ArchiveFile $tmpA
  $fail = New-Object System.Collections.Generic.List[string]
  $l2e = @($L2.Segs | Where-Object { $_.Kind -eq 'Entry' })
  $totalBefore = $lEntries.Count + $A.Entries.Count
  $totalAfter = $l2e.Count + $A2.Entries.Count
  if ($totalAfter -ne $totalBefore) { $fail.Add("條目總數 $totalBefore -> $totalAfter") }
  $idGroups = @(@($l2e | ForEach-Object { $_.Id }) + @($A2.Entries | ForEach-Object { $_.Id }) | Group-Object)
  if (@($idGroups | Where-Object { $_.Count -ne 1 }).Count -gt 0) { $fail.Add('有編號不是恰好出現一次') }
  if ($idGroups.Count -ne $totalBefore) { $fail.Add("不同編號數 $($idGroups.Count) != $totalBefore") }
  $oldHash = @{}
  foreach ($e in $lEntries) { $oldHash[$e.Id] = Get-EntryHash $e.Text }
  foreach ($e in $A.Entries) { $oldHash[$e.Id] = Get-EntryHash $e.Text }
  foreach ($e in $l2e) { if ($oldHash[$e.Id] -ne (Get-EntryHash $e.Text)) { $fail.Add("本體條目 L$($e.Id) 內容變了") } }
  foreach ($e in $A2.Entries) { if ($oldHash[$e.Id] -ne (Get-EntryHash $e.Text)) { $fail.Add("封存條目 L$($e.Id) 內容變了") } }
  $l2Lines = Get-LineCount $L2.Raw
  if ($l2Lines -gt $MaxBodyLines) { $fail.Add("本體 $l2Lines 行 > $MaxBodyLines") }
  $post = Invoke-IdChecker $tmpL $tmpA
  if ($post.Code -ne 0) { $fail.Add("check-lessons-ids 未通過 exit $($post.Code): $($post.Out)") }
  $nextAfter = (Invoke-IdChecker $tmpL $tmpA -NextOnly).Out
  if ($nextAfter -ne $nextBefore) { $fail.Add("-Next $nextBefore -> $nextAfter") }
  if ($env:DISTILL_LESSONS_TEST_FAULT -eq 'postcheck') { $fail.Add('injected postcheck fault(test only)') }
  if ($fail.Count -gt 0) { throw [AbortError]::new('後檢失敗(未替換正式檔):' + ($fail -join '; ')) }

  # ---- 替換前重驗:兩檔雜湊須與讀入時相同,否則別的 session 在這段期間改過,全部不動 ----
  if ($env:DISTILL_LESSONS_TEST_FAULT -eq 'mutate') { Add-TestLine $Lessons }
  if ((Get-FileSha $Lessons) -ne $L.Hash) { throw [AbortError]::new('搬完後競態:本體在處理期間被修改,請重跑(兩檔未動)') }
  if ((Get-FileSha $Archive) -ne $A.Hash) { throw [AbortError]::new('搬完後競態:封存檔在處理期間被修改,請重跑(兩檔未動)') }
  $writtenLessonsHash = Get-FileSha $tmpL

  # ---- 替換(兩檔都成功才算數;第二步失敗則還原第一步)----
  [System.IO.File]::Move($tmpL, $Lessons, $true); $replacedLessons = $true
  if ($env:DISTILL_LESSONS_TEST_FAULT -eq 'replace2mutate') { Add-TestLine $Lessons }
  if ($env:DISTILL_LESSONS_TEST_FAULT -eq 'replace2' -or $env:DISTILL_LESSONS_TEST_FAULT -eq 'replace2mutate') { throw 'injected replace2 fault(test only)' }
  if ((Get-FileSha $Archive) -ne $A.Hash) { throw [AbortError]::new('搬完後競態:封存檔在替換期間被修改,請重跑') }
  [System.IO.File]::Move($tmpA, $Archive, $true)
  $tmpFiles.Clear()

  Write-Output "摘要: 搬走 $($moved.Count) 條、留下 $($kept.Count) 條;本體行數 $linesBefore -> $l2Lines;封存檔行數 $archLinesBefore -> $(Get-LineCount $A2.Raw);備份: $BackupDir;-Next $nextBefore -> $nextAfter"
  exit 0
}
catch {
  $err = $_.Exception
  if ($replacedLessons -and $backupL -and (Test-Path -LiteralPath $backupL)) {
    try {
      if ((Get-FileSha $Lessons) -ne $writtenLessonsHash) { Write-Output "本體已不是本腳本寫入的內容(別的 session 改過),不用備份蓋回;請人工處理,備份在:$backupL" }
      else { Copy-Item -LiteralPath $backupL -Destination $Lessons -Force; Write-Output '已用備份還原本體。' }
    } catch { Write-Output "還原本體失敗,請手動用備份還原:$backupL" }
  }
  Write-Output ('失敗: ' + $err.Message)
  # 2 = 參數/解析錯誤(未寫檔);後檢失敗、競態、搬完超過 MaxBodyLines、非預期例外 = 1
  if ($err -is [AbortError] -and $err.Message -notmatch '^後檢失敗|^搬完後') { exit 2 }
  exit 1
}
finally {
  foreach ($t in $tmpFiles) { if (Test-Path -LiteralPath $t) { Remove-Item -LiteralPath $t -Force -ErrorAction SilentlyContinue } }
}
