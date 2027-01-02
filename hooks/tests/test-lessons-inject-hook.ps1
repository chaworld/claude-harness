# test-lessons-inject-hook.ps1 -- ..\lessons_inject_hook.py 的測試
# 用法:pwsh -NoProfile -File test-lessons-inject-hook.ps1   全綠 exit 0、有 FAIL exit 1
# 測資 JSON 存 $env:TEMP 隨機子目錄(結束刪除),經 stdin 餵入;含一組 chcp 950 子行程的中文 payload(奇數個中文字,L254、L226)。
# -HookPath:受測腳本;預設 ..\lessons_inject_hook.py(用 python 執行)
param([string]$HookPath = '')
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
if (-not $HookPath) { $HookPath = Join-Path $PSScriptRoot '..\lessons_inject_hook.py' }
$hook = (Resolve-Path $HookPath).Path
$pyExe = 'C:\Users\USER\AppData\Local\Programs\Python\Python312\python.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$tmp = Join-Path $env:TEMP ('lessons-inject-tests-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $tmp | Out-Null
$script:pass = 0; $script:fail = 0
$hits = Join-Path $tmp 'hits.jsonl'

function Assert-That([string]$Name, [bool]$Cond, [string]$Detail = '') {
  if ($Cond) { $script:pass++; Write-Output "PASS  $Name" } else { $script:fail++; Write-Output "FAIL  $Name  $Detail" }
}
function Write-Text([string]$Name, [string]$Text) { $p = Join-Path $tmp $Name; [IO.File]::WriteAllText($p, $Text, $utf8); return $p }

# $Min 不給 = 用腳本預設門檻(1.1);Cp950 = 經 cmd 的 chcp 950 子行程 + 檔案轉向 stdin
function Invoke-Hook([string]$Json, [string]$Lessons, [string]$Min = '', [bool]$Cp950 = $false) {
  $in = Write-Text ('in-' + [guid]::NewGuid().ToString('N').Substring(0, 6) + '.json') $Json
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
  $psi.StandardOutputEncoding = $utf8; $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  $extra = @(); if ($Min) { $extra = @('-MinScore', $Min) }
  if ($Cp950) {
    $psi.FileName = 'cmd.exe'
    $launchCmd = '"' + $pyExe + '" -X utf8 "' + $hook + '"'
    $line = 'chcp 950 >nul & ' + $launchCmd + ' -LessonsPath "' + $Lessons + '" -HitsLog "' + $hits + '" ' + ($extra -join ' ') + ' < "' + $in + '"'
    $psi.Arguments = '/d /s /c "' + $line + '"'
  } else {
    $psi.FileName = $pyExe; $launchArgs = @('-X', 'utf8', $hook)
    foreach ($a in ($launchArgs + @('-LessonsPath', $Lessons, '-HitsLog', $hits) + $extra)) { [void]$psi.ArgumentList.Add($a) }
    $psi.RedirectStandardInput = $true
  }
  $proc = [System.Diagnostics.Process]::Start($psi)
  if (-not $Cp950) { $b = $utf8.GetBytes($Json); $proc.StandardInput.BaseStream.Write($b, 0, $b.Length); $proc.StandardInput.Close() }
  $so = $proc.StandardOutput.ReadToEnd(); $se = $proc.StandardError.ReadToEnd(); $proc.WaitForExit()
  return [pscustomobject]@{ Code = $proc.ExitCode; Out = $so; Err = $se }
}
function Get-Ctx($r) {
  $doc = [System.Text.Json.JsonDocument]::Parse($r.Out.Trim())
  $h = $doc.RootElement.GetProperty('hookSpecificOutput')
  return [pscustomobject]@{ Event = $h.GetProperty('hookEventName').GetString(); Text = $h.GetProperty('additionalContext').GetString() }
}
function Get-Ids($r) { if (-not $r.Out.Trim()) { return @() }; return @([regex]::Matches((Get-Ctx $r).Text, '(?m)^- (L\d+) ') | ForEach-Object { $_.Groups[1].Value }) }
function New-Payload([string]$AgentType, [string]$Cwd, [string]$Transcript) {
  return (@{ session_id = 'sess-1'; agent_id = 'a1'; agent_type = $AgentType; cwd = $Cwd; transcript_path = $Transcript } | ConvertTo-Json -Compress)
}
function New-Transcript([string]$Name, [object[]]$Dispatches) {
  # $Dispatches: @{ sub = ...; prompt = ... }(sub 為 $null 代表省略 subagent_type)
  $sb = New-Object System.Text.StringBuilder
  foreach ($d in $Dispatches) {
    $inp = @{ prompt = $d.prompt; description = 'd' }
    if ($d.sub) { $inp.subagent_type = $d.sub }
    $obj = @{ type = 'assistant'; message = @{ role = 'assistant'; content = @(@{ type = 'text'; text = 'ok' }, @{ type = 'tool_use'; id = 't1'; name = 'Agent'; input = $inp }) } }
    [void]$sb.Append(($obj | ConvertTo-Json -Compress -Depth 8)).Append("`n")
  }
  return (Write-Text $Name $sb.ToString())
}
function Run([string]$Type, [string]$Prompt, [string]$Lessons, [string]$Min = '', [string]$Cwd = 'C:\work\proj', [string]$Sub = '*') {
  if ($Sub -eq '*') { $Sub = $Type }
  $tr = New-Transcript ('tr-' + [guid]::NewGuid().ToString('N').Substring(0, 6) + '.jsonl') @(@{ sub = $Sub; prompt = $Prompt })
  return (Invoke-Hook (New-Payload $Type $Cwd $tr) $Lessons $Min)
}

