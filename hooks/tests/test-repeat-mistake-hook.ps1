# test-repeat-mistake-hook.ps1 -- ..\repeat_mistake_hook.py 的測試
# 用法:pwsh -NoProfile -File test-repeat-mistake-hook.ps1   全綠 exit 0、有 FAIL exit 1
# 測資 JSON 存 $env:TEMP 隨機子目錄(結束刪除),經 stdin 餵入;含 chcp 950 子行程的中文 payload(奇數個中文字,L254、L226)。
# -HookPath:受測腳本;預設 ..\repeat_mistake_hook.py(用 python 執行)
param([string]$HookPath = '')
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
if (-not $HookPath) { $HookPath = Join-Path $PSScriptRoot '..\repeat_mistake_hook.py' }
$hook = (Resolve-Path $HookPath).Path
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path $env:TEMP ('repeat-mistake-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0
$hits = Join-Path $tmp 'hits.jsonl'

function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}
function Write-Text([string]$Name, [string]$Text) { $p = Join-Path $tmp $Name; [IO.File]::WriteAllText($p, $Text, $utf8); return $p }

function Invoke-Hook([string]$Mode, [string]$Json, [bool]$Cp950 = $false) {
  $in = Write-Text ('in-' + [guid]::NewGuid().ToString('N').Substring(0, 6) + '.json') $Json
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = $utf8; $psi.StandardErrorEncoding = $utf8; $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  if ($Cp950) {
    $psi.FileName = 'cmd.exe'
    $launchCmd = '"' + $pyExe + '" -X utf8 "' + $hook + '"'
    $line = 'chcp 950 >nul & ' + $launchCmd + ' -Mode ' + $Mode + ' -HitsLog "' + $hits + '" < "' + $in + '"'
    $psi.Arguments = '/d /s /c "' + $line + '"'
  } else {
    $psi.FileName = $pyExe; $launchArgs = @('-X', 'utf8', $hook)
    foreach ($a in ($launchArgs + @('-Mode', $Mode, '-HitsLog', $hits))) { [void]$psi.ArgumentList.Add($a) }
    $psi.RedirectStandardInput = $true
  }
  $proc = [System.Diagnostics.Process]::Start($psi)
  if (-not $Cp950) { $b = $utf8.GetBytes($Json); $proc.StandardInput.BaseStream.Write($b, 0, $b.Length); $proc.StandardInput.Close() }
  $so = $proc.StandardOutput.ReadToEnd(); $se = $proc.StandardError.ReadToEnd(); $proc.WaitForExit()
  return [pscustomobject]@{ Code = $proc.ExitCode; Out = $so; Err = $se }
}
function Cmd-Payload([string]$Cmd, [string]$Tool = 'Bash') {
  return (@{ session_id = 's1'; cwd = 'C:\work'; tool_name = $Tool; tool_input = @{ command = $Cmd } } | ConvertTo-Json -Compress)
}
try {
  # ---- Unlock ----
  foreach ($c in @('rm C:\x\.unlock', 'del .unlock', 'Remove-Item C:\x\.unlock -Force', 'ri .unlock', 'unlink .unlock')) {
    $r = Invoke-Hook 'Unlock' (Cmd-Payload $c)
    $ok = $false
    if ($r.Code -eq 0 -and $r.Out.Trim()) {
      $h = ([System.Text.Json.JsonDocument]::Parse($r.Out.Trim())).RootElement.GetProperty('hookSpecificOutput')
      $ok = ($h.GetProperty('hookEventName').GetString() -eq 'PreToolUse' -and $h.GetProperty('additionalContext').GetString() -match 'list_sessions' -and $h.GetProperty('additionalContext').GetString() -match 'L251' -and
        -not $r.Out.Contains('permissionDecision'))
    }
    Assert-That "unlock delete [$c]" $ok "code=$($r.Code) out=$($r.Out)"
  }
  $r = Invoke-Hook 'Unlock' (Cmd-Payload 'New-Item .unlock' 'PowerShell')
  Assert-That 'create .unlock silent' ($r.Code -eq 0 -and -not $r.Out.Trim())
  $r = Invoke-Hook 'Unlock' (Cmd-Payload 'rm foo.txt')
  Assert-That 'delete without .unlock silent' ($r.Code -eq 0 -and -not $r.Out.Trim())
  $r = Invoke-Hook 'Unlock' (Cmd-Payload 'ls C:\x\.unlock; cat .unlock')
  Assert-That 'read .unlock silent' ($r.Code -eq 0 -and -not $r.Out.Trim())

  # 隔離與快速路徑:大小寫不分;JSON 用 \u002e 跳脫的點也要認得
  $r = Invoke-Hook 'Unlock' (@{ session_id = 's1'; cwd = 'C:\x\eval-cwd\y'; tool_name = 'Bash'; tool_input = @{ command = 'rm .unlock' } } | ConvertTo-Json -Compress)
  Assert-That 'isolation skip' ($r.Code -eq 0 -and -not $r.Out.Trim())
  $r = Invoke-Hook 'Unlock' (Cmd-Payload 'rm C:\x\.UNLOCK')
  Assert-That 'uppercase .UNLOCK still hits' ($r.Out -match 'L251') $r.Out
  $r = Invoke-Hook 'Unlock' '{"session_id":"s1","cwd":"C:\\work","tool_name":"Bash","tool_input":{"command":"rm \u002eunlock"}}'
  Assert-That 'escaped \u002eunlock still hits' ($r.Out -match 'L251') $r.Out
  $r = Invoke-Hook 'Unlock' '{"session_id":"s1","cwd":"C:\\work","tool_name":"Bash","tool_input":{"command":"rm .unloc\u212a"}}'
  Assert-That 'escaped U+212A still hits' ($r.Out -match 'L251') $r.Out

  # ---- 壞輸入 / 未知 Mode ----
  foreach ($m in @('Unlock')) {
    $r = Invoke-Hook $m '{bad json'
    Assert-That "bad json $m" ($r.Code -eq 0 -and -not $r.Out.Trim() -and -not $r.Err.Trim())
    $r = Invoke-Hook $m ''
    Assert-That "empty stdin $m" ($r.Code -eq 0 -and -not $r.Out.Trim())
    $r = Invoke-Hook $m ''
    Assert-That "邊界 空 stdin $m 無 Traceback" ($r.Code -eq 0 -and $r.Err -notmatch 'Traceback') $r.Err
    $r = Invoke-Hook $m '{'
    Assert-That "邊界 壞 JSON '{' $m 無 Traceback" ($r.Code -eq 0 -and -not $r.Out.Trim() -and $r.Err -notmatch 'Traceback') $r.Err
  }
  foreach ($m in @('Foo', 'Bang', 'unlock', '')) {
    $r = Invoke-Hook $m (Cmd-Payload 'rm .unlock')
    Assert-That "unknown mode [$m]" ($r.Code -eq 0 -and -not $r.Out.Trim() -and -not $r.Err.Trim())
  }

  # ---- hits log ----
  $logLines = @(Get-Content -LiteralPath $hits -Encoding UTF8)
  $hooks = @()
  foreach ($ln in $logLines) {
    $e = ([System.Text.Json.JsonDocument]::Parse($ln)).RootElement
    $hooks += $e.GetProperty('hook').GetString()
    if ($e.GetProperty('session_id').GetString() -ne 's1' -or -not $e.GetProperty('ts').GetString() -or -not $e.GetProperty('detail').GetString()) { $hooks += 'BAD' }
  }
  Assert-That 'hits log has unlock lines' ($hooks -contains 'repeat-mistake-unlock' -and $hooks -notcontains 'BAD') ($hooks -join ',')

  # ---- cp950 子行程 + 奇數個中文字 ----
  $r = Invoke-Hook 'Unlock' (Cmd-Payload 'rm C:\測試中\.unlock') $true
  $ok = $false
  if ($r.Out.Trim()) { $ctx = ([System.Text.Json.JsonDocument]::Parse($r.Out.Trim())).RootElement.GetProperty('hookSpecificOutput').GetProperty('additionalContext').GetString(); $ok = ($ctx -match '所有對話共用的全域鎖' -and $ctx.IndexOf([char]0xFFFD) -lt 0) }
  Assert-That 'cp950 child Unlock: json + chinese ok' ($r.Code -eq 0 -and $ok) "code=$($r.Code) out=$($r.Out)"
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output ("--- pass=$script:pass fail=$script:fail")
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
