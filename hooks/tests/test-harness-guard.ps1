#Requires -Version 7
# test-harness-guard.ps1 — 用子行程把 PreToolUse 的 JSON 餵給 harness_guard.py,檢查 exit code 與 stderr;
# 並從「真正的」settings.json 與 agents\*.md 抽出會自動執行的程式/設定檔,核對 guard 的 PROTECTED 清單沒有漂移(41-lessons L54)。
# Run: pwsh -NoProfile -File C:\Users\USER\.claude\hooks\tests\test-harness-guard.ps1 [-GuardPath <harness_guard.py 路徑>] [-SettingsPath <settings.json>] [-AgentsDir <agents 資料夾>]
#   -GuardPath 預設測正本 C:\Users\USER\.claude\hooks\harness_guard.py;驗證替換版時指到 staging 檔。
# 三組檢查:
#   (c) 前置:C:\Users\USER\.claude\harness\.unlock 存在時 guard 一律放行(exit 0),擋放案例全無鑑別力 → 印原因、exit 1、不跑其他案例。
#       本檔不建立也不刪除 .unlock。
#   (a) 漂移:期望集合 = settings.json 的 hooks(所有事件、所有條目的 command 與 args)+ statusLine.command + agents\*.md 前言 hooks,
#       取其中位於 C:\Users\USER\.claude 底下、副檔名 .ps1/.py/.json 的路徑(正反斜線都處理、去重),再加 3 個伴隨檔(不會出現在
#       settings.json,但會改變擋/放行結果)。每個路徑都要被「GuardPath --dump-protected 輸出的 PROTECTED regex」至少一條命中。
#       期望集合只來自 settings 與 agents 實檔,本檔不另寫一份 guard 清單;抽到的路徑(不含伴隨檔)少於 8 個視為解析失敗,防止抽到 0 個的假綠燈。
#   (b) 行為:(a) 的每個路徑與 17 個既有受保護路徑 → 餵 Edit 的 JSON 給 guard,預期 exit 2;3 個無關路徑預期 exit 0;
#       另有 1 個 cp950 案例:中文 new_string 在「另開的 cp950 隱藏主控台」跑(系統碼頁 950,L110/L201/L226),先斷言子主控台 CodePage = 950。
# 全程只讀檔、只起子行程餵 stdin(guard 本身不寫檔);「別的專案」段落會在系統暫存區建一個 hg-* 資料夾,結束時刪除。
#   受測的是 harness_guard.py,保護清單由 `--dump-protected` 取得。
#   -SettingsPath、-AgentsDir:漂移檢查讀的 settings.json 與 agents 資料夾,預設正本;套用前驗證新配置時指到暫存副本。
param(
  [string]$GuardPath = 'C:\Users\USER\.claude\hooks\harness_guard.py',
  [string]$SettingsPath = 'C:\Users\USER\.claude\settings.json',
  [string]$AgentsDir = 'C:\Users\USER\.claude\agents'
)

$pythonExe    = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$claudeRoot   = 'C:\Users\USER\.claude'
$unlockPath   = 'C:\Users\USER\.claude\harness\.unlock'
$blockMsg     = 'BLOCKED by harness-guard'
$utf8 = New-Object System.Text.UTF8Encoding($false)

# 抽路徑用的 regex:前綴由 $claudeRoot 組出;分隔符接受 / 與 \(含連續多個,例如沒解碼的 \\);
# 副檔名後面不可再接英數字或底線,避免 .pyc、.json5 之類被誤抽。.md 與 .exe 不在副檔名清單內,自然不會抽到。
$rootRx = (($claudeRoot -split '\\') | ForEach-Object { [regex]::Escape($_) }) -join '[\\/]+'
$pathRx = $rootRx + '[\\/]+[^\s"''<>|*?]+?\.(?:ps1|py|json)(?![A-Za-z0-9_])'

# 伴隨檔:不出現在 settings.json 與 agents 前言,但被其中的程式讀取或呼叫,會改變擋或放行結果。
$companions = @(
  'C:\Users\USER\.claude\hooks\claim-guard.json',
  'C:\Users\USER\.claude\hooks\agentlog\agentlog.json',
  'C:\Users\USER\.claude\scripts\check-lessons-ids.ps1'
)

