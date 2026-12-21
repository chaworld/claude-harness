#Requires -Version 7
# test-check-eol.ps1 — 測 check-eol.ps1(單檔混用、與索引換行不一致、autocrlf 下的正常轉換、未追蹤檔、-Path 篩選、非 repo)
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\tests\test-check-eol.ps1 [-CheckerPath <check-eol.ps1 路徑>]
# 全程在暫存目錄 git init 臨時 repo;user.name/user.email/autocrlf 只設在該臨時 repo(--local),不動全域設定。
# 每個「會報」案例都有對應「不報」對照。
param([string]$CheckerPath = 'C:\Users\USER\.claude\scripts\check-eol.ps1')

$utf8 = New-Object System.Text.UTF8Encoding($false)
# 本檔自己的輸出固定用 UTF-8(同 quality-gate.ps1),hx 的 log 才讀得懂
try { [Console]::OutputEncoding = $utf8 } catch [System.IO.IOException] { Write-Verbose '沒有主控台,略過' }
$strictUtf8 = New-Object System.Text.UTF8Encoding($false, $true)

# 子行程照「它啟動當下」的主控台字碼頁輸出中文,而同時在跑的其他測試會把主控台在 950 與 UTF-8 之間切換,
# 所以不能假設是哪一種:先當 UTF-8 嚴格解讀,不合法就照系統的 OEM 字碼頁解讀。
function ConvertFrom-ChildBytes([byte[]]$Bytes) {
  try { return $strictUtf8.GetString($Bytes) }
  catch [System.Text.DecoderFallbackException] {
    $oem = [System.Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage
    return [System.Text.Encoding]::GetEncoding($oem).GetString($Bytes)
  }
}
$work =Join-Path ([IO.Path]::GetTempPath()) ('eol-test-' + [guid]::NewGuid().ToString('N'))
$crlf = "`r`n"
$lf = "`n"

function Invoke-TestGit([string]$RepoDir, [string[]]$GitArgs) {
  $out = & git -C $RepoDir @GitArgs 2>&1
  if ($LASTEXITCODE -ne 0) { throw "git $($GitArgs -join ' ') 失敗: $out" }
}

# 建臨時 repo:AutoCrlf 'true'/'false';Files = 相對路徑 → 內容(以 LF/CRLF 字串組出),全部 commit 成基線
function New-TempRepo([string]$Name, [string]$AutoCrlf, [hashtable]$Files) {
  $dir = Join-Path $work $Name
  New-Item -ItemType Directory -Path $dir -Force | Out-Null
  Invoke-TestGit $dir @('init', '-q')
  Invoke-TestGit $dir @('config', '--local', 'user.name', 'eol-test')
  Invoke-TestGit $dir @('config', '--local', 'user.email', 'eol-test@example.invalid')
  Invoke-TestGit $dir @('config', '--local', 'commit.gpgsign', 'false')
  Invoke-TestGit $dir @('config', '--local', 'core.autocrlf', 'false')
  foreach ($k in $Files.Keys) { Set-RepoFile $dir $k $Files[$k] }
  Invoke-TestGit $dir @('add', '-A')
  Invoke-TestGit $dir @('commit', '-q', '-m', 'baseline')
  Invoke-TestGit $dir @('config', '--local', 'core.autocrlf', $AutoCrlf)
  return $dir
}

function Set-RepoFile([string]$RepoDir, [string]$Rel, [string]$Content) {
  [IO.File]::WriteAllBytes((Join-Path $RepoDir $Rel), $utf8.GetBytes($Content))
}

function Invoke-Checker([string]$RootDir, [string[]]$ExtraArgs) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'pwsh'
  foreach ($a in (@('-NoProfile', '-File', $CheckerPath, '-Root', $RootDir) + $ExtraArgs)) { $psi.ArgumentList.Add($a) }
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = $utf8
  $psi.StandardErrorEncoding = $utf8
  $psi.UseShellExecute = $false
  $proc = [System.Diagnostics.Process]::Start($psi)
  try {
    $raw = New-Object System.IO.MemoryStream
    $so = $proc.StandardOutput.BaseStream.CopyToAsync($raw)
    $se = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(120000)) { return [pscustomobject]@{ Code = -1; Stdout = 'timeout' } }
    $so.Wait()
    return [pscustomobject]@{ Code = $proc.ExitCode; Stdout = (ConvertFrom-ChildBytes $raw.ToArray()) }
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
  $summary = ($Result.Stdout -split "`r?`n" | Where-Object { $_ -match '^檢查 |^\S+:0 ' } | Select-Object -First 2) -join ' / '
  Test-Case $Name "code=$ExpectCode match=[$MustMatch] notmatch=[$MustNotMatch]" "code=$($Result.Code) $summary" $ok
}

