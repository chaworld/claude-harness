#Requires -Version 7
# test-secret-guard.ps1 — 用子行程餵 stdin 給 secret_guard.py,檢查 exit code 與 stderr
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\hooks\tests\test-secret-guard.ps1 [-GuardPath <腳本>]
# 預設測 hooks\secret_guard.py。
# 所有指令字串都只是餵給 guard 的 stdin 測試資料,不會被執行,也不會真的讀任何 .env。
param([string]$GuardPath = 'C:\Users\USER\.claude\hooks\secret_guard.py')
$guard = $GuardPath
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)

# 起一個子行程,stdin 以 UTF-8 餵入;逾時就連同子行程樹一起結束,行程一律在 finally 釋放。
function Invoke-Child([string]$FileName, [string]$StdinText, [string[]]$ArgList = @()) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $FileName
  foreach ($a in $ArgList) { $psi.ArgumentList.Add($a) }
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.StandardInputEncoding = $utf8
  $psi.StandardOutputEncoding = $utf8
  $psi.StandardErrorEncoding = $utf8
  $psi.UseShellExecute = $false
  $proc = [System.Diagnostics.Process]::Start($psi)
  try {
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $proc.StandardInput.Write($StdinText)
    $proc.StandardInput.Close()
    if (-not $proc.WaitForExit(60000)) { return [pscustomobject]@{ Code = -1; Stdout = ''; Stderr = 'timeout' } }
    return [pscustomobject]@{ Code = $proc.ExitCode; Stdout = $stdoutTask.Result; Stderr = $stderrTask.Result }
  } finally {
    if (-not $proc.HasExited) { try { $proc.Kill($true) } catch { } }
    $proc.Dispose()
  }
}

# 用 python -X utf8 跑受測的 .py。
function Invoke-Guard([string]$Json) {
  return Invoke-Child $pyExe $Json @('-X', 'utf8', $guard)
}

function ConvertTo-Payload([string]$ToolName, [hashtable]$ToolInput) {
  return (@{ session_id = 'test'; cwd = 'C:\Users\USER'; hook_event_name = 'PreToolUse'; tool_name = $ToolName; tool_input = $ToolInput } | ConvertTo-Json -Compress -Depth 5)
}

function New-Cmd([string]$Tool, [string]$Command) { return (ConvertTo-Payload $Tool @{ command = $Command }) }

$bashMsg = 'BLOCKED by secret-guard: this command shape'
$grepMsg = 'BLOCKED by secret-guard: Grep against a secret-like file'

