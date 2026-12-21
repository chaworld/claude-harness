# check-lessons-ids.ps1 — 41-lessons 編號與結構檢查
# 擋下四類同族錯誤:重號(L94/L95/…/L213)、標題黏在上一行尾(L175)、空殼標題(L69)、一條裡混進別條內文(L70)。
# 另擋第五類:編號 ≥ PreventFrom 的條目沒寫「防再犯」(這條教訓有沒有變成檢查,見 docs\designs\2026-12-21-守衛規則循環.md)。
# 用法:
#   pwsh -NoProfile -File check-lessons-ids.ps1 [-Baseline <檔>]   檢查。exit 0 乾淨(或只剩 Baseline 內舊帳)、1 有新違規、2 檔案錯誤
#   pwsh -NoProfile -File check-lessons-ids.ps1 -Next              印下一個可用編號(兩個檔案最大號 +1),exit 0
#   -PreventFrom <n>:從這個編號起要有防再犯行(預設是上線當天的下一個編號);-Root:防再犯相對路徑的起點
# 違規鍵:DUP:<id>x<份數>  GLUED:<id>  EMPTY:<id>  MULTITASK:<id>x<份數>  NOPREVENT:<id>
# 防再犯行格式:「- 防再犯:`路徑`」(至少一個反引號路徑存在,絕對或相對 -Root,可帶 :行號),
#   或「- 防再犯:不做成檢查:<理由,至少 8 個字>」。
# Baseline:每行一個違規鍵,# 開頭是註解;列在裡面的視為已知舊帳(只回報不算失敗),不再違規的鍵會標 STALE 提醒刪掉。
# 輸出一律寫 UTF-8 位元組,不依賴主控台碼頁(此機器是 cp950,見 41-lessons L20)。
param(
  [string]$Lessons = 'C:\Users\USER\.claude\harness\41-lessons.md',
  [string]$Archive = 'C:\Users\USER\.claude\harness\41-lessons-archive.md',
  [string]$Baseline = '',
  [switch]$Next,
  [int]$PreventFrom = 372,
  [string]$Root = 'C:\Users\USER\.claude'
)

$ErrorActionPreference = 'Stop'

function Write-Out([string]$Text) {
  $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($Text + "`n")
  $stream = [Console]::OpenStandardOutput()
  $stream.Write($bytes, 0, $bytes.Length)
  $stream.Flush()
}

function Read-LessonLines([string]$Path) {
  $bytes = [System.IO.File]::ReadAllBytes($Path)
  $text = (New-Object System.Text.UTF8Encoding($false)).GetString($bytes)
  if ($text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) { $text = $text.Substring(1) }
  return , ($text -split "`r?`n")
}

$headAtStart = [regex]'^## L(\d+) \| \d{4}-\d{2}-\d{2} \| (.*)$'
$headAnywhere = [regex]'(?<!`)## L(\d+) \| \d{4}-\d{2}-\d{2} \|'   # 前面是反引號的當成引用範例,不算標題
$taskLine = [regex]'^- 任務[:：]'
$preventLine = [regex]'^- 防再犯[:：]\s*(.*)$'
$noCheck = [regex]'^不做成檢查[:：]\s*(.+)$'
$tickPath = [regex]'`([^`]+)`'

# 回傳防再犯行的問題說明;沒問題回空字串
function Test-PreventLine([System.Collections.Generic.List[string]]$Body) {
  $hit = @($Body | Where-Object { $preventLine.IsMatch($_) })
  if ($hit.Count -eq 0) { return '缺「- 防再犯:」行' }
  $value = $preventLine.Match($hit[0]).Groups[1].Value.Trim()
  $reason = $noCheck.Match($value)
  if ($reason.Success) {
    if ($reason.Groups[1].Value.Trim().Length -lt 8) { return '「不做成檢查」的理由少於 8 個字' }
    return ''
  }
  $paths = @($tickPath.Matches($value) | ForEach-Object { $_.Groups[1].Value.Trim() -replace ':\d+$', '' })
  if ($paths.Count -eq 0) { return '防再犯要寫反引號包住的檢查路徑,或「不做成檢查:理由」' }
  foreach ($p in $paths) {
    $full = if ([System.IO.Path]::IsPathRooted($p)) { $p } else { Join-Path $Root $p }
    if (Test-Path -LiteralPath $full) { return '' }
  }
  return "防再犯路徑都不存在:$($paths -join ', ')"
}

