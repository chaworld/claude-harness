#Requires -Version 7
# test-agent-model-guard.ps1 — 用子行程餵 stdin 給 agent_model_guard.py,檢查 exit code 與 stderr
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\hooks\tests\test-agent-model-guard.ps1 [-GuardPath <腳本>]
# 預設測 hooks\agent_model_guard.py。
# 一般案例沿用本行程的主控台;cp950 案例改在「另開的隱藏主控台」先 chcp 950 再跑 guard,模擬真實 hook 環境
# (系統 ACP/OEMCP = 950,41-lessons L110)。chcp 只作用在那個子主控台,本行程的主控台碼頁不會被動到。
param([string]$GuardPath = 'C:\Users\USER\.claude\hooks\agent_model_guard.py')
$guard = $GuardPath
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Get-OwnConsoleCodePage {
  try { return [Console]::InputEncoding.CodePage.ToString() + '/' + [Console]::OutputEncoding.CodePage.ToString() } catch { return 'n/a' }
}

# 起一個子行程,stdin 以 UTF-8 餵入;NewConsole = true 時用 CREATE_NO_WINDOW 另開一個隱藏主控台(不繼承本行程的主控台)。
# 逾時就連同子行程樹一起結束;行程一律在 finally 釋放,不留 cmd/conhost 殘留。
function Invoke-Child([string]$FileName, [string]$StdinText, [string[]]$ArgList = @(), [string]$ArgString = '', [bool]$NewConsole = $false) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $FileName
  foreach ($a in $ArgList) { $psi.ArgumentList.Add($a) }
  if ($ArgString) { $psi.Arguments = $ArgString }
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardInputEncoding = $utf8
  $psi.StandardOutputEncoding = $utf8
  $psi.StandardErrorEncoding = $utf8
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $NewConsole
  $proc = [System.Diagnostics.Process]::Start($psi)
  try {
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $proc.StandardInput.Write($StdinText)
    $proc.StandardInput.Close()
    if (-not $proc.WaitForExit(30000)) { return [pscustomobject]@{ Code = -1; Stdout = ''; Stderr = 'timeout' } }
    return [pscustomobject]@{ Code = $proc.ExitCode; Stdout = $stdoutTask.Result; Stderr = $stderrTask.Result }
  } finally {
    if (-not $proc.HasExited) { try { $proc.Kill($true) } catch { } }
    $proc.Dispose()
  }
}

function Invoke-Guard([string]$Json, [bool]$Cp950Console = $false) {
  if ($Cp950Console) {
    # cmd /c 會剝掉最外層一對引號,所以整段再包一層;直譯器與 guard 路徑各自帶引號,路徑含空白也安全。
    $inner = '"' + $pyExe + '" -X utf8 "' + $guard + '"'
    $cmdLine = '/c "chcp 950 >nul & ' + $inner + '"'
    return Invoke-Child 'cmd.exe' $Json @() $cmdLine $true
  }
  return Invoke-Child $pyExe $Json @('-X', 'utf8', $guard)
}

function ConvertTo-Payload([string]$ToolName, [hashtable]$ToolInput, [string]$Cwd = 'C:\Users\USER') {
  return (@{ session_id = 'test'; cwd = $Cwd; hook_event_name = 'PreToolUse'; tool_name = $ToolName; tool_input = $ToolInput } | ConvertTo-Json -Compress -Depth 5)
}

