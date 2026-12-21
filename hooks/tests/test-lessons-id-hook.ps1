# test-lessons-id-hook.ps1 — lessons-id-hook.ps1 的測試(測上一層的 ..\lessons-id-hook.ps1,搭配 ..\..\scripts\check-lessons-ids.ps1)
# 用法:pwsh -NoProfile -File test-lessons-id-hook.ps1
# 全綠 exit 0、有 FAIL exit 1。只用暫存夾具(不讀也不寫真實的 41-lessons.md),結束時刪除。
# 斷言只比對 ASCII(DUP:3x2 之類的鍵名與 exit code),不受主控台碼頁影響。
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)   # 測試名稱含中文;不依賴主控台碼頁(此機器 cp950,見 41-lessons L173)
$here = $PSScriptRoot
$checker = Join-Path $here '..\..\scripts\check-lessons-ids.ps1'
$hook = Join-Path $here '..\lessons-id-hook.ps1'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('hook-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0

function Write-Fixture([string]$Name, [string[]]$Lines) {
  $p = Join-Path $tmp $Name
  [IO.File]::WriteAllText($p, (($Lines -join "`n") + "`n"), $utf8)
  return $p
}
function Get-Body([string]$Tag) { return @("- 任務:$Tag", '- 症狀:x', '- 根因:x', '- 規則缺口:x', '- 教訓:x', '- 證據:x') }
function Invoke-Hook([string]$Json, [string]$LessonsPath, [string]$ArchivePath, [string]$HookPath = $hook, [string]$BaselinePath = '', [switch]$Defaults) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'pwsh'
  $hookArgs = @('-NoProfile', '-File', $HookPath)
  if (-not $Defaults) { $hookArgs += @('-Checker', $checker) }   # -Defaults:正式掛載時不帶 -Checker,走腳本旁邊的 check-lessons-ids.ps1
  if ($BaselinePath) { $hookArgs += @('-Baseline', $BaselinePath) }
  $hookArgs += @('-Lessons', $LessonsPath, '-Archive', $ArchivePath)
  foreach ($a in $hookArgs) { [void]$psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardOutput = $true
  $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
  $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  $p = [System.Diagnostics.Process]::Start($psi)
  $bytes = $utf8.GetBytes($Json)
  $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $p.StandardInput.Close()
  $err = $p.StandardError.ReadToEnd(); [void]$p.StandardOutput.ReadToEnd(); $p.WaitForExit()
  return [pscustomobject]@{ Code = $p.ExitCode; Err = $err }
}
function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}

try {
  $arch = Write-Fixture 'archive.md' (@('## L1 | 2026-01-01 | archived') + (Get-Body 'a'))
  $clean = @('# header', '## L2 | 2026-01-02 | two') + (Get-Body 'b') + @('', '## L3 | 2026-01-03 | three') + (Get-Body 'c')
  $dupFix = Write-Fixture 'hook-dup.md' ($clean + @('', '## L3 | 2026-01-04 | three again') + (Get-Body 'd'))
  $okFix = Write-Fixture 'hook-ok.md' $clean
  $blOther = Write-Fixture 'bl-other.txt' @('# known', 'DUP:99x2')   # Baseline 只列別的鍵:夾具的 DUP:3x2 仍是「新」違規
  $blKnown = Write-Fixture 'bl-known.txt' @('# known', 'DUP:3x2')    # Baseline 列了夾具的 DUP:3x2:視為已知舊帳

  $lessonsPathInJson = 'C:\\Users\\USER\\.claude\\harness\\41-lessons.md'
  $editJson = '{"tool_name":"Edit","tool_input":{"file_path":"' + $lessonsPathInJson + '","old_string":"a","new_string":"b"}}'
  $bashJson = '{"tool_name":"Bash","tool_input":{"command":"cat >> /c/Users/USER/.claude/harness/41-lessons.md <<EOF\n## L3 | x\nEOF"}}'
  $otherJson = '{"tool_name":"Edit","tool_input":{"file_path":"C:\\Users\\USER\\notes.md","old_string":"a","new_string":"b"}}'
  $zhJson = '{"tool_name":"Write","tool_input":{"file_path":"' + $lessonsPathInJson + '","content":"中文字緊接雙引號:\"測試\" 與 \\反斜線"}}'

  $r = Invoke-Hook $editJson $dupFix $arch -BaselinePath $blOther
  Assert-That 'H1 Edit 41-lessons.md + 新重號(Baseline 不含它)→ exit 2,stderr 含 DUP:3x2' ($r.Code -eq 2 -and $r.Err -match 'DUP:3x2') $r.Err
  $r = Invoke-Hook $bashJson $dupFix $arch
  Assert-That 'H2 Bash 追加到 41-lessons.md + 新重號 → exit 2' ($r.Code -eq 2) $r.Err
  $r = Invoke-Hook $otherJson $dupFix $arch
  Assert-That 'H3 Edit 別的檔(即使 41-lessons 有違規)→ exit 0' ($r.Code -eq 0) $r.Err
  $r = Invoke-Hook $editJson $okFix $arch
  Assert-That 'H4 Edit 41-lessons.md + 乾淨 → exit 0' ($r.Code -eq 0) $r.Err
  $r = Invoke-Hook 'not json at all' $dupFix $arch
  Assert-That 'H5 stdin 不是 JSON → exit 0(fail-open)' ($r.Code -eq 0) $r.Err
  $r = Invoke-Hook $zhJson $dupFix $arch
  Assert-That 'H6 payload 含中文與跳脫字元仍解析 → 照常 exit 2' ($r.Code -eq 2 -and $r.Err -match 'DUP:3x2') $r.Err

  # H7 部署版型:hooks 夾只有 hook、scripts 夾只有 checker、旁邊沒有 Baseline 檔;不能因為 Baseline 缺檔就靜默放行
  $deploy = Join-Path $tmp 'deploy'
  New-Item -ItemType Directory -Path (Join-Path $deploy 'hooks'), (Join-Path $deploy 'scripts') | Out-Null
  Copy-Item -LiteralPath $checker -Destination (Join-Path $deploy 'scripts')
  Copy-Item -LiteralPath $hook -Destination (Join-Path $deploy 'hooks')
  $r = Invoke-Hook $editJson $dupFix $arch -HookPath (Join-Path $deploy 'hooks\lessons-id-hook.ps1') -Defaults
  Assert-That 'H7 部署版型(沒有 Baseline 檔)+ 新重號 → 仍 exit 2,stderr 含 DUP:3x2' ($r.Code -eq 2 -and $r.Err -match 'DUP:3x2') $r.Err

  # H8 Baseline 生效:已知重號只回報不擋
  $r = Invoke-Hook $editJson $dupFix $arch -BaselinePath $blKnown
  Assert-That 'H8 Baseline 內的已知重號 → exit 0' ($r.Code -eq 0) $r.Err
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output "SUMMARY: pass=$($script:pass) fail=$($script:fail)"
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
