# test-leftover-process-hook.ps1 -- ..\leftover_process_hook.py 的測試
# 用法:pwsh -NoProfile -File test-leftover-process-hook.ps1 [-HookPath <.py>]
# 全綠 exit 0、有 FAIL exit 1。全程用假行程清單(-ProcessSource)與暫存 StateDir,不查、不啟動、不關閉任何真實行程;結束刪除暫存。
# 用 python -X utf8 執行受測的 .py。
param(
  [string]$HookPath = (Join-Path $PSScriptRoot '..\leftover_process_hook.py'),
  [string]$PythonExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)   # 測試名稱含中文;不依賴主控台碼頁(L173)
$hook = $HookPath
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('leftover-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0

function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}
function New-Proc([string]$Name, [int]$Id, [int]$HoursFromNow, [int64]$Hwnd = 0) {
  return [ordered]@{ Name = $Name; Id = $Id; StartTime = (Get-Date).ToUniversalTime().AddHours($HoursFromNow).ToString('o'); MainWindowHandle = $Hwnd; ParentProcessId = 1 }
}
function Write-Source([string]$File, $Procs) {
  $p = Join-Path $tmp $File
  [IO.File]::WriteAllText($p, (ConvertTo-Json -InputObject @($Procs) -Depth 4), $utf8)
  return $p
}
function Invoke-Hook([string]$Mode, [string]$Json, [string]$StateDir, [string]$Source, [string[]]$Extra = @()) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $PythonExe; $lead = @('-X', 'utf8', $hook)
  foreach ($a in @($lead + @('-Mode', $Mode, '-StateDir', $StateDir, '-ProcessSource', $Source) + $Extra)) { [void]$psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardOutput = $true
  $psi.StandardErrorEncoding = [Text.Encoding]::UTF8
  $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  $p = [System.Diagnostics.Process]::Start($psi)
  $bytes = $utf8.GetBytes($Json)
  $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $p.StandardInput.Close()
  $err = $p.StandardError.ReadToEnd(); $out = $p.StandardOutput.ReadToEnd(); $p.WaitForExit()
  return [pscustomobject]@{ Code = $p.ExitCode; Err = $err; Out = $out }
}
# 一個 case:Start(假的 baseline 清單)→ Stop(假的現況清單)。回傳 Stop 結果;sid 與 StateDir 每 case 獨立。
function Invoke-Case([string]$Tag, $Baseline, $Now) {
  $sd = Join-Path $tmp ('state-' + $Tag)
  $sid = 'sess-' + $Tag
  $null = Invoke-Hook 'Start' ('{"session_id":"' + $sid + '","source":"startup"}') $sd (Write-Source "base-$Tag.json" $Baseline)
  return Invoke-Hook 'Stop' ('{"session_id":"' + $sid + '","stop_hook_active":false}') $sd (Write-Source "now-$Tag.json" $Now)
}

