#Requires -Version 7
# test-check-ps-pitfalls.ps1 — 測 check-ps-pitfalls.ps1(PS1 別名撞名、PS2 大小寫撞名、允許清單、exit code、路徑參數)
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\tests\test-check-ps-pitfalls.ps1 [-CheckerPath <check-ps-pitfalls.ps1 路徑>]
# 全程在暫存目錄建夾具,不碰真實腳本。每個「會報」案例都有對應「不報」對照。
param([string]$CheckerPath = 'C:\Users\USER\.claude\scripts\check-ps-pitfalls.ps1')

$utf8 = New-Object System.Text.UTF8Encoding($false)
$work = Join-Path ([IO.Path]::GetTempPath()) ('psp-test-' + [guid]::NewGuid().ToString('N'))

function New-Fixture([string]$RelPath, [string]$Content) {
  $full = Join-Path $work $RelPath
  New-Item -ItemType Directory -Path (Split-Path $full -Parent) -Force | Out-Null
  [IO.File]::WriteAllText($full, $Content, $utf8)
  return $full
}

function ConvertTo-PsLiteral([string]$Text) { "'" + ($Text -replace "'", "''") + "'" }

function Invoke-Checker([string[]]$CheckerArgs) {
  # 子行程的 stdout 編碼不能交給 [Console]::OutputEncoding:它跟著主控台碼頁(此機器 cp950),
  # 沒有主控台時又是另一套,hx full 平行跑時別的測試還會改掉共用主控台的碼頁(見 41-lessons L343)。
  # 所以包一層 -Command,把檢查器的輸出用 UTF-8 位元組直接寫進 stdout,父行程照 UTF-8 解就穩定。
  # 參數一律用單引號字面值傳,逗號清單仍是單一字串,與 -File 的行為相同。
  $argText = ($CheckerArgs | ForEach-Object { if ($_ -match '^-[A-Za-z]+$') { $_ } else { ConvertTo-PsLiteral $_ } }) -join ' '
  $cmd = '$w = [IO.StreamWriter]::new([Console]::OpenStandardOutput(), [Text.UTF8Encoding]::new($false)); ' +
    "& $(ConvertTo-PsLiteral $CheckerPath) -Root $(ConvertTo-PsLiteral $work) $argText | ForEach-Object { `$w.WriteLine([string]`$_) }; " +
    '$w.Flush(); exit $LASTEXITCODE'
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'pwsh'
  foreach ($a in @('-NoProfile', '-NonInteractive', '-Command', $cmd)) { $psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = $utf8
  $psi.StandardErrorEncoding = $utf8
  $psi.UseShellExecute = $false
  $proc = [System.Diagnostics.Process]::Start($psi)
  try {
    $proc.StandardInput.Close()
    $so = $proc.StandardOutput.ReadToEndAsync()
    $se = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(120000)) { return [pscustomobject]@{ Code = -1; Stdout = 'timeout' } }
    return [pscustomobject]@{ Code = $proc.ExitCode; Stdout = $so.Result }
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
function Test-Result([string]$Name, $Result, [int]$ExpectCode, [string]$MustMatch, [string]$MustNotMatch) {
  $ok = ($Result.Code -eq $ExpectCode)
  if ($MustMatch) { $ok = $ok -and ($Result.Stdout -match $MustMatch) }
  if ($MustNotMatch) { $ok = $ok -and ($Result.Stdout -notmatch $MustNotMatch) }
  $summary = ($Result.Stdout -split "`r?`n" | Where-Object { $_ -match '^檢查 ' } | Select-Object -First 1)
  Test-Case $Name "code=$ExpectCode match=[$MustMatch] notmatch=[$MustNotMatch]" "code=$($Result.Code) $summary" $ok
}

try {
  if (-not (Test-Path -LiteralPath $CheckerPath)) { Write-Output "FAIL | 找不到 $CheckerPath"; exit 1 }
  New-Item -ItemType Directory -Path $work -Force | Out-Null

  # PS1 別名撞名
  $aliasBad = New-Fixture 'a1\alias-bad.ps1' "function gc { 'x' }`nfunction Gci { 'y' }`ngc`n"
  $aliasOk = New-Fixture 'a2\alias-ok.ps1' "function Get-Thing { 'x' }`nfunction Set-Thing { 'y' }`nGet-Thing`n"
  $r = Invoke-Checker @('-Path', $aliasBad)
  Test-Result '1 撞別名的函式(gc、Gci 不分大小寫)被抓' $r 1 'a1/alias-bad\.ps1:1 PS1 gc' ''
  Test-Case '1b 兩個都被抓' 'PS1 gc 與 PS1 gci' ($r.Stdout -split "`r?`n" | Where-Object { $_ -match 'PS1' } | Out-String).Trim() (($r.Stdout -match 'PS1 gc') -and ($r.Stdout -match 'PS1 gci'))
  $r = Invoke-Checker @('-Path', $aliasOk)
  Test-Result '2 不撞名(Verb-Noun)不報' $r 0 '發現 0 筆' 'PS1'

  # PS2 大小寫撞名
  $caseBad = New-Fixture 'c1\case-bad.ps1' "function Get-Diff {`n  `$changed = @()`n  if (`$Changed) { 'x' }`n}`n"
  $caseTop = New-Fixture 'c2\case-top.ps1' "param([string]`$MinScore)`n`$minScore = 3`n"
  $caseOk = New-Fixture 'c3\case-ok.ps1' "function Get-Diff {`n  `$changed = @()`n  if (`$changed) { 'x' }`n}`n"
  $caseTwoFn = New-Fixture 'c4\case-two-fn.ps1' "function Get-A { `$changed = 1; `$changed }`nfunction Get-B { `$Changed = 2; `$Changed }`n"
  $caseScope = New-Fixture 'c5\case-scope.ps1' "`$script:Total = 1`n`$script:total++`n`$env:Path = 'x'`n`$env:PATH`n"
  $r = Invoke-Checker @('-Path', $caseBad)
  Test-Result '3 函式內 $changed 與 $Changed 被抓' $r 1 'case-bad\.ps1:2 PS2 changed' ''
  Test-Case '3b 列出各寫法與行號' '$changed@2 與 $Changed@3' $r.Stdout (($r.Stdout -match '\$changed@2') -and ($r.Stdout -match '\$Changed@3'))
  $r = Invoke-Checker @('-Path', $caseTop)
  Test-Result '4 腳本頂層 param $MinScore 與賦值 $minScore 被抓(L264)' $r 1 'PS2 minscore' ''
  $r = Invoke-Checker @('-Path', $caseOk)
  Test-Result '5 同名同寫法不報' $r 0 '發現 0 筆' 'PS2'
  $r = Invoke-Checker @('-Path', $caseTwoFn)
  Test-Result '6 不同函式內各自一種寫法不報' $r 0 '發現 0 筆' 'PS2'
  $r = Invoke-Checker @('-Path', $caseScope)
  Test-Result '6b $script:Total 與 $script:total 本體寫法不同被抓;$env:Path 與 $env:PATH 略過不報' $r 1 'PS2 total' 'PS2 path'
  $prefixOk = New-Fixture 'c6\prefix-ok.ps1' "`$script:total = 1`n`$total++`n`$global:total`n"
  $r = Invoke-Checker @('-Path', $prefixOk)
  Test-Result '6c 對照:前綴不同、名稱本體寫法相同 → 不報' $r 0 '發現 0 筆' 'PS2'

  # 允許清單
  $allowFile = New-Fixture 'allow.txt' "# 註解行`n`n$($aliasBad.Substring($work.Length + 1).Replace('\','/'))|PS1|gc|既有`n"
  $r = Invoke-Checker @('-Path', $aliasBad, '-Allow', $allowFile)
  Test-Result '7 允許清單只涵蓋 gc → gci 仍報、gc 不報' $r 1 'PS1 gci' 'PS1 gc '
  Test-Case '7b 計數含已允許筆數' '已允許 1 筆' $r.Stdout ($r.Stdout -match '已允許 1 筆')
  $allowAll = New-Fixture 'allow-all.txt' "a1/alias-bad.ps1|PS1|GC`na1/alias-bad.ps1|ps1|gci`n"
  $r = Invoke-Checker @('-Path', $aliasBad, '-Allow', $allowAll)
  Test-Result '7c 全部列入允許清單(名稱規則代號不分大小寫)→ exit 0' $r 0 '發現 0 筆\(已允許 2 筆' ''
  $allowOther = New-Fixture 'allow-other.txt' "a1/other.ps1|PS1|gc`n"
  $r = Invoke-Checker @('-Path', $aliasBad, '-Allow', $allowOther)
  Test-Result '7d 對照:允許清單的路徑不同 → 不生效、照報' $r 1 'PS1 gc' ''

  # 語法錯
  $syntaxBad = New-Fixture 's1\syntax-bad.ps1' "function Broken {`n  if (`$x {`n"
  $r = Invoke-Checker @('-Path', $syntaxBad)
  Test-Result '8 語法錯的檔 → exit 2 並列出' $r 2 's1/syntax-bad\.ps1:\d+ PARSE' ''
  $r = Invoke-Checker @('-Path', $aliasOk)
  Test-Result '8b 對照:語法正確 → exit 0' $r 0 '解析失敗 0 檔' ''

  # 目錄遞迴與逗號分隔
  $r = Invoke-Checker @('-Path', (Join-Path $work 'a1'))
  Test-Result '9 目錄(含子目錄遞迴)' $r 1 'alias-bad\.ps1' ''
  New-Fixture 'deep\x\y\deep-bad.ps1' "function ls { 1 }`n" | Out-Null
  $r = Invoke-Checker @('-Path', (Join-Path $work 'deep'))
  Test-Result '9b 多層子目錄遞迴找到 *.ps1' $r 1 'deep/x/y/deep-bad\.ps1:1 PS1 ls' ''
  New-Fixture 'notps\readme.txt' "function ls { 1 }`n" | Out-Null
  $r = Invoke-Checker @('-Path', (Join-Path $work 'notps'))
  Test-Result '9c 對照:目錄內沒有 .ps1 → 不報' $r 0 '檢查 0 檔' ''
  $r = Invoke-Checker @('-Path', "$aliasBad,$caseBad")
  Test-Result '10 單一字串逗號分隔兩個路徑' $r 1 'PS1 gc' ''
  Test-Case '10b 兩個檔的發現都在' 'PS1 gc 與 PS2 changed' $r.Stdout (($r.Stdout -match 'PS1 gc') -and ($r.Stdout -match 'PS2 changed'))
  $r = Invoke-Checker @('-Path', "$aliasOk,$caseOk")
  Test-Result '10c 對照:逗號分隔的兩個乾淨檔 → 不報' $r 0 '檢查 2 檔:發現 0 筆' ''

  # 路徑不存在:輸出要含該路徑(曾因 "$p:0" 被當磁碟限定變數而路徑消失)
  $ghost = Join-Path $work 'ghost\nope.ps1'
  $r = Invoke-Checker @('-Path', $ghost)
  Test-Result '11 路徑不存在 → exit 2,輸出含該路徑字串' $r 2 ([regex]::Escape($ghost) + ':0 PARSE') ''
  $r = Invoke-Checker @('-Path', "$aliasOk,$ghost")
  Test-Result '11b 逗號清單(pwsh 子行程,單一字串參數)中第二個不存在 → exit 2,輸出含第二個路徑' $r 2 ([regex]::Escape($ghost)) ''
  $r = Invoke-Checker @('-Path', $aliasOk)
  Test-Result '11c 對照:路徑存在 → 不出現 PARSE' $r 0 '' 'PARSE'

  # 變數名叫 keys/values/count:不可遮蔽檢查器內部的字典成員
  $shadowBad = New-Fixture 'k1\shadow.ps1' "function Get-X {`n  `$keys = 1; `$Keys = 2`n  `$values = 3; `$values`n  `$count = 1; `$Count = 2`n}`n"
  $r = Invoke-Checker @('-Path', $shadowBad)
  Test-Result '12 變數 $keys/$Keys、$count/$Count 各被報一筆 PS2,$values 單一寫法不報,無例外' $r 1 '發現 2 筆.*解析失敗 0 檔' 'PS2 values'
  Test-Case '12b 兩筆是 keys 與 count' 'PS2 keys 與 PS2 count' $r.Stdout (($r.Stdout -match 'PS2 keys') -and ($r.Stdout -match 'PS2 count'))
  $shadowTop = New-Fixture 'k2\shadow-top.ps1' "`$keys = 1; `$Keys = 2`n`$Values = 1`n"
  $r = Invoke-Checker @('-Path', $shadowTop)
  Test-Result '12c 腳本頂層同樣:keys 報、values 不報' $r 1 'PS2 keys' 'PS2 values'
  $shadowOk = New-Fixture 'k3\shadow-ok.ps1' "function Get-X {`n  `$keys = 1; `$keys`n  `$values = 3; `$values`n  `$count = 1; `$count`n}`n"
  $r = Invoke-Checker @('-Path', $shadowOk)
  Test-Result '12d 對照:三個名稱都只有單一寫法 → 不報、無例外' $r 0 '發現 0 筆' 'PS2'

  # PS3 雙引號字串內 $名稱:後接字元(L279)。夾具內容用單引號 here-string 原樣寫入,免得被測試腳本自己展開
  $driveBad = New-Fixture 'd1\drive-bad.ps1' @'
$name = 'x'
$a = "$name:0"
$b = "path is $dir:name here"
'@
  $r = Invoke-Checker @('-Path', $driveBad)
  Test-Result '13 "$name:0" 與 "$dir:name" 各被報一筆 PS3' $r 1 '發現 2 筆' ''
  Test-Case '13b 兩筆的名稱是 name 與 dir,行號 2、3' 'drive-bad.ps1:2 PS3 name 與 :3 PS3 dir' $r.Stdout (($r.Stdout -match 'drive-bad\.ps1:2 PS3 name ') -and ($r.Stdout -match 'drive-bad\.ps1:3 PS3 dir '))
  $driveOk = New-Fixture 'd2\drive-ok.ps1' @'
$a = "$env:TEMP"
$name = 'x'
$b = "${name}:0"
$c = "$($name):b"
'@
  $r = Invoke-Checker @('-Path', $driveOk)
  Test-Result '14 對照:$env:X、${name}:0、"$($a):b" 都不報' $r 0 '發現 0 筆' 'PS3'
  $driveOk2 = New-Fixture 'd3\drive-ok2.ps1' @'
$a = "$script:total and $global:x"
$b = "$c:foo"
'@
  $r = Invoke-Checker @('-Path', $driveOk2)
  Test-Result '14b 對照:$script:/$global: 範圍前綴與單一磁碟代號 $c: 不報' $r 0 '發現 0 筆' 'PS3'
  $allowPs3 = New-Fixture 'allow-ps3.txt' "d1/drive-bad.ps1|PS3|name`nd1/drive-bad.ps1|PS3|dir`n"
  $r = Invoke-Checker @('-Path', $driveBad, '-Allow', $allowPs3)
  Test-Result '14c PS3 可列入允許清單' $r 0 '發現 0 筆\(已允許 2 筆' ''
} finally {
  if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $pass, $fail)
if ($fail -gt 0) { exit 1 }
exit 0
