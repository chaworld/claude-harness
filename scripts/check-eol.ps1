#Requires -Version 7
# check-eol.ps1 — 檢查交付的檔案換行是否被寫歪(單檔混用、或與索引的換行不一致且不是設定下的正常轉換;L98、L274)
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\scripts\check-eol.ps1 -Root <git 工作目錄> [-Path <檔,可逗號分隔,相對 Root 或絕對>]
#
# 實況盤點(2026-11-16,C:\Users\USER\.claude):
#   core.autocrlf = true;沒有 .gitattributes(attr 欄全空)。
#   git ls-files --eol 的 i/ 與 w/ 分布(共 733 檔):
#     483  i/lf  w/lf      96  i/lf  w/crlf      7  i/lf  w/mixed      140  i/-text w/-text(二進位)      3  i/none w/none
#   i/crlf 與 i/mixed 都是 0 個。意義:索引一律 LF;autocrlf=true 下工作區 LF 與 CRLF 都是 git 認可的正常狀態
#   (CRLF 是 checkout 轉換結果,LF 是工具寫入、git 在 add 時視為已是 LF),所以「索引 LF、工作區 CRLF 或 LF」不算差異。
# 判定(固定):對「已追蹤且相對 HEAD 有修改」的檔(或 -Path 指定的檔),以及未追蹤的新檔:
#   (a) 工作區換行為 mixed(同檔同時有 CRLF 與裸 LF)且索引不是 mixed → 報 EOL-MIXED。基線索引本來 mixed 的不報。未追蹤新檔只做這一項。
#   (b) 已追蹤檔:工作區換行與索引換行不同,且不是設定下的正常轉換 → 報 EOL-DIFF。
#       正常轉換 = 索引 lf 且(attr 為 eol=crlf 時工作區 crlf;attr 為 eol=lf 時工作區 lf;
#                   其餘情況 autocrlf=true 時 lf/crlf 皆可、autocrlf 非 true 時須 lf)。
#       索引 crlf 工作區 lf(或反之)一律報。
#   二進位檔(索引或工作區為 -text,或內容含 NUL)略過;無換行的檔(none)不報。
# 已知限制:autocrlf=true 下,工作區 lf→crlf 的整檔翻轉(例如 L274 的情況)與正常 checkout 無法區分,本檢查看不到;
#   它能抓到的是單檔混用、索引本身是 CRLF、以及 autocrlf 非 true / 有 eol= 屬性的 repo 中的整檔翻轉。
# 輸出:每筆一行 `路徑:0 規則代號 檔名 說明`,結尾一行計數。exit 0 = 無發現;1 = 有;2 = 不是 git repo 或 git 失敗。
param(
  [Parameter(Mandatory)][string]$Root,
  [string[]]$Path
)

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)

# 回傳 @{ Code; Out; Err }。以 NUL 分隔的輸出請用 -z 參數自行切。
function Invoke-GitCommand([string[]]$GitArgs) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'git'
  foreach ($a in (@('-C', $Root, '-c', 'core.quotepath=false') + $GitArgs)) { $psi.ArgumentList.Add($a) }
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = $utf8
  $psi.StandardErrorEncoding = $utf8
  $psi.UseShellExecute = $false
  $proc = [System.Diagnostics.Process]::Start($psi)
  try {
    $so = $proc.StandardOutput.ReadToEndAsync()
    $se = $proc.StandardError.ReadToEndAsync()
    $proc.WaitForExit()
    return @{ Code = $proc.ExitCode; Out = $so.Result; Err = $se.Result }
  } finally { $proc.Dispose() }
}

function Get-FileEol([string]$FullPath) {
  $bytes = [IO.File]::ReadAllBytes($FullPath)
  if ($bytes.Length -eq 0) { return 'none' }
  $crlf = 0; $lf = 0
  for ($i = 0; $i -lt $bytes.Length; $i++) {
    $b = $bytes[$i]
    if ($b -eq 0) { return 'binary' }
    if ($b -eq 10) { if ($i -gt 0 -and $bytes[$i - 1] -eq 13) { $crlf++ } else { $lf++ } }
  }
  if ($crlf -gt 0 -and $lf -gt 0) { return 'mixed' }
  if ($crlf -gt 0) { return 'crlf' }
  if ($lf -gt 0) { return 'lf' }
  return 'none'
}

function Split-PathArgument([string[]]$Items) {
  $out = New-Object System.Collections.Generic.List[string]
  foreach ($item in $Items) {
    foreach ($piece in ($item -split ',')) {
      $t = $piece.Trim().Trim('"').Trim("'")
      if ($t) { $out.Add($t) }
    }
  }
  return , $out.ToArray()
}