try {
  $entries = New-Object System.Collections.Generic.List[object]
  $glued = New-Object System.Collections.Generic.List[object]
  foreach ($f in @(@{ Tag = '41-lessons.md'; Path = $Lessons }, @{ Tag = '41-lessons-archive.md'; Path = $Archive })) {
    $lines = Read-LessonLines $f.Path
    $current = $null
    for ($i = 0; $i -lt $lines.Count; $i++) {
      $ln = $lines[$i]
      $m = $headAtStart.Match($ln)
      if ($m.Success) {
        $current = [pscustomobject]@{ File = $f.Tag; Line = $i + 1; Id = [int]$m.Groups[1].Value; Title = $m.Groups[2].Value; Body = (New-Object System.Collections.Generic.List[string]) }
        $entries.Add($current)
        continue
      }
      $g = $headAnywhere.Match($ln)
      if ($g.Success) {
        # 標題黏在上一行尾:這一行前半屬於上一條,後半起算新條目
        if ($current) { $current.Body.Add($ln.Substring(0, $g.Index)) }
        $current = [pscustomobject]@{ File = $f.Tag; Line = $i + 1; Id = [int]$g.Groups[1].Value; Title = $ln.Substring($g.Index); Body = (New-Object System.Collections.Generic.List[string]) }
        $entries.Add($current)
        $glued.Add($current)
        continue
      }
      if ($current) { $current.Body.Add($ln) }
    }
  }

  if ($entries.Count -eq 0) { Write-Out '[check-lessons-ids] 找不到任何 L 標題,檔案路徑是否正確?'; exit 2 }

  if ($Next) {
    $max = ($entries | Measure-Object -Property Id -Maximum).Maximum
    Write-Out ('L' + ($max + 1))
    exit 0
  }

  $found = New-Object System.Collections.Generic.List[object]   # @{ Key; Detail }

  foreach ($grp in ($entries | Group-Object -Property Id | Where-Object { $_.Count -gt 1 })) {
    $where = ($grp.Group | ForEach-Object { "$($_.File):$($_.Line)" }) -join ' / '
    $found.Add([pscustomobject]@{ Key = "DUP:$($grp.Name)x$($grp.Count)"; Detail = $where })
  }
  foreach ($e in $glued) {
    $found.Add([pscustomobject]@{ Key = "GLUED:$($e.Id)"; Detail = "$($e.File):$($e.Line) 標題不在行首,前一行沒換行" })
  }
  foreach ($e in $entries) {
    $nonBlank = @($e.Body | Where-Object { $_.Trim() -ne '' })
    if ($nonBlank.Count -eq 0) {
      $found.Add([pscustomobject]@{ Key = "EMPTY:$($e.Id)"; Detail = "$($e.File):$($e.Line) 標題底下沒有內文(內文可能被擠到別條底下)" })
    }
    $tasks = @($e.Body | Where-Object { $taskLine.IsMatch($_) })
    if ($tasks.Count -gt 1) {
      $found.Add([pscustomobject]@{ Key = "MULTITASK:$($e.Id)x$($tasks.Count)"; Detail = "$($e.File):$($e.Line) 這一條有 $($tasks.Count) 行「- 任務:」,混進了別條的內文" })
    }
    if ($e.Id -ge $PreventFrom) {
      $problem = Test-PreventLine $e.Body
      if ($problem) { $found.Add([pscustomobject]@{ Key = "NOPREVENT:$($e.Id)"; Detail = "$($e.File):$($e.Line) $problem" }) }
    }
  }

  $known = @{}
  if ($Baseline) {
    if (-not (Test-Path -LiteralPath $Baseline)) { Write-Out "[check-lessons-ids] 找不到 Baseline 檔:$Baseline"; exit 2 }
    foreach ($b in (Read-LessonLines $Baseline)) {
      $t = $b.Trim()
      if ($t -ne '' -and -not $t.StartsWith('#')) { $known[$t] = $true }
    }
  }

  $newCount = 0; $knownCount = 0
  foreach ($v in $found) {
    if ($known.ContainsKey($v.Key)) { $knownCount++; Write-Out "KNOWN  $($v.Key)  $($v.Detail)" }
    else { $newCount++; Write-Out "NEW    $($v.Key)  $($v.Detail)" }
  }
  foreach ($k in $known.Keys) {
    if (-not ($found | Where-Object { $_.Key -eq $k })) { Write-Out "STALE  $k  Baseline 內已不再違規,可從 Baseline 刪除" }
  }

  if ($newCount -gt 0) {
    Write-Out "RESULT: FAIL(new=$newCount, known=$knownCount, entries=$($entries.Count))"
    exit 1
  }
  Write-Out "RESULT: OK(known=$knownCount, entries=$($entries.Count))"
  exit 0
}
catch {
  Write-Out "[check-lessons-ids] 執行錯誤:$($_.Exception.Message)"
  exit 2
}
