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
function Stop-Payload([string]$Text, [bool]$Active = $false) {
  return (@{ session_id = 's1'; cwd = 'C:\work'; stop_hook_active = $Active; last_assistant_message = $Text } | ConvertTo-Json -Compress)
}
function Cmd-Payload([string]$Cmd, [string]$Tool = 'Bash') {
  return (@{ session_id = 's1'; cwd = 'C:\work'; tool_name = $Tool; tool_input = @{ command = $Cmd } } | ConvertTo-Json -Compress)
}
function Assert-Bang([string]$Name, [string]$Text, [bool]$Expect) {
  $r = Invoke-Hook 'Bang' (Stop-Payload $Text)
  if ($Expect) { Assert-That "$Name [hit]" ($r.Code -eq 2 -and $r.Err -match 'L67' -and $r.Err -match 'fenced bash' -and -not $r.Out.Trim()) "code=$($r.Code) err=$($r.Err)" }
  else { Assert-That "$Name [no hit]" ($r.Code -eq 0 -and -not $r.Err.Trim() -and -not $r.Out.Trim()) "code=$($r.Code) err=$($r.Err)" }
}

try {
  # ---- Bang ----
  Assert-Bang 'line-start !Get-ChildItem' "請執行:`n!Get-ChildItem C:\x`n謝謝" $true
  Assert-Bang 'indented !Set-Location' "  !Set-Location C:\x" $true
  Assert-Bang 'backtick inline !New-Item' '請輸入 `!New-Item x` 建立檔案' $true
  Assert-Bang '!$env: line' '!$env:PATH' $true
  # fenced:bash/無語言區塊裡行首 !cmdlet 命中(那就是要貼的 ! 指令);powershell 區塊視為程式碼範例不命中
  Assert-Bang 'fenced bash with !Get-' "試試:`n``````bash`n!Get-ChildItem .`n``````" $true
  Assert-Bang 'fenced plain with !Get-' ("試試:`n``````" + "`n!Remove-Item x`n``````") $true
  Assert-Bang 'fenced powershell skipped' "範例:`n``````powershell`n!Test-Path x`n``````" $false
  Assert-Bang '!important' "a { color: red !important; }`n!important 是 CSS 關鍵字" $false
  Assert-Bang 'a != b' 'if a != b then stop' $false
  Assert-Bang 'chinese exclamation' '太好了!Get 到了' $false
  Assert-Bang 'chinese exclamation 2' "太好了!Get-ChildItem 這個詞" $false
  Assert-Bang 'bash ! command, no cmdlet' '!git status' $false
  Assert-Bang 'lowercase after dash' '!get-childitem x' $false

  # stop_hook_active
  $r = Invoke-Hook 'Bang' (Stop-Payload '!Get-ChildItem x' $true)
  Assert-That 'stop_hook_active skip' ($r.Code -eq 0 -and -not $r.Err.Trim())

  # transcript fallback:沒有 last_assistant_message 時讀檔尾最後一筆 assistant text
  $trLines = @(
    (@{ type = 'assistant'; message = @{ role = 'assistant'; content = @(@{ type = 'text'; text = '!Get-Process' }) } } | ConvertTo-Json -Compress -Depth 6),
    (@{ type = 'user'; message = @{ role = 'user'; content = 'hi' } } | ConvertTo-Json -Compress -Depth 6),
    (@{ type = 'assistant'; message = @{ role = 'assistant'; content = @(@{ type = 'text'; text = '好了,沒有指令。' }) } } | ConvertTo-Json -Compress -Depth 6))
  $tr1 = Write-Text 'tr-clean.jsonl' (($trLines -join "`n") + "`n")
  $r = Invoke-Hook 'Bang' (@{ session_id = 's1'; cwd = 'C:\work'; transcript_path = $tr1 } | ConvertTo-Json -Compress)
  Assert-That 'transcript fallback: only last assistant counts' ($r.Code -eq 0 -and -not $r.Err.Trim()) $r.Err
  $tr2 = Write-Text 'tr-bad.jsonl' (($trLines[1], $trLines[0]) -join "`n")
  $r = Invoke-Hook 'Bang' (@{ session_id = 's1'; cwd = 'C:\work'; transcript_path = $tr2 } | ConvertTo-Json -Compress)
  Assert-That 'transcript fallback: hit' ($r.Code -eq 2 -and $r.Err -match 'L142') "code=$($r.Code) err=$($r.Err)"
  $r = Invoke-Hook 'Bang' (@{ session_id = 's1'; cwd = 'C:\work'; transcript_path = (Join-Path $tmp 'nope.jsonl') } | ConvertTo-Json -Compress)
  Assert-That 'transcript missing ok' ($r.Code -eq 0)

  # 隔離
  $r = Invoke-Hook 'Bang' (@{ session_id = 's1'; cwd = 'C:\x\eval-cwd\y'; last_assistant_message = '!Get-ChildItem' } | ConvertTo-Json -Compress)
  Assert-That 'isolation skip' ($r.Code -eq 0 -and -not $r.Err.Trim())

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

  # ---- 壞輸入 / 未知 Mode ----
  foreach ($m in @('Bang', 'Unlock')) {
    $r = Invoke-Hook $m '{bad json'
    Assert-That "bad json $m" ($r.Code -eq 0 -and -not $r.Out.Trim() -and -not $r.Err.Trim())
    $r = Invoke-Hook $m ''
    Assert-That "empty stdin $m" ($r.Code -eq 0 -and -not $r.Out.Trim())
    $r = Invoke-Hook $m ''
    Assert-That "邊界 空 stdin $m 無 Traceback" ($r.Code -eq 0 -and $r.Err -notmatch 'Traceback') $r.Err
    $r = Invoke-Hook $m '{'
    Assert-That "邊界 壞 JSON '{' $m 無 Traceback" ($r.Code -eq 0 -and -not $r.Out.Trim() -and $r.Err -notmatch 'Traceback') $r.Err
  }
  foreach ($m in @('Foo', 'bang', '')) {
    $r = Invoke-Hook $m (Stop-Payload '!Get-ChildItem x')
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
  Assert-That 'hits log has bang + unlock lines' ($hooks -contains 'repeat-mistake-bang' -and $hooks -contains 'repeat-mistake-unlock' -and $hooks -notcontains 'BAD') ($hooks -join ',')

  # ---- cp950 子行程 + 奇數個中文字 ----
  $r = Invoke-Hook 'Bang' (Stop-Payload "請在視窗輸入:`n!Get-ChildItem 測試中") $true
  Assert-That 'cp950 child Bang: exit 2' ($r.Code -eq 2) "code=$($r.Code) err=$($r.Err)"
  Assert-That 'cp950 child Bang: stderr no mojibake' ($r.Err -match '重複|fenced bash' -and $r.Err -match '桌面 app 的 Code 分頁' -and $r.Err.IndexOf([char]0xFFFD) -lt 0 -and $r.Err -match '!Get-ChildItem 測試中') $r.Err
  $r = Invoke-Hook 'Bang' (Stop-Payload "太好了!Get 到了測試中") $true
  Assert-That 'cp950 child Bang: chinese bang-less no hit' ($r.Code -eq 0) "code=$($r.Code) err=$($r.Err)"
  $r = Invoke-Hook 'Unlock' (Cmd-Payload 'rm C:\測試中\.unlock') $true
  $ok = $false
  if ($r.Out.Trim()) { $ctx = ([System.Text.Json.JsonDocument]::Parse($r.Out.Trim())).RootElement.GetProperty('hookSpecificOutput').GetProperty('additionalContext').GetString(); $ok = ($ctx -match '所有對話共用的全域鎖' -and $ctx.IndexOf([char]0xFFFD) -lt 0) }
  Assert-That 'cp950 child Unlock: json + chinese ok' ($r.Code -eq 0 -and $ok) "code=$($r.Code) out=$($r.Out)"
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output ("--- pass=$script:pass fail=$script:fail")
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