function Get-RelativeGitPath([string]$Raw) {
  $full = if ([IO.Path]::IsPathRooted($Raw)) { [IO.Path]::GetFullPath($Raw) } else { [IO.Path]::GetFullPath((Join-Path $rootFull $Raw)) }
  if ($full.StartsWith($rootFull + '\', [StringComparison]::OrdinalIgnoreCase)) { return $full.Substring($rootFull.Length + 1).Replace('\', '/') }
  return $null
}

# ---- 主流程 ----
if (-not (Test-Path -LiteralPath $Root -PathType Container)) { Write-Output "${Root}:0 GIT 目錄不存在"; exit 2 }
$top = Invoke-GitCommand @('rev-parse', '--show-toplevel')
if ($top.Code -ne 0) { Write-Output "${Root}:0 GIT 不是 git 工作目錄或 git 失敗"; exit 2 }
$rootFull = [IO.Path]::GetFullPath($Root).TrimEnd('\')

$autocrlf = (Invoke-GitCommand @('config', '--get', 'core.autocrlf')).Out.Trim().ToLowerInvariant()

# 候選檔:相對 HEAD 有修改的已追蹤檔 + 未追蹤檔;或 -Path 指定
$candidates = New-Object System.Collections.Generic.List[string]
if ($Path) {
  foreach ($raw in (Split-PathArgument $Path)) {
    $rel = Get-RelativeGitPath $raw
    if ($rel) { $candidates.Add($rel) }
  }
} else {
  $hasHead = (Invoke-GitCommand @('rev-parse', '--verify', '-q', 'HEAD')).Code -eq 0
  $diffArgs = if ($hasHead) { @('diff', 'HEAD', '--name-only', '-z') } else { @('diff', '--name-only', '-z') }
  $mod = Invoke-GitCommand $diffArgs
  if ($mod.Code -ne 0) { Write-Output "${Root}:0 GIT git diff 失敗 $($mod.Err.Trim())"; exit 2 }
  foreach ($n in ($mod.Out -split "`0")) { if ($n) { $candidates.Add($n) } }
  $unt = Invoke-GitCommand @('ls-files', '--others', '--exclude-standard', '-z')
  if ($unt.Code -ne 0) { Write-Output "${Root}:0 GIT git ls-files 失敗 $($unt.Err.Trim())"; exit 2 }
  foreach ($n in ($unt.Out -split "`0")) { if ($n) { $candidates.Add($n) } }
}

# 索引資訊:i/ w/ attr/ 欄
$eolInfo = @{}
$ls = Invoke-GitCommand @('ls-files', '--eol', '-z')
if ($ls.Code -ne 0) { Write-Output "${Root}:0 GIT git ls-files --eol 失敗 $($ls.Err.Trim())"; exit 2 }
foreach ($entry in ($ls.Out -split "`0")) {
  if (-not $entry) { continue }
  $tab = $entry.IndexOf("`t")
  if ($tab -lt 0) { continue }
  $meta = $entry.Substring(0, $tab)
  $name = $entry.Substring($tab + 1)
  $iEol = if ($meta -match 'i/(\S+)') { $Matches[1] } else { '' }
  $attr = if ($meta -match 'attr/(.*)$') { $Matches[1].Trim() } else { '' }
  $eolInfo[$name] = @{ Index = $iEol; Attr = $attr }
}

$findings = 0
$checked = 0
foreach ($rel in ($candidates | Sort-Object -Unique)) {
  $full = Join-Path $rootFull ($rel -replace '/', '\')
  if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { continue }
  $work = Get-FileEol $full
  if ($work -eq 'binary') { continue }
  $info = $eolInfo[$rel]
  $checked++
  if ($null -eq $info) {
    if ($work -eq 'mixed') { $findings++; Write-Output "${rel}:0 EOL-MIXED $rel 未追蹤新檔的換行混用 CRLF 與 LF" }
    continue
  }
  if ($info.Index -eq '-text') { continue }
  if ($work -eq 'mixed') {
    if ($info.Index -ne 'mixed') { $findings++; Write-Output "${rel}:0 EOL-MIXED $rel 工作區換行混用 CRLF 與 LF(索引為 $($info.Index))" }
    continue
  }
  if ($work -eq 'none' -or $info.Index -eq 'none' -or $info.Index -eq 'mixed') { continue }
  if ($work -eq $info.Index) { continue }
  $normal = $false
  if ($info.Index -eq 'lf') {
    if ($info.Attr -match 'eol=crlf') { $normal = ($work -eq 'crlf') }
    elseif ($info.Attr -match 'eol=lf') { $normal = ($work -eq 'lf') }
    elseif ($autocrlf -eq 'true') { $normal = ($work -eq 'crlf' -or $work -eq 'lf') }
  }
  if (-not $normal) { $findings++; Write-Output "${rel}:0 EOL-DIFF $rel 工作區換行 $work 與索引 $($info.Index) 不同,且不是 autocrlf/屬性下的正常轉換" }
}

Write-Output ("檢查 {0} 檔:發現 {1} 筆" -f $checked, $findings)
if ($findings -gt 0) { exit 1 }
exit 0
