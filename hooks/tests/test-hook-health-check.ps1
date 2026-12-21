# test-hook-health-check.ps1 -- ..\hook-health-check.ps1 的測試
# 用法:pwsh -NoProfile -File test-hook-health-check.ps1
# 全綠 exit 0、有 FAIL exit 1。全程用暫存的假 settings.json,不讀、不改正式設定;結束刪除暫存。
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$hook = Join-Path $PSScriptRoot '..\hook-health-check.ps1'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('hook-health-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0

function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}
function New-Settings([string]$File, $Hooks) {
  $p = Join-Path $tmp $File
  [IO.File]::WriteAllText($p, (ConvertTo-Json -InputObject ([ordered]@{ hooks = $Hooks }) -Depth 8), $utf8)
  return $p
}
function New-HookGroup([string]$Command, [string[]]$HookArgs) {
  return [ordered]@{ hooks = @([ordered]@{ type = 'command'; command = $Command; args = @($HookArgs) }) }
}
function Invoke-Hook([string]$SettingsFile, [string]$Stdin = '{"session_id":"t","source":"startup"}') {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'pwsh'
  foreach ($a in @('-NoProfile', '-File', $hook, '-SettingsPath', $SettingsFile)) { [void]$psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardOutput = $true
  $psi.StandardOutputEncoding = [Text.Encoding]::UTF8; $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
  $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  $p = [System.Diagnostics.Process]::Start($psi)
  $bytes = $utf8.GetBytes($Stdin)
  $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $p.StandardInput.Close()
  $out = $p.StandardOutput.ReadToEnd(); $err = $p.StandardError.ReadToEnd(); $p.WaitForExit()
  return [pscustomobject]@{ Code = $p.ExitCode; Out = $out; Err = $err }
}

try {
  $realExe = (Get-Command pwsh -CommandType Application | Select-Object -First 1).Source
  $realScript = Join-Path $tmp 'real_hook.py'
  [IO.File]::WriteAllText($realScript, '# stub', $utf8)
  $goneExe = Join-Path $tmp 'no-such-dir\python.exe'
  $goneScript = Join-Path $tmp 'no_such_hook.py'

  # ---- 全部存在 → 不輸出 ----
  $s = New-Settings 'ok.json' ([ordered]@{ PreToolUse = @((New-HookGroup $realExe @('-X', 'utf8', $realScript)), (New-HookGroup 'pwsh' @('-NoProfile', '-File', $realScript))) })
  $r = Invoke-Hook $s
  Assert-That '執行檔與腳本都存在 → exit 0,stdout 與 stderr 皆空' ($r.Code -eq 0 -and -not $r.Out -and -not $r.Err) "$($r.Out)|$($r.Err)"

  # ---- 直譯器不存在(本檔要抓的主要情況)----
  $s = New-Settings 'gone-exe.json' ([ordered]@{ PreToolUse = @((New-HookGroup $goneExe @('-X', 'utf8', $realScript))) })
  $r = Invoke-Hook $s
  $j = $null; try { $j = $r.Out | ConvertFrom-Json -ErrorAction Stop } catch { }
  Assert-That '直譯器絕對路徑不存在 → exit 0,stdout 是合法 JSON' ($r.Code -eq 0 -and $null -ne $j) $r.Out
  Assert-That '直譯器不存在 → systemMessage 含缺少的路徑' ($null -ne $j -and ([string]$j.systemMessage).Contains($goneExe)) $r.Out
  Assert-That '直譯器不存在 → hookSpecificOutput.hookEventName 是 SessionStart' ($null -ne $j -and $j.hookSpecificOutput.hookEventName -eq 'SessionStart') $r.Out
  Assert-That '直譯器不存在 → additionalContext 含缺少的路徑與轉告要求' ($null -ne $j -and ([string]$j.hookSpecificOutput.additionalContext).Contains($goneExe) -and ([string]$j.hookSpecificOutput.additionalContext).Contains('轉告使用者')) $r.Out

  # ---- 腳本不存在 ----
  $s = New-Settings 'gone-script.json' ([ordered]@{ Stop = @((New-HookGroup $realExe @('-X', 'utf8', $goneScript, '-Mode', 'Stop'))) })
  $r = Invoke-Hook $s
  Assert-That 'args 裡的 .py 腳本不存在 → 輸出含該腳本路徑' ($r.Code -eq 0 -and $r.Out.Contains(($goneScript -replace '\\', '\\'))) $r.Out

  # ---- PATH 找不到的指令 ----
  $s = New-Settings 'gone-cmd.json' ([ordered]@{ Stop = @((New-HookGroup 'no-such-interpreter-zzz' @($realScript))) })
  $r = Invoke-Hook $s
  Assert-That 'command 不是絕對路徑且 PATH 找不到 → 輸出含該指令名' ($r.Code -eq 0 -and $r.Out.Contains('no-such-interpreter-zzz')) $r.Out

  # ---- 同一個缺檔被多個 hook 引用 → 只列一次,數量正確 ----
  $s = New-Settings 'dup.json' ([ordered]@{ PreToolUse = @((New-HookGroup $goneExe @($realScript)), (New-HookGroup $goneExe @($realScript))); Stop = @((New-HookGroup $goneExe @($goneScript))) })
  $r = Invoke-Hook $s
  $j = $null; try { $j = $r.Out | ConvertFrom-Json -ErrorAction Stop } catch { }
  $msg = if ($null -ne $j) { [string]$j.systemMessage } else { '' }
  Assert-That '同一個缺檔重複出現 → 去重後共 2 項(1 個執行檔、1 個腳本)' ($msg.Contains('有 2 個 hook') -and ([regex]::Matches($msg, [regex]::Escape($goneExe))).Count -eq 1) $msg

  # ---- args 裡不是腳本的絕對路徑(例如 log 檔)不檢查 ----
  $s = New-Settings 'log-arg.json' ([ordered]@{ Stop = @((New-HookGroup $realExe @($realScript, '-HitsLog', (Join-Path $tmp 'not-yet-created.jsonl')))) })
  $r = Invoke-Hook $s
  Assert-That 'args 裡不是 .py/.ps1 的絕對路徑不存在 → 不警告' ($r.Code -eq 0 -and -not $r.Out) $r.Out

  # ---- fail-open ----
  $r = Invoke-Hook (Join-Path $tmp 'no-such-settings.json')
  Assert-That 'settings 檔不存在 → exit 0 且不輸出' ($r.Code -eq 0 -and -not $r.Out -and -not $r.Err) "$($r.Out)|$($r.Err)"
  $bad = Join-Path $tmp 'bad.json'; [IO.File]::WriteAllText($bad, '{', $utf8)
  $r = Invoke-Hook $bad
  Assert-That 'settings 是壞 JSON → exit 0 且不輸出' ($r.Code -eq 0 -and -not $r.Out -and -not $r.Err) "$($r.Out)|$($r.Err)"
  $s = New-Settings 'no-hooks.json' $null
  $r = Invoke-Hook $s
  Assert-That 'settings 沒有 hooks → exit 0 且不輸出' ($r.Code -eq 0 -and -not $r.Out -and -not $r.Err) "$($r.Out)|$($r.Err)"
  $s = New-Settings 'ok2.json' ([ordered]@{ PreToolUse = @((New-HookGroup $realExe @($realScript))) })
  $r = Invoke-Hook $s ''
  Assert-That 'stdin 空 → 照常檢查,全部存在時不輸出' ($r.Code -eq 0 -and -not $r.Out -and -not $r.Err) "$($r.Out)|$($r.Err)"

  # ---- 正式 settings.json 現況:不應該有缺檔 ----
  $r = Invoke-Hook 'C:\Users\USER\.claude\settings.json'
  Assert-That '正式 settings.json 現況 → 沒有缺檔(不輸出)' ($r.Code -eq 0 -and -not $r.Out) $r.Out
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output "SUMMARY: pass=$($script:pass) fail=$($script:fail)"
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