# 既有 17 個受保護路徑:行為測試的字面期望值(不從 guard 讀)。
$existingProtected = @(
  'C:\Users\USER\.claude\CLAUDE.md',
  'C:\Users\USER\.claude\settings.json',
  'C:\Users\USER\.claude\harness\00-diagnosis.md',
  'C:\Users\USER\.claude\harness\10-dispatch.md',
  'C:\Users\USER\.claude\harness\20-judgment.md',
  'C:\Users\USER\.claude\harness\30-templates.md',
  'C:\Users\USER\.claude\harness\40-evolution.md',
  'C:\Users\USER\.claude\skills\web-research\SKILL.md',
  'C:\Users\USER\.claude\skills\web-research\references\security.md',
  'C:\Users\USER\.claude\harness\90-handover.md',
  'C:\Users\USER\.claude\agents\scout.md',
  'C:\Users\USER\.claude\agents\verifier.md',
  'C:\Users\USER\.claude\agents\code-test.md',
  'C:\Users\USER\.claude\hooks\code_test_write_guard.py',
  'C:\Users\USER\.claude\hooks\verifier_write_guard.py',
  'C:\Users\USER\.claude\hooks\harness_guard.py',
  'C:\Users\USER\.claude\hooks\secret_guard.py',
  'C:\Users\USER\.claude\hooks\agent_model_guard.py',
  'C:\Users\USER\.claude\hooks\char_integrity_hook.py',
  'C:\Users\USER\.claude\hooks\repeat_mistake_hook.py',
  'C:\Users\USER\.claude\hooks\lessons_inject_hook.py',
  'C:\Users\USER\.claude\hooks\leftover_process_hook.py',
  'C:\Users\USER\.claude\hooks\hook-health-check.ps1',
  'C:\Users\USER\.claude\hooks\lessons-id-hook.ps1',
  'C:\Users\USER\.claude\hooks\done_gate.py',
  'C:\Users\USER\.claude\hooks\done_gate.json',
  'C:\Users\USER\.claude\hooks\layout_gate.py',
  'C:\Users\USER\.claude\hooks\layout_gate.json',
  'C:\Users\USER\.claude\hooks\stop_judge.py',
  'C:\Users\USER\.claude\hooks\stop_judge.json'
)

# 不該被擋的路徑:lessons 檔、本測試檔自己、無關的設定檔。
$allowPaths = @(
  'C:\Users\USER\.claude\harness\41-lessons.md',
  'C:\Users\USER\.claude\hooks\tests\test-harness-guard.ps1',
  'C:\Users\USER\.claude\hooks\line-quota.json'
)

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

# 受測腳本 → (直譯器, 參數陣列):python -X utf8 跑 .py。
function Get-GuardLaunch([string]$Path, [string[]]$Extra = @()) {
  return [pscustomobject]@{ FileName = $pythonExe; ArgList = @('-X', 'utf8', $Path) + $Extra }
}

function Invoke-Guard([string]$Json, [bool]$Cp950Console = $false) {
  if ($Cp950Console) {
    # cmd /c 會剝掉最外層一對引號,所以整段再包一層;直譯器與 guard 路徑都自己帶引號,路徑含空白也安全。
    $launch = '"' + $pythonExe + '" -X utf8 "' + $GuardPath + '"'
    $cmdLine = '/c "chcp 950 >nul & ' + $launch + '"'
    return Invoke-Child 'cmd.exe' $Json @() $cmdLine $true
  }
  $l = Get-GuardLaunch $GuardPath
  return Invoke-Child $l.FileName $Json $l.ArgList
}

# 取得保護清單:跑 --dump-protected(輸出 JSON 陣列);失敗回空陣列。
function Get-ProtectedRegexes([string]$Path) {
  $l = Get-GuardLaunch $Path @('--dump-protected')
  $r = Invoke-Child $l.FileName '' $l.ArgList
  if ($r.Code -ne 0) { return @() }
  try { return @($r.Stdout | ConvertFrom-Json -ErrorAction Stop) } catch { return @() }
}

# 只取 settings.json hooks 內每個 hook 的 command(statusLine 是整條命令列,不在此列)。
function Get-HookCommands($Node) {
  if ($null -eq $Node -or $Node -is [string]) { return }
  if ($Node -is [pscustomobject]) {
    foreach ($prop in $Node.PSObject.Properties) {
      if ($prop.Name -eq 'command' -and $prop.Value -is [string]) { $prop.Value } else { Get-HookCommands $prop.Value }
    }
    return
  }
  if ($Node -is [System.Collections.IEnumerable]) { foreach ($item in $Node) { Get-HookCommands $item } }
}