try {
  if (-not (Test-Path -LiteralPath $CheckerPath)) { Write-Output "FAIL | 找不到 $CheckerPath"; exit 1 }
  New-Item -ItemType Directory -Path $work -Force | Out-Null
  $lines = "a${lf}b${lf}c${lf}"

  # ---- 夾具 R1:autocrlf=false,基線 LF 檔與基線 mixed 檔 ----
  $r1 = New-TempRepo 'r1' 'false' @{ 'flip.txt' = $lines; 'keep.txt' = $lines; 'tomixed.txt' = $lines; 'basemixed.txt' = "a${crlf}b${lf}c${lf}"; 'clean.txt' = $lines; 'bin.dat' = "a${lf}b" }

  Set-RepoFile $r1 'flip.txt' "a${crlf}b${crlf}c${crlf}d${crlf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '1 LF 基線被改成 CRLF(autocrlf=false)→ 報 EOL-DIFF' $r 1 'flip\.txt:0 EOL-DIFF' ''
  Set-RepoFile $r1 'flip.txt' "a${lf}b${lf}c${lf}d${lf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '1b 對照:內容改了但換行沒變(LF)→ 不報' $r 0 '發現 0 筆' 'EOL'

  Set-RepoFile $r1 'tomixed.txt' "a${crlf}b${lf}c${lf}d${lf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '2 LF 基線被改成 mixed → 報 EOL-MIXED' $r 1 'tomixed\.txt:0 EOL-MIXED' ''
  Set-RepoFile $r1 'tomixed.txt' "a${lf}b${lf}c${lf}d${lf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '2b 對照:還原為純 LF(內容仍有改)→ 不報' $r 0 '發現 0 筆' 'EOL'

  Set-RepoFile $r1 'basemixed.txt' "a${crlf}b${lf}c${lf}d${lf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '3 基線本來就 mixed、改內容後仍 mixed → 不報' $r 0 '發現 0 筆' 'EOL'

  Set-RepoFile $r1 'bin.dat' ("a${crlf}b${lf}" + [char]0 + 'x')
  $r = Invoke-Checker $r1 @()
  Test-Result '4 二進位檔(含 NUL)即使換行混用也略過 → 不報' $r 0 '發現 0 筆' 'bin\.dat'
  Set-RepoFile $r1 'bin.dat' "a${crlf}b${lf}x"
  $r = Invoke-Checker $r1 @()
  Test-Result '4b 對照:同樣內容沒有 NUL(文字檔)→ 報' $r 1 'bin\.dat:0 EOL-MIXED' ''
  Set-RepoFile $r1 'bin.dat' "a${lf}b"

  # 未追蹤新檔
  Set-RepoFile $r1 'new-mixed.txt' "a${crlf}b${lf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '5 新未追蹤檔 mixed → 報' $r 1 'new-mixed\.txt:0 EOL-MIXED' ''
  Remove-Item -LiteralPath (Join-Path $r1 'new-mixed.txt')
  Set-RepoFile $r1 'new-lf.txt' "a${lf}b${lf}"
  Set-RepoFile $r1 'new-crlf.txt' "a${crlf}b${crlf}"
  $r = Invoke-Checker $r1 @()
  Test-Result '5b 對照:新未追蹤檔純 LF 或純 CRLF → 不報' $r 0 '發現 0 筆' 'EOL'
  Remove-Item -LiteralPath (Join-Path $r1 'new-lf.txt'), (Join-Path $r1 'new-crlf.txt')

  # -Path 篩選
  Set-RepoFile $r1 'flip.txt' "a${crlf}b${lf}"
  Set-RepoFile $r1 'tomixed.txt' "x${crlf}y${lf}"
  $r = Invoke-Checker $r1 @('-Path', 'clean.txt')
  Test-Result '6 -Path 只指乾淨檔,其他檔有問題也不報' $r 0 '檢查 1 檔:發現 0 筆' 'EOL'
  $r = Invoke-Checker $r1 @('-Path', 'flip.txt')
  Test-Result '6b 對照:-Path 指向 mixed 的檔 → 報,且只報這個' $r 1 'flip\.txt:0 EOL-MIXED' 'tomixed'
  $r = Invoke-Checker $r1 @('-Path', 'flip.txt,tomixed.txt')
  Test-Result '6c -Path 逗號分隔字串兩個檔 → 各報一筆' $r 1 '發現 2 筆' ''
  $r = Invoke-Checker $r1 @('-Path', (Join-Path $r1 'tomixed.txt'))
  Test-Result '6d -Path 給絕對路徑 → 報' $r 1 'tomixed\.txt:0 EOL-MIXED' 'flip'

  # ---- 夾具 R2:autocrlf=true(比照真實 repo):索引 LF 時工作區 CRLF 與 LF 都是正常 ----
  $r2 = New-TempRepo 'r2' 'true' @{ 'norm.txt' = $lines; 'idxcrlf.txt' = "a${crlf}b${crlf}" }
  Set-RepoFile $r2 'norm.txt' "a${crlf}b${crlf}c${crlf}d${crlf}"
  $r = Invoke-Checker $r2 @('-Path', 'norm.txt')
  Test-Result '7 autocrlf=true、索引 LF、工作區 CRLF(正常 checkout 轉換)→ 不報' $r 0 '發現 0 筆' 'EOL'
  Set-RepoFile $r2 'norm.txt' "a${crlf}b${lf}c${lf}d${lf}"
  $r = Invoke-Checker $r2 @('-Path', 'norm.txt')
  Test-Result '7b 對照:同一 repo 工作區變 mixed → 報' $r 1 'norm\.txt:0 EOL-MIXED' ''
  # 索引本身是 CRLF(autocrlf=false 時提交)、工作區卻是 LF → 非正常轉換
  Set-RepoFile $r2 'idxcrlf.txt' "a${lf}b${lf}c${lf}"
  $r = Invoke-Checker $r2 @('-Path', 'idxcrlf.txt')
  Test-Result '8 索引 CRLF、工作區 LF → 報 EOL-DIFF' $r 1 'idxcrlf\.txt:0 EOL-DIFF' ''
  Set-RepoFile $r2 'idxcrlf.txt' "a${crlf}b${crlf}c${crlf}"
  $r = Invoke-Checker $r2 @('-Path', 'idxcrlf.txt')
  Test-Result '8b 對照:索引 CRLF、工作區 CRLF → 不報' $r 0 '發現 0 筆' 'EOL'

  # ---- 非 repo ----
  $plain = Join-Path $work 'plain'
  New-Item -ItemType Directory -Path $plain -Force | Out-Null
  $r = Invoke-Checker $plain @()
  Test-Result '9 非 git repo → exit 2' $r 2 'GIT' ''
  $r = Invoke-Checker $r1 @('-Path', 'clean.txt')
  Test-Result '9b 對照:git repo → 不是 exit 2' $r 0 '' 'GIT'
  $ghost = Join-Path $work 'ghost-dir'
  $r = Invoke-Checker $ghost @()
  Test-Result '10 -Root 目錄不存在 → exit 2,輸出含該路徑字串(曾因 "$Root:0" 而路徑消失)' $r 2 ([regex]::Escape($ghost) + ':0 GIT') ''
  $r = Invoke-Checker $plain @()
  Test-Result '10b 對照:目錄存在但非 repo → 輸出同樣含該路徑' $r 2 ([regex]::Escape($plain) + ':0 GIT') ''
} finally {
  if (Test-Path -LiteralPath $work) {
    Get-ChildItem -LiteralPath $work -Recurse -Force -File -ErrorAction SilentlyContinue | ForEach-Object { try { $_.Attributes = 'Normal' } catch { } }
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
  }
}

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $pass, $fail)
if ($fail -gt 0) { exit 1 }
exit 0