try {
  # ---- L130 Office COM 孤兒 ----
  $r = Invoke-Case 'w1' @() @((New-Proc 'WINWORD' 4242 1 0))
  Assert-That 'L130 反例:session 後啟動、無視窗的 WINWORD → exit 2,stderr 含 PID 4242 與 Stop-Process' ($r.Code -eq 2 -and $r.Err -match 'PID 4242' -and $r.Err -match 'Stop-Process -Id') $r.Err
  $r = Invoke-Case 'w2' @() @((New-Proc 'EXCEL' 4343 1 0))
  Assert-That 'L130 反例:無視窗的 EXCEL 同樣被抓 → exit 2' ($r.Code -eq 2 -and $r.Err -match 'PID 4343') $r.Err
  $r = Invoke-Case 'w3' @() @((New-Proc 'WINWORD' 4444 -1 0))
  Assert-That 'L130 正例:session 前啟動、無視窗的 WINWORD → exit 0' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Case 'w4' @() @((New-Proc 'WINWORD' 4545 1 66666))
  Assert-That 'L130 正例:session 後啟動但有主視窗(使用者自己開的)→ exit 0' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Case 'w5' @() @((New-Proc 'notepad' 4646 1 0))
  Assert-That 'L130 正例:session 後啟動、無視窗但不是 Office 行程 → exit 0' ($r.Code -eq 0 -and -not $r.Err) $r.Err

  # ---- L172 主控台視窗洪水(OpenConsole 爆量)----
  $flood = @(1..25 | ForEach-Object { New-Proc 'OpenConsole' (5000 + $_) 1 0 })
  $r = Invoke-Case 'c1' @() $flood
  Assert-That 'L172 反例:session 後新增 25 個 OpenConsole(爆量)→ exit 2,stderr 含 OpenConsole 與 PID 5001' ($r.Code -eq 2 -and $r.Err -match 'OpenConsole' -and $r.Err -match 'PID 5001') $r.Err
  $few = @(1..3 | ForEach-Object { New-Proc 'OpenConsole' (5100 + $_) 1 0 })
  $r = Invoke-Case 'c2' @() $few
  Assert-That 'L172 正例:session 後只新增 3 個 OpenConsole(使用者自己的分頁量級)→ exit 0' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Case 'c4' @() @(1..20 | ForEach-Object { New-Proc 'OpenConsole' (5300 + $_) 1 0 })
  Assert-That 'L172 邊界:剛好 20 個 session 後啟動的 OpenConsole → 要報(exit 2)' ($r.Code -eq 2 -and $r.Err -match 'OpenConsole') $r.Err
  $r = Invoke-Case 'c5' @() @(1..19 | ForEach-Object { New-Proc 'OpenConsole' (5400 + $_) 1 0 })
  Assert-That 'L172 邊界:19 個 session 後啟動的 OpenConsole → 不報(exit 0)' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $oldFlood =@(1..25 | ForEach-Object { New-Proc 'OpenConsole' (5200 + $_) -1 0 })
  $r = Invoke-Case 'c3' @() $oldFlood
  Assert-That 'L172 正例:25 個 OpenConsole 但都是 session 前就在 → exit 0' ($r.Code -eq 0 -and -not $r.Err) $r.Err

  # ---- -ConsoleBurst 的解析(比照 .NET int.TryParse:解析失敗就用預設 20)----
  function Invoke-BurstCase([string]$Tag, [string]$Burst, [int]$Count) {
    $sd = Join-Path $tmp ('state-' + $Tag); $sid = 'sess-' + $Tag
    $null = Invoke-Hook 'Start' ('{"session_id":"' + $sid + '","source":"startup"}') $sd (Write-Source "base-$Tag.json" @())
    $now = @(1..$Count | ForEach-Object { New-Proc 'OpenConsole' (8000 + $_) 1 0 })
    return Invoke-Hook 'Stop' ('{"session_id":"' + $sid + '","stop_hook_active":false}') $sd (Write-Source "now-$Tag.json" $now) @('-ConsoleBurst', $Burst)
  }
  $r = Invoke-BurstCase 'b1' '5' 6
  Assert-That '-ConsoleBurst 5:6 個 OpenConsole → 報(exit 2)' ($r.Code -eq 2 -and $r.Err -match 'OpenConsole') $r.Err
  $r = Invoke-BurstCase 'b2' '5' 4
  Assert-That '-ConsoleBurst 5:4 個 OpenConsole → 不報(exit 0)' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-BurstCase 'b3' 'abc' 12
  Assert-That '-ConsoleBurst abc(不是數字)→ 用預設 20,12 個不報' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-BurstCase 'b4' '1_0' 12
  Assert-That '-ConsoleBurst 1_0(底線不是合法整數)→ 用預設 20,12 個不報' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-BurstCase 'b5' '99999999999' 25
  Assert-That '-ConsoleBurst 99999999999(超過 32 位元)→ 用預設 20,25 個要報' ($r.Code -eq 2 -and $r.Err -match 'OpenConsole') $r.Err

  # ---- 通用行為 ----
  $leak = @((New-Proc 'WINWORD' 7001 1 0))
  $sd = Join-Path $tmp 'state-g1'
  $null = Invoke-Hook 'Start' '{"session_id":"g1","source":"startup"}' $sd (Write-Source 'base-g1.json' @())
  $src = Write-Source 'now-g1.json' $leak
  $r = Invoke-Hook 'Stop' '{"session_id":"g1","stop_hook_active":true}' $sd $src
  Assert-That 'stop_hook_active=true → exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r1 = Invoke-Hook 'Stop' '{"session_id":"g1","stop_hook_active":false}' $sd $src
  $r2 = Invoke-Hook 'Stop' '{"session_id":"g1","stop_hook_active":false}' $sd $src
  Assert-That '同一 PID 第 1 次 Stop 報(exit 2)、第 2 次不再報(exit 0)' ($r1.Code -eq 2 -and $r2.Code -eq 0 -and -not $r2.Err) "$($r1.Code)/$($r2.Code)"
  $src2 = Write-Source 'now-g1b.json' @($leak + (New-Proc 'WINWORD' 7002 1 0))
  $r3 = Invoke-Hook 'Stop' '{"session_id":"g1","stop_hook_active":false}' $sd $src2
  Assert-That '提醒過 PID 7001 之後出現新 PID 7002 → 只報 7002' ($r3.Code -eq 2 -and $r3.Err -match 'PID 7002' -and $r3.Err -notmatch 'PID 7001') $r3.Err

  # resume / compact 不覆蓋既有狀態檔;startup 會覆蓋
  $sd = Join-Path $tmp 'state-g2'
  $null = Invoke-Hook 'Start' '{"session_id":"g2","source":"startup"}' $sd (Write-Source 'base-g2a.json' @((New-Proc 'a' 11 -1)))
  $stateFile = Join-Path $sd 'g2.json'
  $before = [IO.File]::ReadAllText($stateFile)
  Start-Sleep -Milliseconds 1100
  $null = Invoke-Hook 'Start' '{"session_id":"g2","source":"resume"}' $sd (Write-Source 'base-g2b.json' @((New-Proc 'b' 22 -1)))
  Assert-That 'Start source=resume 且狀態檔已存在 → 不覆蓋' ([IO.File]::ReadAllText($stateFile) -eq $before)
  $null = Invoke-Hook 'Start' '{"session_id":"g2","source":"compact"}' $sd (Write-Source 'base-g2c.json' @((New-Proc 'c' 33 -1)))
  Assert-That 'Start source=compact 且狀態檔已存在 → 不覆蓋' ([IO.File]::ReadAllText($stateFile) -eq $before)
  $null = Invoke-Hook 'Start' '{"session_id":"g2","source":"startup"}' $sd (Write-Source 'base-g2d.json' @((New-Proc 'd' 44 -1)))
  Assert-That 'Start source=startup → 覆蓋(PID 44 進了新狀態檔)' ([IO.File]::ReadAllText($stateFile) -match '44' -and [IO.File]::ReadAllText($stateFile) -ne $before)
  $r = Invoke-Hook 'Start' '{"session_id":"g3","source":"startup"}' (Join-Path $tmp 'state-g3') (Write-Source 'base-g3.json' @())
  Assert-That 'Start 模式 stdout 與 stderr 皆空(SessionStart 的 stdout 會進 context)' ($r.Code -eq 0 -and -not $r.Out -and -not $r.Err) "$($r.Out)|$($r.Err)"

  # 狀態檔不存在 / stdin 異常 → exit 0 且 stderr 空
  $r = Invoke-Hook 'Stop' '{"session_id":"no-such-session","stop_hook_active":false}' (Join-Path $tmp 'state-none') $src
  Assert-That '狀態檔不存在 → exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Hook 'Stop' '' (Join-Path $tmp 'state-none') $src
  Assert-That 'stdin 空 → exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Hook 'Stop' 'not json at all' (Join-Path $tmp 'state-none') $src
  Assert-That 'stdin 非 JSON → exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
  $r = Invoke-Hook 'Bogus' '{"session_id":"g1","stop_hook_active":false}' $sd $src
  Assert-That '-Mode Bogus → exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) "$($r.Code)|$($r.Err)"
  $r = Invoke-Hook 'Start' 'not json at all' (Join-Path $tmp 'state-none') $src
  Assert-That 'Start 模式 stdin 非 JSON → exit 0 且 stderr 空' ($r.Code -eq 0 -and -not $r.Err) $r.Err
}
finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output "SUMMARY: pass=$($script:pass) fail=$($script:fail)"
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