# 只取 settings.json hooks 內每個 hook 的 args 字串(腳本路徑寫在 args 裡,command 只是直譯器)。
function Get-HookArgs($Node) {
  if ($null -eq $Node -or $Node -is [string]) { return }
  if ($Node -is [pscustomobject]) {
    foreach ($prop in $Node.PSObject.Properties) {
      if ($prop.Name -eq 'args') { foreach ($a in @($prop.Value)) { if ($a -is [string]) { $a } } } else { Get-HookArgs $prop.Value }
    }
    return
  }
  if ($Node -is [System.Collections.IEnumerable]) { foreach ($item in $Node) { Get-HookArgs $item } }
}

function ConvertTo-EditPayload([string]$FilePath, [string]$NewString = 'b') {
  return ([ordered]@{ tool_name = 'Edit'; tool_input = [ordered]@{ file_path = $FilePath; old_string = 'a'; new_string = $NewString } } | ConvertTo-Json -Compress -Depth 5)
}

function Add-CaseResult([string]$Name, [string]$Expect, [string]$Actual, [bool]$Ok, [string]$FailDetail = '') {
  if ($Ok) { $tally.Pass++ } else { $tally.Fail++ }
  $verdict = if ($Ok) { 'PASS' } elseif ($FailDetail) { "FAIL | $FailDetail" } else { 'FAIL' }
  Write-Output ("{0} | expect={1} | actual={2} | {3}" -f $Name, $Expect, $Actual, $verdict)
}

# 遞迴走 settings.json 的 hooks / statusLine 物件樹,吐出每個節點的 command(字串)與 args(字串陣列)。
function Get-HookStrings($Node) {
  if ($null -eq $Node -or $Node -is [string]) { return }
  if ($Node -is [pscustomobject]) {
    foreach ($prop in $Node.PSObject.Properties) {
      if ($prop.Name -eq 'command' -and $prop.Value -is [string]) { $prop.Value }
      elseif ($prop.Name -eq 'args') { foreach ($a in @($prop.Value)) { if ($a -is [string]) { $a } } }
      else { Get-HookStrings $prop.Value }
    }
    return
  }
  if ($Node -is [System.Collections.IEnumerable]) { foreach ($item in $Node) { Get-HookStrings $item } }
}

# 取 agent .md 的 YAML 前言(第一行 --- 到下一個 ---)裡 hooks: 區塊的原文;沒有前言或沒有 hooks 就回空字串。
function Get-AgentHooksBlock([string]$MdPath) {
  $lines = [System.IO.File]::ReadAllLines($MdPath, $utf8)
  if ($lines.Count -lt 3 -or $lines[0].Trim() -ne '---') { return '' }
  $end = -1
  for ($i = 1; $i -lt $lines.Count; $i++) { if ($lines[$i].Trim() -eq '---') { $end = $i; break } }
  if ($end -lt 2) { return '' }
  $block = [System.Collections.Generic.List[string]]::new()
  $inHooks = $false
  for ($i = 1; $i -lt $end; $i++) {
    $ln = $lines[$i]
    if ($ln -match '^hooks\s*:') { $inHooks = $true; $block.Add($ln); continue }
    if ($inHooks -and $ln -match '^[A-Za-z_][\w.-]*\s*:') { $inHooks = $false; continue }
    if ($inHooks) { $block.Add($ln) }
  }
  return ($block -join "`n")
}

# 依序去重(不分大小寫),保留第一次出現的順序。
function Get-UniquePaths([string[]]$Items) {
  $seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
  foreach ($x in $Items) { if ($seen.Add($x)) { $x } }
}