# Expect=2 的案例要求 stderr 含 StderrHas;Expect=0 的要求 stderr 與 stdout 皆空(StderrEmpty)
$cases = @(
  # --- revealingCmdRx 的每個選項 × 檔案或變數名:各 1 擋 1 放行 ---
  @{ Name = 'cut + .env → 擋';                           Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'grep "^KEY=" .env | cut -c1-20') },
  @{ Name = 'cut + 非 secret 檔 → 放行';                 Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'cut -d, -f1 data.csv') },
  @{ Name = 'head -c + id_rsa → 擋';                     Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'head -c 40 ~/.ssh/id_rsa') },
  @{ Name = 'head -c + 非 secret 檔 → 放行';             Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'head -c 40 README.md') },
  @{ Name = 'grep -o + secrets.json → 擋';               Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'grep -o "sk-[a-z0-9]*" secrets.json') },
  @{ Name = 'grep --only-matching + .pem → 擋';          Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'grep --only-matching "BEGIN" server.pem') },
  @{ Name = 'grep -o + 非 secret 檔 → 放行';             Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'grep -o "foo" notes.txt') },
  @{ Name = 'grep -qF + .env(布林檢查)→ 放行';          Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'grep -qF "abc" .env && echo MATCH || echo NOMATCH') },
  @{ Name = 'grep 與 -o 被 | 隔開 + .env → 放行';        Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'grep -c abc .env | wc -o') },
  @{ Name = 'sed -n + credentials.json → 擋';            Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'sed -n 1,3p credentials.json') },
  @{ Name = 'sed -n + 非 secret 檔 → 放行';              Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'sed -n 1,3p app.log') },
  @{ Name = 'awk print + .npmrc → 擋';                   Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' "awk -F= '{print `$2}' .npmrc") },
  @{ Name = 'awk print + 非 secret 檔 → 放行';           Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' "awk -F, '{print `$1}' data.csv") },
  @{ Name = 'awk 的 { 與 print 之間隔了 } + .env → 放行'; Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' "awk '{x=1} END{}' .env; ls | grep print") },
  @{ Name = 'base64 -d + .env → 擋';                     Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'base64 -d .env') },
  @{ Name = 'base64 --decode + 非 secret 檔 → 放行';     Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'base64 --decode blob.b64') },
  @{ Name = 'xxd + .pgpass → 擋';                        Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'xxd .pgpass') },
  @{ Name = 'xxd + 非 secret 檔 → 放行';                 Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'xxd firmware.bin') },
  @{ Name = 'strings + id_ed25519 → 擋';                 Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'strings id_ed25519') },
  @{ Name = 'strings + 非 secret 檔 → 放行';             Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'strings a.out') },
  @{ Name = '.Substring + $env:*_API_KEY → 擋';          Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' '$env:GEMINI_API_KEY.Substring(0,8)') },
  @{ Name = '.Substring + 非 secret 變數 → 放行';        Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'PowerShell' '$name.Substring(0,3)') },
  @{ Name = '[0..7] 切片 + ${SECRET_TOKEN} → 擋';        Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' '${SECRET_TOKEN}[0..7]') },
  @{ Name = '[0..7] 切片 + 非 secret 變數 → 放行';       Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'PowerShell' '$items[0..7]') },
  @{ Name = '-replace + .aws\credentials → 擋';          Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' '(Get-Content .aws\credentials) -replace "a","b"') },
  @{ Name = '-replace + 非 secret 檔 → 放行';            Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'PowerShell' '(Get-Content notes.txt) -replace "a","b"') },
  @{ Name = '大小寫不同的 CUT + .ENV → 擋(不分大小寫)'; Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'CUT -c1-5 .ENV') },
  @{ Name = 'cat .env(沒有切片動詞,env 前有 .)→ 放行';  Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'cat .env') },
  # --- echoRx ---
  @{ Name = 'echo $GEMINI_API_KEY → 擋';                 Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'echo $GEMINI_API_KEY') },
  @{ Name = 'Write-Host $env:MY_TOKEN → 擋';             Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' 'Write-Host $env:MY_TOKEN') },
  @{ Name = 'printf ${DB_PASSWORD} → 擋';                Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'printf "%s" ${DB_PASSWORD}') },
  @{ Name = 'echo $HOME(非 secret 變數)→ 放行';         Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'echo $HOME') },
  @{ Name = 'echo hello + 另一段才有 $TOKEN(| 隔開)→ 放行'; Expect = 0; StderrEmpty = $true; Json = (New-Cmd 'Bash' 'echo hello | tr a b $TOKEN') },
  @{ Name = '$TOKEN 在 echo 前(只有變數、沒有動詞)→ 放行'; Expect = 0; StderrEmpty = $true; Json = (New-Cmd 'Bash' 'curl -H "x: $TOKEN" example.com') },
  @{ Name = '換行後的 echo 與 $TOKEN 在不同行 → 放行';   Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' "echo hi`nls `$TOKEN") },
  @{ Name = '同一行 echo ... $TOKEN(後面接換行)→ 擋';    Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' "echo `$TOKEN`nls") },
  # --- printenv / env ---
  @{ Name = 'printenv → 擋';                             Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'printenv') },
  @{ Name = 'printenv HOME → 擋(一律擋)';               Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'printenv HOME') },
  @{ Name = 'env 直接結尾 → 擋';                         Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'env') },
  @{ Name = 'env | sort → 擋';                           Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' 'env | sort') },
  @{ Name = 'env FOO=1 cmd(後面接指令)→ 放行';          Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'Bash' 'env FOO=1 python x.py') },
  @{ Name = 'cat .env(.env 的 env 不算 bare env)→ 放行'; Expect = 0; StderrEmpty = $true; Json = (New-Cmd 'Bash' 'cat .env | wc -l') },
  # --- Env: 提供者與 .NET API ---
  @{ Name = 'Get-ChildItem Env: → 擋';                   Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' 'Get-ChildItem Env:') },
  @{ Name = 'gci Env:\PATH → 擋';                        Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' 'gci Env:\PATH') },
  @{ Name = 'Get-ChildItem C:\temp → 放行';              Expect = 0; StderrEmpty = $true;  Json = (New-Cmd 'PowerShell' 'Get-ChildItem C:\temp') },
  @{ Name = '[Environment]::GetEnvironmentVariable("X_API_KEY") → 擋'; Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' '[Environment]::GetEnvironmentVariable("X_API_KEY")') },
  @{ Name = '[System.Environment]::GetEnvironmentVariable(''GH_TOKEN'') → 擋'; Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'PowerShell' '[System.Environment]::GetEnvironmentVariable(''GH_TOKEN'')') },
  @{ Name = '[Environment]::GetEnvironmentVariable("PATH") → 放行'; Expect = 0; StderrEmpty = $true; Json = (New-Cmd 'PowerShell' '[Environment]::GetEnvironmentVariable("PATH")') },
  # --- Grep 工具 ---
  @{ Name = 'Grep .env + content → 擋';                  Expect = 2; StderrHas = $grepMsg; Json = (ConvertTo-Payload 'Grep' @{ pattern = 'KEY'; path = 'C:\proj\.env'; output_mode = 'content' }) },
  @{ Name = 'Grep glob *.pem + -o true → 擋';            Expect = 2; StderrHas = $grepMsg; Json = (ConvertTo-Payload 'Grep' @{ pattern = 'KEY'; glob = '*.pem'; '-o' = $true }) },
  @{ Name = 'Grep .env + files_with_matches → 放行';     Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Grep' @{ pattern = 'KEY'; path = 'C:\proj\.env'; output_mode = 'files_with_matches' }) },
  @{ Name = 'Grep .env + count → 放行';                  Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Grep' @{ pattern = 'KEY'; path = 'C:\proj\.env'; output_mode = 'count' }) },
  @{ Name = 'Grep 沒帶 output_mode + .env → 放行';       Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Grep' @{ pattern = 'KEY'; path = 'C:\proj\.env' }) },
  @{ Name = 'Grep 非 secret 路徑 + content → 放行';      Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Grep' @{ pattern = 'x'; path = 'C:\proj\src'; output_mode = 'content' }) },
  @{ Name = 'Grep .env + -o false → 放行';               Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Grep' @{ pattern = 'KEY'; path = 'C:\proj\.env'; '-o' = $false }) },
  # --- 工具名稱路由 ---
  @{ Name = 'tool_name=Read + .env → 放行(不在範圍)';    Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Read' @{ file_path = 'C:\proj\.env' }) },
  @{ Name = 'tool_name=Edit + 擋下形狀 → 放行';          Expect = 0; StderrEmpty = $true;  Json = (ConvertTo-Payload 'Edit' @{ command = 'printenv' }) },
  @{ Name = 'Bash 沒有 command → 放行';                  Expect = 0; StderrEmpty = $true;  Json = '{"tool_name":"Bash","tool_input":{}}' },
  @{ Name = 'Bash 沒有 tool_input → 放行';               Expect = 0; StderrEmpty = $true;  Json = '{"tool_name":"Bash"}' },
  @{ Name = '指令含中文 + printenv → 擋';                Expect = 2; StderrHas = $bashMsg; Json = (New-Cmd 'Bash' '# 查環境變數 中文註解 printenv') },
  # --- 邊界(失敗一律放行)---
  @{ Name = '空 stdin → 放行';                           Expect = 0; StderrEmpty = $true;  Json = '' },
  @{ Name = '壞 JSON → 放行(fail-open)';                Expect = 0; StderrEmpty = $true;  Json = '{not valid json' },
  @{ Name = '[邊界] 空 stdin → exit 0 且無 Traceback';   Expect = 0; NoTraceback = $true;  Json = '' },
  @{ Name = '[邊界] 壞 JSON "{" → exit 0 且無 Traceback'; Expect = 0; NoTraceback = $true; Json = '{' }
)

$pass = 0; $fail = 0
foreach ($c in $cases) {
  $r = Invoke-Guard $c.Json
  $ok = ($r.Code -eq $c.Expect)
  if ($ok -and $c.ContainsKey('StderrHas')) { $ok = $r.Stderr.Contains($c.StderrHas) }
  if ($ok -and $c.ContainsKey('StderrEmpty')) { $ok = ($r.Stderr -eq '' -and $r.Stdout -eq '') }
  if ($ok -and $c.ContainsKey('NoTraceback')) { $ok = (-not $r.Stderr.Contains('Traceback')) }
  if ($ok) { $pass++ } else { $fail++ }
  Write-Output ("{0} | expect={1} | actual={2} | {3}" -f $c.Name, $c.Expect, $r.Code, $(if ($ok) { 'PASS' } else { "FAIL | stderr=[$($r.Stderr.Trim())] stdout=[$($r.Stdout.Trim())]" }))
}

# 計時案例:200000 個 A 的超長單行不得拖慢 guard(15 秒取消的嫌疑:正規表示式回溯)
$longA = 'A' * 200000
$blockCmd = 'grep "^KEY=" .env | cut -c1-20'
$sp = $blockCmd.IndexOf(' ')
$timing = @(
  @{ Name = '計時甲:echo + 200000 個 A → 放行 < 2000 ms';           Expect = 0; Cmd = ('echo ' + $longA) },
  @{ Name = '計時乙:擋下案例的第一個空白後插入 200000 個 A → 擋 < 2000 ms'; Expect = 2; Cmd = ($blockCmd.Substring(0, $sp + 1) + $longA + ' ' + $blockCmd.Substring($sp + 1)) }
)
foreach ($t in $timing) {
  $json = New-Cmd 'Bash' $t.Cmd
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  $r = Invoke-Guard $json
  $sw.Stop()
  $ms = [math]::Round($sw.Elapsed.TotalMilliseconds)
  $ok = ($r.Code -eq $t.Expect -and $ms -lt 2000)
  if ($ok) { $pass++ } else { $fail++ }
  Write-Output ("{0} | expect={1} | actual={2} | {3} ms | {4}" -f $t.Name, $t.Expect, $r.Code, $ms, $(if ($ok) { 'PASS' } else { 'FAIL' }))
}

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $pass, $fail)
if ($fail -gt 0) { exit 1 }
exit 0