# StderrHas:exit 2 的案例要求 stderr 含這句;StderrEmpty:exit 0 的案例要求 stderr 與 stdout 都是空的;Cp950:在 cp950 的隱藏主控台下跑
$blockMsg = 'code-test 固定 sonnet'
$fableMsg = 'Fable 只任主對話指揮官'
$cases = @(
  @{ Name = 'code-test + haiku → 擋';                    Expect = 2; StderrHas = $blockMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'haiku'; prompt = 'x' }) },
  @{ Name = 'code-test + opus → 擋';                     Expect = 2; StderrHas = $blockMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'opus'; prompt = 'x' }) },
  @{ Name = 'code-test + fable → 擋';                    Expect = 2; StderrHas = $blockMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'fable'; prompt = 'x' }) },
  @{ Name = 'code-test + sonnet → 放行';                 Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'sonnet'; prompt = 'x' }) },
  @{ Name = 'code-test + Sonnet(大小寫不同)→ 放行';     Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'Sonnet'; prompt = 'x' }) },
  @{ Name = 'code-test 沒帶 model → 放行';               Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; prompt = 'x' }) },
  @{ Name = 'code-test + 空字串 model → 放行';           Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = ''; prompt = 'x' }) },
  @{ Name = 'verifier + haiku → 放行';                   Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'verifier'; model = 'haiku'; prompt = 'x' }) },
  @{ Name = 'scout + fable → 擋(Fable 不當 subagent)';   Expect = 2; StderrHas = $fableMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'scout'; model = 'fable'; prompt = 'x' }) },
  @{ Name = 'scout + claude-fable-5-2 → 擋';             Expect = 2; StderrHas = $fableMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'scout'; model = 'claude-fable-5-2'; prompt = 'x' }) },
  @{ Name = 'general-purpose + haiku → 放行';            Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'general-purpose'; model = 'haiku'; prompt = 'x' }) },
  @{ Name = 'tool_name=Task、code-test + haiku → 擋';    Expect = 2; StderrHas = $blockMsg; Json = (ConvertTo-Payload 'Task' @{ subagent_type = 'code-test'; model = 'haiku'; prompt = 'x' }) },
  @{ Name = '壞 JSON → 放行(fail-open)';                Expect = 0; StderrEmpty = $true;   Json = '{not valid json' },
  @{ Name = '空 stdin → 放行';                           Expect = 0; StderrEmpty = $true;   Json = '' },
  @{ Name = '[邊界] 空 stdin → exit 0 且無 Traceback';   Expect = 0; NoTraceback = $true;   Json = '' },
  @{ Name = '[邊界] 壞 JSON "{" → exit 0 且無 Traceback'; Expect = 0; NoTraceback = $true;  Json = '{' },
  @{ Name = '沒有 tool_input → 放行';                    Expect = 0; StderrEmpty = $true;   Json = '{"tool_name":"Agent"}' },
  @{ Name = 'cwd 含中文(D:\雜\專案)+ code-test + haiku → 擋'; Expect = 2; StderrHas = $blockMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'haiku'; prompt = '修正中文路徑問題' } 'D:\雜\專案') },
  @{ Name = 'cwd 含中文 + code-test + sonnet → 放行';    Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'sonnet'; prompt = '修正中文路徑問題' } 'D:\雜\專案') },
  # 下面兩案在 cp950 主控台下跑:stdin 的 UTF-8 位元組若被 Console.In 以 cp950 解碼,中文 cwd 會把 JSON 的引號吃掉而解析失敗(L110)
  @{ Name = '[cp950 主控台] cwd 含中文(D:\雜\專案)+ code-test + haiku → 擋'; Cp950 = $true; Expect = 2; StderrHas = $blockMsg; Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'haiku'; prompt = '修正中文路徑問題' } 'D:\雜\專案') },
  @{ Name = '[cp950 主控台] cwd 含中文 + code-test + sonnet → 放行';          Cp950 = $true; Expect = 0; StderrEmpty = $true;   Json = (ConvertTo-Payload 'Agent' @{ subagent_type = 'code-test'; model = 'sonnet'; prompt = '修正中文路徑問題' } 'D:\雜\專案') }
)

$pass = 0; $fail = 0
$consoleBefore = Get-OwnConsoleCodePage

# 前提檢查:cp950 的子主控台裡,Console.InputEncoding 真的是 950(否則 cp950 案例沒有鑑別力)
$probe = Invoke-Child 'cmd.exe' '' @() '/c "chcp 950 >nul & pwsh -NoProfile -Command [Console]::InputEncoding.CodePage"' $true
$probeOk = ($probe.Code -eq 0 -and $probe.Stdout.Trim() -eq '950')
if ($probeOk) { $pass++ } else { $fail++ }
Write-Output ("{0} | expect=950 | actual={1} | {2}" -f 'cp950 前提:另開的子主控台裡 Console.InputEncoding.CodePage', $probe.Stdout.Trim(), $(if ($probeOk) { 'PASS' } else { "FAIL | code=$($probe.Code) stderr=[$($probe.Stderr.Trim())]" }))

foreach ($c in $cases) {
  $r = Invoke-Guard $c.Json ($c.ContainsKey('Cp950'))
  $ok = ($r.Code -eq $c.Expect)
  if ($ok -and $c.ContainsKey('StderrHas')) { $ok = $r.Stderr.Contains($c.StderrHas) }
  if ($ok -and $c.ContainsKey('StderrEmpty')) { $ok = ($r.Stderr -eq '' -and $r.Stdout -eq '') }
  if ($ok -and $c.ContainsKey('NoTraceback')) { $ok = (-not $r.Stderr.Contains('Traceback')) }
  if ($ok) { $pass++ } else { $fail++ }
  Write-Output ("{0} | expect={1} | actual={2} | {3}" -f $c.Name, $c.Expect, $r.Code, $(if ($ok) { 'PASS' } else { "FAIL | stderr=[$($r.Stderr.Trim())] stdout=[$($r.Stdout.Trim())]" }))
}

# 收尾:本行程的主控台碼頁沒被動到
$consoleAfter = Get-OwnConsoleCodePage
$consoleOk = ($consoleBefore -eq $consoleAfter)
if ($consoleOk) { $pass++ } else { $fail++ }
Write-Output ("{0} | expect={1} | actual={2} | {3}" -f '測試前後本行程的主控台碼頁不變', $consoleBefore, $consoleAfter, $(if ($consoleOk) { 'PASS' } else { 'FAIL' }))

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $pass, $fail)
if ($fail -gt 0) { exit 1 }
exit 0