# 從文字裡抽出位於 $claudeRoot 底下的 .ps1/.py/.json 路徑:正反斜線都吃,統一成反斜線,去重(不分大小寫)。
function Get-ClaudePaths([string[]]$Texts) {
  $found = foreach ($t in $Texts) {
    foreach ($m in [regex]::Matches($t, $pathRx, 'IgnoreCase')) { $m.Value -replace '[\\/]+', '\' }
  }
  Get-UniquePaths $found
}

# 與 guard 同一個比對寫法(-imatch);regex 本身壞掉時 guard 會 fail-open,這裡視為沒命中。
function Test-GuardRegexHit([string]$Path, [string[]]$Regexes) {
  $hits = 0
  foreach ($rx in $Regexes) {
    try { if ($Path -imatch $rx) { $hits++ } } catch { }
  }
  return $hits
}

# 計數用物件(改欄位、不重新指派變數),不論用 -File、& 或 dot-source 執行,函式裡累加的結果都留得住,不會因作用域問題讓 FAIL 漏算而假綠燈。
$tally = [pscustomobject]@{ Pass = 0; Fail = 0 }
Write-Output ("GuardPath = {0}" -f $GuardPath)

# ---- (c) 前置 ----
$gateOk = $false
if (Test-Path -LiteralPath $unlockPath) {
  $tally.Fail++
  Write-Output ("[前置] 中止:{0} 存在 → harness-guard 會一律放行(exit 0),所有擋放案例失去鑑別力。請使用者先刪除 .unlock 再重跑;本測試不建立也不刪除它,其他案例一律不跑。" -f $unlockPath)
} elseif (-not (Test-Path -LiteralPath $GuardPath -PathType Leaf)) {
  $tally.Fail++
  Write-Output ("[前置] 中止:找不到 GuardPath = {0}" -f $GuardPath)
} else {
  $gateOk = $true
  Add-CaseResult '[前置] harness\.unlock 不存在' 'absent' 'absent' $true
}

if ($gateOk) {
  try {
    # 前提檢查:cp950 的子主控台裡,Console.InputEncoding 真的是 950(否則 cp950 案例沒有鑑別力)
    $probe = Invoke-Child 'cmd.exe' '' @() '/c "chcp 950 >nul & pwsh -NoProfile -Command [Console]::InputEncoding.CodePage"' $true
    $probeActual = $probe.Stdout.Trim()
    Add-CaseResult '[cp950 前提] 另開的子主控台裡 Console.InputEncoding.CodePage' '950' $probeActual ($probe.Code -eq 0 -and $probeActual -eq '950') ("code={0} stderr=[{1}]" -f $probe.Code, $probe.Stderr.Trim())

    # ---- (a) 漂移檢查 ----
    $guardRegexes = @(Get-ProtectedRegexes $GuardPath)
    Add-CaseResult '[漂移] 取得保護清單(--dump-protected)的條數' '>=1' ([string]$guardRegexes.Count) ($guardRegexes.Count -ge 1)

    # settings.json 每個 hook 的 command 若是絕對路徑,檔案必須存在(直譯器被移除或升級會讓 guard 靜默失效)。
    try {
      $settingsForCmd = Get-Content -LiteralPath $SettingsPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
      $absCmds = @(Get-HookCommands $settingsForCmd.hooks | Where-Object { $_ -match '^[A-Za-z]:[\\/]' } | Sort-Object -Unique)
      Add-CaseResult '[設定] settings.json 絕對路徑 hook command 的數量' '>=0' ([string]$absCmds.Count) $true
      foreach ($c in $absCmds) {
        $exists = Test-Path -LiteralPath $c -PathType Leaf
        Add-CaseResult "[設定] hook command 檔案存在 $c" 'exists' ($(if ($exists) { 'exists' } else { 'missing' })) $exists
      }
      # args 裡的腳本(.py/.ps1 絕對路徑)也必須存在:command 只驗到直譯器,腳本被搬走或改名同樣會讓 hook 靜默失效。
      $absScripts = @(Get-HookArgs $settingsForCmd.hooks | Where-Object { $_ -match '^[A-Za-z]:[\\/].+\.(py|ps1)$' } | Sort-Object -Unique)
      Add-CaseResult '[設定] settings.json hook args 裡絕對路徑腳本(.py/.ps1)的數量' '>=1' ([string]$absScripts.Count) ($absScripts.Count -ge 1)
      foreach ($s in $absScripts) {
        $exists = Test-Path -LiteralPath $s -PathType Leaf
        Add-CaseResult "[設定] hook 腳本檔案存在 $s" 'exists' ($(if ($exists) { 'exists' } else { 'missing' })) $exists
      }
    } catch {
      Add-CaseResult '[設定] 讀取 settings.json 檢查 hook command' 'ok' 'error' $false $_.Exception.Message
    }

    $settingsPaths = @(); $agentPaths = @(); $extractErr = ''
    try {
      $settings = Get-Content -LiteralPath $SettingsPath -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
      $settingsPaths = @(Get-ClaudePaths (@(Get-HookStrings $settings.hooks) + @(Get-HookStrings $settings.statusLine)))
      $agentBlocks = @(Get-ChildItem -LiteralPath $AgentsDir -Filter '*.md' -File -ErrorAction Stop | ForEach-Object { Get-AgentHooksBlock $_.FullName })
      $agentPaths = @(Get-ClaudePaths $agentBlocks)
    } catch { $extractErr = $_.Exception.Message }

    $extracted = @(Get-UniquePaths ($settingsPaths + $agentPaths))
    # 下限 8 是派工單規定的總數;另外要求兩個來源各自至少抽到 1 個,避免其中一邊(例如 agents 前言)整個失效時被另一邊的數量蓋過。
    $extractOk = ($extractErr -eq '' -and $extracted.Count -ge 8 -and $settingsPaths.Count -ge 1 -and $agentPaths.Count -ge 1)
    Add-CaseResult '[漂移] 抽出路徑數(不含伴隨檔;來源:settings.json hooks + statusLine、agents\*.md 前言 hooks)' '>=8' ("{0} (settings={1}, agents={2})" -f $extracted.Count, $settingsPaths.Count, $agentPaths.Count) $extractOk $extractErr

    $driftTargets = @(Get-UniquePaths ($extracted + $companions))
    foreach ($x in $driftTargets) {
      $hits = Test-GuardRegexHit $x $guardRegexes
      Add-CaseResult "[漂移] $x" '>=1 regex' ("{0} regex" -f $hits) ($hits -ge 1)
    }

    # ---- (b) 擋放行為 ----
    $blockTargets = @(Get-UniquePaths ($driftTargets + $existingProtected))
    foreach ($x in $blockTargets) {
      $r = Invoke-Guard (ConvertTo-EditPayload $x 'b')
      Add-CaseResult "[擋] $x" '2' ([string]$r.Code) ($r.Code -eq 2 -and $r.Stderr.Contains($blockMsg)) ("stderr=[{0}] stdout=[{1}]" -f $r.Stderr.Trim(), $r.Stdout.Trim())
    }
    foreach ($x in $allowPaths) {
      $r = Invoke-Guard (ConvertTo-EditPayload $x 'b')
      Add-CaseResult "[放行] $x" '0' ([string]$r.Code) ($r.Code -eq 0 -and $r.Stderr -eq '' -and $r.Stdout -eq '') ("stderr=[{0}] stdout=[{1}]" -f $r.Stderr.Trim(), $r.Stdout.Trim())
    }

    # 別的專案:CLAUDE.md 與同名 agent 放行,settings.json 照擋;換寫法指到使用者層也要擋。
    $projDir = Join-Path ([System.IO.Path]::GetTempPath()) ('hg-' + [guid]::NewGuid().ToString('N'))
    $projClaude = Join-Path $projDir '.claude'
    $projMd = Join-Path $projClaude 'CLAUDE.md'
    $projLink = Join-Path $projDir 'linked\.claude\CLAUDE.md'
    try {
      $null = New-Item -ItemType Directory -Path $projClaude, (Split-Path $projLink)
      [System.IO.File]::WriteAllText($projMd, 'x', $utf8)
      [System.IO.File]::WriteAllText((Join-Path $projDir 'origin.md'), 'x', $utf8)
      $null = New-Item -ItemType HardLink -Path $projLink -Target (Join-Path $projDir 'origin.md')
      $projCases = @(
        @{ N = '專案 CLAUDE.md'; E = 0; I = @{ file_path = $projMd; content = 'x' } },
        @{ N = '專案同名 agent(檔案還不存在)'; E = 0; I = @{ file_path = (Join-Path $projClaude 'agents\verifier.md'); content = 'x' } },
        @{ N = '專案 settings.json 只改權限仍擋'; E = 2; I = @{ file_path = (Join-Path $projClaude 'settings.json'); content = '{"permissions":{}}' } },
        @{ N = '硬連結的 CLAUDE.md'; E = 2; I = @{ file_path = $projLink; content = 'x' } },
        @{ N = '路徑含空字元'; E = 2; I = @{ file_path = ('D:\a' + [char]0 + '\.claude\CLAUDE.md'); content = 'x' } },
        @{ N = '換寫法:中段句點'; E = 2; I = @{ file_path = 'C:\Users.\USER\.claude\CLAUDE.md'; content = 'x' } },
        @{ N = '換寫法:junction'; E = 2; I = @{ file_path = 'C:\Documents and Settings\USER\.claude\CLAUDE.md'; content = 'x' } },
        @{ N = '換寫法:短檔名'; E = 2; I = @{ file_path = 'C:\DOCUME~1\USER\.claude\agents\verifier.md'; content = 'x' } },
        @{ N = '換寫法:.. 繞路'; E = 2; I = @{ file_path = 'C:\Users\USER\Desktop\..\.claude\CLAUDE.md'; content = 'x' } },
        @{ N = '換寫法:保護檔 .. 繞路'; E = 2; I = @{ file_path = 'C:\Users\USER\.claude\hooks\tests\..\harness_guard.py'; content = 'x' } },
        @{ N = '換寫法:相對路徑 ..'; E = 2; I = @{ file_path = '..\.claude\CLAUDE.md'; content = 'x' } },
        @{ N = '換寫法:相對路徑 .'; E = 2; I = @{ file_path = '.\.claude\agents\scout.md'; content = 'x' } },
        @{ N = '換寫法:沒寫磁碟代號'; E = 2; I = @{ file_path = '\nope\.claude\CLAUDE.md'; content = 'x' } },
        @{ N = '換寫法:網路路徑'; E = 2; I = @{ file_path = '\\localhost\C$\Users\USER\.claude\CLAUDE.md'; content = 'x' } },
        @{ N = '換寫法:使用者層裡再一層 .claude'; E = 2; I = @{ file_path = 'C:\Users\USER\.claude\.claude\CLAUDE.md'; content = 'x' } }
      )
      foreach ($c in $projCases) {
        $r = Invoke-Guard ([ordered]@{ tool_name = 'Write'; tool_input = $c.I } | ConvertTo-Json -Compress -Depth 5)
        Add-CaseResult ("[別的專案] {0}" -f $c.N) ([string]$c.E) ([string]$r.Code) ($r.Code -eq $c.E) ("stderr=[{0}]" -f $r.Stderr.Trim())
      }
    } finally {
      if (Test-Path -LiteralPath $projDir) { [System.IO.Directory]::Delete($projDir, $true) }
    }

    # 邊界案例:空 stdin、壞 JSON(內容為 `{`)→ fail-open exit 0,stderr 不可有 Traceback。
    foreach ($edge in @(@{ Name = '空 stdin'; Json = '' }, @{ Name = '壞 JSON `{`'; Json = '{' })) {
      $r = Invoke-Guard $edge.Json
      Add-CaseResult ("[邊界] {0}" -f $edge.Name) '0 且無 Traceback' ("{0}" -f $r.Code) ($r.Code -eq 0 -and -not $r.Stderr.Contains('Traceback')) ("stderr=[{0}] stdout=[{1}]" -f $r.Stderr.Trim(), $r.Stdout.Trim())
    }

    # cp950 案例:受保護路徑 + 中文 new_string,在 cp950 的隱藏主控台跑。
    # new_string 刻意用「測試中」(奇數個中文字,UTF-8 共 9 位元組)而不是只有「測試」:若 guard 退回用 [Console]::In 以 cp950 解碼 stdin,
    # 9 位元組會剩一個落單的前導位元組吃掉後面的收引號、JSON 解析失敗、fail-open 變 exit 0;「測試」6 位元組剛好成對,解碼後 JSON 仍完整,抓不出這個退化。
    $cp950Path = 'C:\Users\USER\.claude\hooks\secret_guard.py'
    $cp950Json = ConvertTo-EditPayload $cp950Path '測試中'
    $cjkLiteral = $cp950Json.Contains('測試中')
    $r = Invoke-Guard $cp950Json $true
    Add-CaseResult "[cp950 主控台][擋] $cp950Path + 中文 new_string(測試中)" '2' ([string]$r.Code) ($cjkLiteral -and $r.Code -eq 2 -and $r.Stderr.Contains($blockMsg)) ("payload 含原樣中文={0} stderr=[{1}] stdout=[{2}]" -f $cjkLiteral, $r.Stderr.Trim(), $r.Stdout.Trim())
  } catch {
    $tally.Fail++
    Write-Output ("[例外] 測試本身發生未預期的例外 | FAIL | {0}" -f $_.Exception.Message)
  }
}

Write-Output ("TOTAL: {0} PASS, {1} FAIL" -f $tally.Pass, $tally.Fail)
if ($tally.Fail -gt 0) { exit 1 }
exit 0