try {
  # 詞分數 = 1/df:gradle df=7(各 0.143);adb/android df=2(0.5);wsl/cp950/中文 df=1(1.0);docx/word df=2(0.5)
  $lessons = Write-Text 'lessons.md' @"
# lessons
## L1 | 2026-01-01 | [環境] gradle build 在 WSL 下很慢
## L2 | 2026-01-02 | [編碼] cp950 主控台讓 python 讀到亂碼
## L3 | 2026-01-03 | [工具] adb 連線 android 一起壞
## L4 | 2026-01-04 | [工具] adb 與 gradle android 版本衝突
## L5 | 2026-01-05 | [工具] gradle daemon 殘留
## L6 | 2026-01-06 | [工具] gradle apk 簽章
## L7 | 2026-01-07 | [工具] gradle kotlin 編譯
## L8 | 2026-01-08 | [工具] gradle 快取
## L9 | 2026-01-09 | [工具] gradle 快取二
## L10 | 2026-01-10 | [中文] 中文路徑下的 python 失敗
## L11 | 2026-01-11 | [無關] 完全不相干的標題
## L12 | 2026-01-12 | [Office] docx 毀損 Word 檔
## L13 | 2026-01-13 | [Office] Word docx 版面跑掉
"@

  # --- 只注入給會動手的助手 ---
  foreach ($t in 'general-purpose', 'code-test', 'codex', 'agy') {
    $r = Run $t 'adb android gradle' $lessons
    Assert-That "allowed type $t injects" ($r.Code -eq 0 -and (Get-Ids $r) -contains 'L4') $r.Out
  }
  foreach ($t in 'verifier', 'scout', 'Explore', 'Plan', 'claude-code-guide', 'web-fetch', 'zzz') {
    $r = Run $t 'adb android gradle' $lessons
    Assert-That "type $t silent" ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  }

  # --- 門檻與加權 ---
  $r = Run 'general-purpose' 'cp950 wsl' $lessons
  Assert-That 'default threshold: single rare keyword is not enough' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  $r = Run 'general-purpose' 'adb android gradle' $lessons
  Assert-That 'default threshold: corroborated hit only L4' ((Get-Ids $r) -join ',' -eq 'L4') $r.Out
  $r = Run 'general-purpose' 'cp950 wsl' $lessons '0.5'
  Assert-That 'lower threshold lets single keyword through' ((Get-Ids $r) -contains 'L2' -and (Get-Ids $r) -contains 'L1') $r.Out
  $r = Run 'general-purpose' 'gradle' $lessons '0.2'
  Assert-That 'common keyword (df=7) below 0.2 silent' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  $r = Run 'general-purpose' 'gradle' $lessons '0.1'
  Assert-That 'cap 3 lessons, tie -> larger L first' ((Get-Ids $r) -join ',' -eq 'L9,L8,L7') $r.Out
  $r = Run 'general-purpose' 'skip .gradle_cache dir' $lessons '0.1'
  Assert-That 'term followed by underscore is not a mention' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  $r = Run 'general-purpose' 'gradle adb android' $lessons '0.1'
  Assert-That 'higher score first' ((Get-Ids $r)[0] -eq 'L4' -and (Get-Ids $r)[1] -eq 'L3') $r.Out
  $r = Run 'general-purpose' 'gradle' $lessons 'abc'
  Assert-That 'unparsable MinScore falls back to default' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out

  # --- 詞表:只比對固定詞;已移除的常見詞不再當關鍵字 ---
  $lc = Write-Text 'lessons-common.md' "## L1 | 2026-01-01 | [x] hook 與 PowerShell 與 git 與 codex 的編碼問題`n"
  $r = Run 'general-purpose' 'hook PowerShell git codex 編碼 驗收條件 沙盒 settings.json' $lc '0.01'
  Assert-That 'removed common terms silent' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  # ASCII 詞左邊界:Word 不命中 keyword
  $l2 = Write-Text 'lessons-word.md' "## L50 | 2026-01-01 | [x] keyword 相關`n## L51 | 2026-01-01 | [x] Word docx 檔案毀損`n"
  $r = Run 'general-purpose' 'edit the Word docx file' $l2
  Assert-That 'word boundary (Word vs keyword)' ((Get-Ids $r) -join ',' -eq 'L51') $r.Out

  # --- transcript 取 prompt ---
  $tr = New-Transcript 'tr1.jsonl' @(
    @{ sub = 'general-purpose'; prompt = 'old: fix docker problem' },
    @{ sub = 'code-test'; prompt = 'something about adb android' },
    @{ sub = 'general-purpose'; prompt = 'please check the cp950 behaviour' })
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\work' $tr) $lessons '0.5'
  Assert-That 'latest dispatch of same agent_type' ((Get-Ids $r) -join ',' -eq 'L2') $r.Out
  $tr = New-Transcript 'tr1b.jsonl' @(@{ sub = $null; prompt = 'use cp950 here' })
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\work' $tr) $lessons '0.5'
  Assert-That 'general-purpose w/o subagent_type' ((Get-Ids $r) -contains 'L2') $r.Out
  $tr = New-Transcript 'tr1c.jsonl' @(@{ sub = $null; prompt = 'use cp950 here' })
  $r = Invoke-Hook (New-Payload 'code-test' 'C:\work' $tr) $lessons '0.5'
  Assert-That 'type mismatch ignored (code-test vs no subagent_type)' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\work' (Join-Path $tmp 'nope.jsonl')) $lessons '0.5'
  Assert-That 'missing transcript: ok, silent' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\Users\u\測試中' (Join-Path $tmp 'nope.jsonl')) $lessons '0.5'
  Assert-That 'missing transcript + cwd feature still works' ((Get-Ids $r) -contains 'L10') $r.Out
  $r = Invoke-Hook '{bad json' $lessons
  Assert-That 'bad json fail-open' ($r.Code -eq 0 -and -not $r.Out.Trim())
  $r = Invoke-Hook '' $lessons
  Assert-That 'empty stdin fail-open' ($r.Code -eq 0 -and -not $r.Out.Trim())
  $r = Invoke-Hook '' $lessons
  Assert-That '邊界 空 stdin 無 Traceback' ($r.Code -eq 0 -and $r.Err -notmatch 'Traceback') $r.Err
  $r = Invoke-Hook '{' $lessons
  Assert-That "邊界 壞 JSON '{' 無 Traceback" ($r.Code -eq 0 -and -not $r.Out.Trim() -and $r.Err -notmatch 'Traceback') $r.Err

  # --- cwd 特徵詞:只有「中文」「WSL」 ---
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\Users\u\測試中' '') $lessons '0.5'
  Assert-That 'cwd non-ascii -> chinese kw' ((Get-Ids $r) -join ',' -eq 'L10') $r.Out
  $r = Invoke-Hook (New-Payload 'general-purpose' '\\wsl$\Ubuntu\home\a' '') $lessons '0.5'
  Assert-That 'cwd wsl kw' ((Get-Ids $r) -join ',' -eq 'L1') $r.Out
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\work\zzz-verifier' '') $lessons '0.01'
  Assert-That 'agent_type/cwd name not used as keyword' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out

  # --- 1500 字元上限 ---
  $long = New-Object System.Text.StringBuilder
  1..9 | ForEach-Object { [void]$long.Append("## L$_ | 2026-01-01 | [t] gradle " + ('長' * 600) + "`n") }
  $l3 = Write-Text 'lessons-long.md' $long.ToString()
  $r = Run 'general-purpose' 'gradle' $l3 '0.1'
  $c = Get-Ctx $r
  $n = (Get-Ids $r).Count
  Assert-That 'cap 1500 chars' ($c.Text.Length -le 1500 -and $n -ge 1 -and $n -lt 3) "len=$($c.Text.Length) n=$n"

  # --- 評測隔離 ---
  foreach ($bad in @('C:\x\eval-cwd\a', 'C:\x\bench-runs\b', 'C:\Users\u\C--tmp-scratchpad-z')) {
    $r = Run 'general-purpose' 'adb android gradle' $lessons '' $bad
    Assert-That "isolation skip $bad" ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out
  }

  # --- JSON 與中文 ---
  $r = Run 'general-purpose' 'adb android gradle' $lessons
  $c = Get-Ctx $r
  Assert-That 'json parse + chinese + footer' ($c.Event -eq 'SubagentStart' -and $c.Text.StartsWith('【相關踩坑紀錄(自動比對標題,僅供參考)】') -and $c.Text -match 'L4 \[工具\] adb 與 gradle android 版本衝突' -and $c.Text -match '全文:') $c.Text

  # --- 大 transcript:派工單被 600KB 後續內容擠出 512KB 檔尾 -> 不採用 ---
  $tr = New-Transcript 'tr10.jsonl' @(@{ sub = 'general-purpose'; prompt = 'use cp950' })
  [IO.File]::AppendAllText($tr, ((@{ type = 'user'; message = @{ role = 'user'; content = ('y' * 600000) } } | ConvertTo-Json -Compress) + "`n"), $utf8)
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\work' $tr) $lessons '0.5'
  Assert-That 'prompt beyond 512KB tail ignored' ($r.Code -eq 0 -and -not $r.Out.Trim()) $r.Out

  # --- hits log ---
  $logLines = @(Get-Content -LiteralPath $hits -Encoding UTF8)
  $ok = $logLines.Count -ge 5
  foreach ($ln in $logLines) {
    $e = ([System.Text.Json.JsonDocument]::Parse($ln)).RootElement
    if ($e.GetProperty('hook').GetString() -ne 'lessons-inject' -or $e.GetProperty('session_id').GetString() -ne 'sess-1' -or
        $e.GetProperty('detail').GetString() -notmatch 'agent_type=.*keywords=.*lessons=L' -or -not $e.GetProperty('ts').GetString()) { $ok = $false }
  }
  Assert-That 'hits log appended' $ok "lines=$($logLines.Count)"
  $before = $logLines.Count
  [void](Run 'verifier' 'adb android gradle' $lessons)
  [void](Run 'general-purpose' 'nothing relevant' $lessons)
  Assert-That 'no log when silent' (@(Get-Content -LiteralPath $hits).Count -eq $before)

  # --- cp950 子行程 + 奇數個中文字(cwd 3 字、prompt「這是 cp950 問題請處理」7 字;標題含中文)---
  $tr = New-Transcript 'tr12.jsonl' @(@{ sub = 'general-purpose'; prompt = '這是 cp950 問題請處理' })
  $r = Invoke-Hook (New-Payload 'general-purpose' 'C:\Users\u\測試中' $tr) $lessons '0.5' $true
  Assert-That 'cp950 child: exit 0 + output' ($r.Code -eq 0 -and $r.Out.Trim()) "code=$($r.Code) out=$($r.Out) err=$($r.Err)"
  if ($r.Out.Trim()) {
    $c = Get-Ctx $r
    Assert-That 'cp950 child: no mojibake' ($c.Text -match 'L2 \[編碼\] cp950 主控台讓 python 讀到亂碼' -and $c.Text -match 'L10 \[中文\] 中文路徑下的 python 失敗' -and $c.Text.IndexOf([char]0xFFFD) -lt 0) $c.Text
  }
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Output ("--- pass=$script:pass fail=$script:fail")
if ($script:fail -gt 0) { exit 1 } else { exit 0 }
